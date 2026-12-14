"""Cloud provider abstraction layer.

Factory functions that return provider-specific implementations based on the
``CLOUD_PROVIDER`` Django setting. That setting is resolved and validated once at
the Django composition root (``config._cloud.resolve_cloud_provider``) against the
``installation`` registry, so every factory below consumes one validated backend
selection rather than re-reading the environment with an implicit ``aws`` default
(PLAT-2005). Each factory also validates that the selected backend declares the
capability it needs before constructing an adapter, and fails closed otherwise.

Usage:
    from shared.cloud import get_object_storage, get_task_runner
    storage = get_object_storage()
    runner = get_task_runner()
"""

from __future__ import annotations

import os
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING
from uuid import UUID

from django.conf import settings
from installation.contract import BackendCapability
from installation.registry import get_backend_bundle

from shared.cloud.exceptions import CloudProviderNotImplementedError

# Cross-provider container-name contract for the engine provisioner Job.
# Lives at the cloud-neutral layer so AWS/ECS dispatch sites and the GCP
# task-runner gate import the same string. The GCP runner uses this to
# select issue #1103 hardening (readOnlyRootFilesystem, writable mounts,
# fsGroup); the ECS task definition's container_name must also match it
# so behavior is consistent across providers — a structural test in
# `tests/shared/cloud/test_gcp_task_runner.py` enforces alignment.
PROVISIONER_CONTAINER_NAME = "pulumi-provisioner"

if TYPE_CHECKING:
    from shared.cloud.preparation_readback import GCEPreparationReadback
    from shared.cloud.preparation_runtime import PreparationTask
    from shared.cloud.types import (
        CapacityInventory,
        EventBus,
        MetricPublisher,
        MetricSeriesNaming,
        ObjectStorage,
        QueueConsumer,
        QueuePublisher,
        SecretsStore,
        TaskRunner,
    )
    from shared.preparation_grant import PreparationGrantConfiguration


def _get_provider() -> str:
    """Return the configured cloud provider identifier."""
    return settings.CLOUD_PROVIDER


def _provider_with_capability(capability: BackendCapability) -> str:
    """Return the validated active backend, failing closed when it does not
    declare ``capability`` in the installation registry (PLAT-2005)."""
    provider = _get_provider()
    bundle = get_backend_bundle(provider)
    if bundle is None or capability not in bundle.capabilities:
        raise CloudProviderNotImplementedError(provider, capability)
    return provider


def _resolve_aws_bucket_owner(endpoint_url: str | None) -> str:
    """Resolve and enforce the AWS account ID used for S3 ExpectedBucketOwner."""
    from shared.cloud.exceptions import CloudStorageError

    candidates = (
        getattr(settings, "AWS_ACCOUNT_ID", ""),
        os.environ.get("AWS_ACCOUNT_ID", ""),
        os.environ.get("AWS_S3_EXPECTED_BUCKET_OWNER", ""),
        getattr(settings, "AWS_S3_EXPECTED_BUCKET_OWNER", ""),
    )
    owner = next((str(val).strip() for val in candidates if val and str(val).strip()), "")
    if not owner and not endpoint_url:
        raise CloudStorageError("AWS_ACCOUNT_ID is required for S3 bucket ownership verification")
    return owner


def get_object_storage() -> ObjectStorage:
    """Return an ObjectStorage implementation for the configured provider."""
    provider = _provider_with_capability(BackendCapability.STORAGE)
    if provider == "aws":
        from shared.cloud.aws.storage import AWSObjectStorage

        region = str(getattr(settings, "CLOUD_REGION", None) or getattr(settings, "AWS_S3_REGION", "us-east-2"))
        endpoint_url = os.environ.get("AWS_ENDPOINT_URL") or None
        return AWSObjectStorage(
            region=region,
            endpoint_url=endpoint_url,
            expected_bucket_owner=_resolve_aws_bucket_owner(endpoint_url),
        )
    if provider == "gcp":
        from shared.cloud.gcp.storage import GCPObjectStorage

        return GCPObjectStorage()
    raise CloudProviderNotImplementedError(provider, BackendCapability.STORAGE)


def get_task_runner() -> TaskRunner:
    """Return a TaskRunner implementation for the configured provider.

    Both AWS and GCP dispatch the provisioner as a Kubernetes Job: the Shifter
    management plane runs on EKS/GKE and launches the provisioner through the
    provider-neutral ``KubernetesTaskRunner`` (#1826). AWS range/target delivery
    remains ECS/VM behind the ADR-039 range adapter, which is a separate transport
    from this provisioner-dispatch runner.
    """
    provider = _provider_with_capability(BackendCapability.TASK_RUNNER)
    if provider == "aws":
        from shared.cloud.aws.task_runner import AWSKubernetesTaskRunner

        return AWSKubernetesTaskRunner()
    if provider == "gcp":
        from shared.cloud.gcp.task_runner import GCPTaskRunner

        return GCPTaskRunner()
    raise CloudProviderNotImplementedError(provider, BackendCapability.TASK_RUNNER)


def get_preparation_task(
    grant: PreparationGrantConfiguration, phase: str, image: str, operation_id: UUID, attempt_id: UUID
) -> PreparationTask:
    """Compose an installed preparation grant only for this configured GCE tenant."""
    provider = _provider_with_capability(BackendCapability.TASK_RUNNER)
    if provider != "gcp":
        raise CloudProviderNotImplementedError(provider, BackendCapability.TASK_RUNNER)
    if grant.project_id != settings.GCP_PROJECT_ID:
        raise ValueError("preparation grant belongs to another cloud project")
    from shared.cloud.preparation_runtime import preparation_task

    return preparation_task(grant, phase, image, operation_id, attempt_id)


