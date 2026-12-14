"""Cloud provider protocol definitions for the platform.

Re-exports canonical shared protocols from ``shared.contracts.cloud.types`` and
defines platform-only task, queue, and capacity protocols.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from shared.contracts.cloud.types import (
    EventBus,
    ObjectStorage,
    SecretContext,
    SecretsStore,
)

if TYPE_CHECKING:
    from shared.capacity import CapacityMetricSpec, ObservationResult, PartitionRef

# Cross-provider container-name contract for the engine provisioner Job.
# Lives at the cloud-neutral layer so AWS/ECS dispatch sites and the GCP
# task-runner gate import the same string. The GCP runner uses this to
# select issue #1103 hardening (readOnlyRootFilesystem, writable mounts,
# fsGroup); the ECS task definition's container_name must also match it
# so behavior is consistent across providers — a structural test in
# `tests/shared/cloud/test_gcp_task_runner.py` enforces alignment.
PROVISIONER_CONTAINER_NAME = "pulumi-provisioner"


class TaskInterruptDisposition:
    """Idempotent control outcome of ``TaskRunner.interrupt_task`` (#277).

    A task-control disposition only -- never range lifecycle success. The launcher
    worker maps these onto the durable ``InterruptState`` and decides when the
    canonical destroy may be enqueued (only on ``TERMINAL_ABSENT``).
    """

    #: Stop issued; the workload is not yet observed absent (poll again).
    STOPPING = "stopping"
    #: The task is gone / already terminal -- safe to converge to destroy.
    TERMINAL_ABSENT = "terminal_absent"
    #: The observed workload is not the reserved intent -- fail closed, do not stop it.
    IDENTITY_MISMATCH = "identity_mismatch"
    #: Provider outcome unknown -- reconcile by trusted identity before retrying.
    UNKNOWN = "unknown"


@runtime_checkable
class TaskRunner(Protocol):
    """Protocol for container/task orchestration (ECS, Kubernetes Jobs, etc.)."""

    def run_task(
        self,
        task_definition: str,
        cluster: str,
        command: list[str],
        container_name: str,
        env_overrides: dict[str, str] | None = None,
        network_config: dict[str, Any] | None = None,
        task_identity: str | None = None,
    ) -> str | None: ...

    def get_task_status(self, cluster: str, task_id: str) -> dict[str, Any] | None: ...

    def delete_completed_task(self, cluster: str, task_ref: str, expected_identity: dict[str, Any]) -> None:
        """Remove an identity-checked terminal task, or verify its reserved slot has no Job or pods."""
        ...

    def interrupt_task(
        self,
        cluster: str,
        task_ref: str,
        expected_identity: dict[str, Any],
        grace_seconds: int | None = None,
    ) -> str:
        """Verify the workload is the reserved intent, then stop it (#277)."""
        ...


@runtime_checkable
class QueueConsumer(Protocol):
    """Protocol for consuming messages from a queue (SQS, Pub/Sub, etc.)."""

    def receive_messages(
        self,
        queue_id: str,
        max_messages: int = 10,
        wait_time: int = 20,
    ) -> list[dict[str, Any]]: ...

    def delete_message(self, queue_id: str, receipt_handle: str) -> None: ...


@runtime_checkable
class QueuePublisher(Protocol):
    """Protocol for publishing messages to a queue (SQS, Pub/Sub, etc.)."""

    def send_message(self, queue_id: str, body: str) -> None: ...


@runtime_checkable
class CapacityInventory(Protocol):
    """Protocol for read-only capacity observation (Service Quotas, Cloud Monitoring, etc.)."""

    def observe(self, spec: CapacityMetricSpec, partition: PartitionRef) -> ObservationResult: ...


@runtime_checkable
class MetricPublisher(Protocol):
    """Protocol for publishing CloudWatch-shaped metric data (CloudWatch, Cloud Monitoring, etc.).

    ``MetricData`` entries carry ``MetricName``, ``Dimensions``, ``Value``, and ``Unit``.
    """

    def publish(self, *, namespace: str, metric_data: list[dict[str, Any]]) -> object:
        """Publish ``metric_data`` under ``namespace``."""
        ...


@dataclass(frozen=True)
class MetricSeriesNaming:
    """How a provider without metric namespaces names a published series.

    ``type_prefix`` replaces the prefix that the namespace gives. ``lowercase_names``
    lowercases the metric name. ``snake_case_labels`` converts dimension names to
    snake-case label keys. CloudWatch uses the namespace and names directly.
    """

    type_prefix: str = ""
    lowercase_names: bool = True
    snake_case_labels: bool = False


__all__ = [
    "CapacityInventory",
    "EventBus",
    "MetricPublisher",
    "MetricSeriesNaming",
    "ObjectStorage",
    "QueueConsumer",
    "QueuePublisher",
    "SecretContext",
    "SecretsStore",
    "TaskInterruptDisposition",
    "TaskRunner",
]
