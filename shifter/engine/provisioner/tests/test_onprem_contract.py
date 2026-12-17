"""Dedicated contract selection cannot fall through to a cloud runtime."""

import pytest

from cloud.exceptions import CloudProviderNotImplementedError
from config import resolve_cloud_provider


@pytest.mark.parametrize("testing", ["0", "1"])
def test_contract_only_backend_refused_before_runtime_defaults(testing):
    with pytest.raises(CloudProviderNotImplementedError):
        resolve_cloud_provider({"CLOUD_PROVIDER": "onprem", "TESTING": testing})


def test_onprem_factory_capabilities_deny_without_constructing_client(monkeypatch):
    from installation.contract import BackendCapability

    import cloud

    monkeypatch.setattr(cloud, "_get_provider", lambda: "onprem")
    for capability in BackendCapability:
        with pytest.raises(CloudProviderNotImplementedError):
            cloud._require_capability(capability)
    with pytest.raises(CloudProviderNotImplementedError):
        cloud.get_object_storage()