def get_preparation_readback(grant: PreparationGrantConfiguration) -> GCEPreparationReadback:
    """Return the independent observer only within the configured tenant scope."""
    provider = _provider_with_capability(BackendCapability.TASK_RUNNER)
    if provider != "gcp":
        raise CloudProviderNotImplementedError(provider, BackendCapability.TASK_RUNNER)
    if grant.project_id != settings.GCP_PROJECT_ID:
        raise ValueError("preparation grant belongs to another cloud project")
    from shared.cloud.preparation_readback import GCEPreparationReadback

    return GCEPreparationReadback(grant)


def get_queue_consumer() -> QueueConsumer:
    """Return a QueueConsumer implementation for the configured provider."""
    provider = _provider_with_capability(BackendCapability.QUEUE_CONSUMER)
    if provider == "aws":
        from shared.cloud.aws.queue import AWSQueueConsumer

        return AWSQueueConsumer()
    if provider == "gcp":
        from shared.cloud.gcp.queue import GCPQueueConsumer

        return GCPQueueConsumer()
    raise CloudProviderNotImplementedError(provider, BackendCapability.QUEUE_CONSUMER)


def get_queue_publisher() -> QueuePublisher:
    """Return a QueuePublisher implementation for the configured provider."""
    provider = _provider_with_capability(BackendCapability.QUEUE_PUBLISHER)
    if provider == "aws":
        from shared.cloud.aws.queue import AWSQueuePublisher

        return AWSQueuePublisher()
    if provider == "gcp":
        from shared.cloud.gcp.queue import GCPQueuePublisher

        return GCPQueuePublisher()
    raise CloudProviderNotImplementedError(provider, BackendCapability.QUEUE_PUBLISHER)


def get_secrets_store() -> SecretsStore:
    """Return a SecretsStore implementation for the configured provider."""
    provider = _provider_with_capability(BackendCapability.SECRETS)
    if provider == "aws":
        from shared.cloud.aws.config import secrets_client_config
        from shared.cloud.aws.secrets import AWSSecretsStore

        region = str(getattr(settings, "CLOUD_REGION", None) or getattr(settings, "AWS_REGION", "us-east-2"))
        endpoint_url = os.environ.get("AWS_ENDPOINT_URL") or None
        return AWSSecretsStore(
            region=region,
            endpoint_url=endpoint_url,
            config=secrets_client_config(),
        )
    if provider == "gcp":
        from shared.cloud.gcp.base import get_project_id
        from shared.cloud.gcp.config import secrets_request_timeout
        from shared.cloud.gcp.secrets import GCPSecretsStore

        return GCPSecretsStore(
            project_id=get_project_id(),
            timeout=secrets_request_timeout(),
        )
    raise CloudProviderNotImplementedError(provider, BackendCapability.SECRETS)


def get_capacity_inventory() -> CapacityInventory:
    """Return a read-only CapacityInventory implementation for the configured provider.

    Supplies the observed limit/usage readings that capacity admission (PLAT-201)
    assesses declared event demand against. Read-only by contract: this seam never
    mutates provider state, and its credentials are per-partition least-privilege
    read identities rather than the provisioner's launch role.
    """
    provider = _provider_with_capability(BackendCapability.CAPACITY_INVENTORY)
    if provider == "aws":
        from shared.cloud.aws.capacity_inventory import AWSCapacityInventory

        return AWSCapacityInventory()
    if provider == "gcp":
        from shared.cloud.gcp.capacity_inventory import GCPCapacityInventory

        return GCPCapacityInventory()
    raise CloudProviderNotImplementedError(provider, BackendCapability.CAPACITY_INVENTORY)


def metric_publisher_factory(naming: MetricSeriesNaming | None = None) -> Callable[[], MetricPublisher]:
    """Select the provider's metric publisher now; build it when the result is called.

    ``naming`` keeps a caller's existing series names on providers without metric
    namespaces. Metric publication is optional telemetry, so it needs no declared
    backend capability. An unknown provider fails closed and never uses CloudWatch.
    """
    provider = str(_get_provider()).lower()
    if provider == "aws":
        from shared.cloud.aws.metrics import CloudWatchMetricPublisher

        return CloudWatchMetricPublisher
    if provider == "gcp":
        return partial(_gcp_metric_publisher, naming)
    raise CloudProviderNotImplementedError(provider, "metrics")


def _gcp_metric_publisher(naming: MetricSeriesNaming | None) -> MetricPublisher:
    """Build a Cloud Monitoring publisher for the configured project."""
    from shared.cloud.gcp.base import get_project_id
    from shared.cloud.gcp.metrics import GCPMetricPublisher

    project_id = get_project_id()
    if not project_id:
        raise ValueError("GCP project ID is required to publish metrics")
    return GCPMetricPublisher(project_id, naming=naming)


def get_metric_publisher(naming: MetricSeriesNaming | None = None) -> MetricPublisher:
    """Return a MetricPublisher implementation for the configured provider."""
    return metric_publisher_factory(naming)()


def get_event_bus() -> EventBus:
    """Return an EventBus implementation for the configured provider."""
    provider = _provider_with_capability(BackendCapability.EVENT_BUS)
    if provider == "aws":
        from shared.cloud.aws.event_bus import AWSEventBus

        region = str(getattr(settings, "CLOUD_REGION", None) or getattr(settings, "AWS_REGION", "us-east-2"))
        endpoint_url = os.environ.get("AWS_ENDPOINT_URL") or None
        return AWSEventBus(region=region, endpoint_url=endpoint_url)
    if provider == "gcp":
        from shared.cloud.gcp.base import get_project_id
        from shared.cloud.gcp.event_bus import GCPEventBus

        return GCPEventBus(project_id=get_project_id())
    raise CloudProviderNotImplementedError(provider, BackendCapability.EVENT_BUS)
