"""Tests for the canonical Django-free shared.contracts.cloud boundary."""

from __future__ import annotations

import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError
from shared.contracts.cloud import exceptions as canonical_exceptions
from shared.contracts.cloud import types as canonical_types
from shared.contracts.cloud.aws import event_bus as canonical_aws_event_bus
from shared.contracts.cloud.aws import secrets as canonical_aws_secrets
from shared.contracts.cloud.aws import storage as canonical_aws_storage
from shared.contracts.cloud.gcp import event_bus as canonical_gcp_event_bus
from shared.contracts.cloud.gcp import secrets as canonical_gcp_secrets
from shared.contracts.cloud.gcp import storage as canonical_gcp_storage

from cloud import aws as prov_aws
from cloud import exceptions as prov_exceptions
from cloud import gcp as prov_gcp
from cloud import types as prov_types


def test_canonical_cloud_modules_import_without_django() -> None:
    """Importing shared.contracts.cloud in a clean interpreter must not load Django."""
    script = (
        "import sys; "
        "import shared.contracts.cloud; "
        "import shared.contracts.cloud.exceptions; "
        "import shared.contracts.cloud.types; "
        "import shared.contracts.cloud.aws.config; "
        "import shared.contracts.cloud.aws.event_bus; "
        "import shared.contracts.cloud.aws.secrets; "
        "import shared.contracts.cloud.aws.storage; "
        "import shared.contracts.cloud.gcp.base; "
        "import shared.contracts.cloud.gcp.config; "
        "import shared.contracts.cloud.gcp.event_bus; "
        "import shared.contracts.cloud.gcp.secrets; "
        "import shared.contracts.cloud.gcp.storage; "
        "assert 'django' not in sys.modules; "
        "assert 'rest_framework' not in sys.modules"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    proc = subprocess.run(  # noqa: S603  # fixed inline script in test
        [sys.executable, "-c", script], capture_output=True, text=True, check=False, env=env
    )
    assert proc.returncode == 0, proc.stderr


def test_provisioner_reexports_preserve_exact_object_identity() -> None:
    """Compatibility modules must re-export canonical classes without replacement."""
    assert prov_exceptions.CloudError is canonical_exceptions.CloudError
    assert prov_exceptions.CloudProviderNotImplementedError is canonical_exceptions.CloudProviderNotImplementedError
    assert prov_exceptions.CloudStorageError is canonical_exceptions.CloudStorageError
    assert prov_exceptions.ObjectPreconditionError is canonical_exceptions.ObjectPreconditionError
    assert prov_exceptions.CloudSecretsError is canonical_exceptions.CloudSecretsError
    assert prov_exceptions.CloudEventBusError is canonical_exceptions.CloudEventBusError

    assert prov_types.EventBus is canonical_types.EventBus
    assert prov_types.SecretsStore is canonical_types.SecretsStore
    assert prov_types.ObjectStorage is canonical_types.ObjectStorage

    from cloud.aws import event_bus as p_aws_eb
    from cloud.aws import secrets as p_aws_sec
    from cloud.aws import storage as p_aws_st
    from cloud.gcp import event_bus as p_gcp_eb
    from cloud.gcp import secrets as p_gcp_sec
    from cloud.gcp import storage as p_gcp_st

    assert p_aws_eb.AWSEventBus is canonical_aws_event_bus.AWSEventBus
    assert p_aws_sec.AWSSecretsStore is canonical_aws_secrets.AWSSecretsStore
    assert p_aws_st.AWSObjectStorage is canonical_aws_storage.AWSObjectStorage
    assert p_gcp_eb.GCPEventBus is canonical_gcp_event_bus.GCPEventBus
    assert p_gcp_sec.GCPSecretsStore is canonical_gcp_secrets.GCPSecretsStore
    assert p_gcp_st.GCPObjectStorage is canonical_gcp_storage.GCPObjectStorage
    assert prov_aws is not None and prov_gcp is not None


def test_event_bus_failures_omit_raw_provider_payloads() -> None:
    """CloudEventBusError messages must not echo raw provider exception text."""
    aws_client = MagicMock()
    aws_client.publish.side_effect = ClientError(
        {"Error": {"Code": "NotFound", "Message": "SECRET_PROVIDER_PAYLOAD"}},
        "Publish",
    )
    aws_bus = canonical_aws_event_bus.AWSEventBus(region="us-east-2", client=aws_client)
    with pytest.raises(canonical_exceptions.CloudEventBusError) as aws_exc:
        aws_bus.publish("arn:aws:sns:us-east-2:123456789012:topic", "msg")
    assert "SECRET_PROVIDER_PAYLOAD" not in str(aws_exc.value)
    assert aws_exc.value.__cause__ is None

    gcp_client = MagicMock()
    gcp_client.topic_path.return_value = "projects/p/topics/t"
    gcp_client.publish.side_effect = RuntimeError("SECRET_PROVIDER_PAYLOAD")
    gcp_bus = canonical_gcp_event_bus.GCPEventBus(project_id="p", client=gcp_client)
    with pytest.raises(canonical_exceptions.CloudEventBusError) as gcp_exc:
        gcp_bus.publish("t", "msg")
    assert "SECRET_PROVIDER_PAYLOAD" not in str(gcp_exc.value)
    assert gcp_exc.value.__cause__ is None


def test_distinct_adapter_instances_keep_separate_configurations() -> None:
    """Adapter configuration must stay per-instance without global client bleed."""
    bus_east = canonical_aws_event_bus.AWSEventBus(region="us-east-1", endpoint_url="https://east.example")
    bus_west = canonical_aws_event_bus.AWSEventBus(region="us-west-2", endpoint_url=None)
    fake_client = MagicMock()
    with patch("boto3.client", return_value=fake_client) as mock_boto:
        bus_east.publish("t", "m1")
        bus_west.publish("t", "m2")

    assert mock_boto.call_args_list[0].kwargs["region_name"] == "us-east-1"
    assert mock_boto.call_args_list[0].kwargs["endpoint_url"] == "https://east.example"
    assert mock_boto.call_args_list[1].kwargs["region_name"] == "us-west-2"
    assert mock_boto.call_args_list[1].kwargs["endpoint_url"] is None

    store_a = canonical_gcp_secrets.GCPSecretsStore(
        client=SimpleNamespace(
            access_secret_version=MagicMock(return_value=SimpleNamespace(payload=SimpleNamespace(data=b"v1")))
        ),
        project_id="proj-a",
        timeout=3.0,
    )
    store_b = canonical_gcp_secrets.GCPSecretsStore(
        client=SimpleNamespace(
            access_secret_version=MagicMock(return_value=SimpleNamespace(payload=SimpleNamespace(data=b"v2")))
        ),
        project_id="proj-b",
        timeout=7.0,
    )
    assert store_a.get_secret("sec") == "v1"
    assert store_b.get_secret("sec") == "v2"
