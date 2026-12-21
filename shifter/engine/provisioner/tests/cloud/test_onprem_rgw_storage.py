"""Smoke test that the provisioner re-exports the canonical RGW adapter."""

from shared.contracts.cloud.onprem.storage import (
    ALL_RGW_OPERATIONS as CanonicalAllRgwOperations,
)
from shared.contracts.cloud.onprem.storage import (
    RGWObjectStorage as CanonicalRGWObjectStorage,
)
from shared.contracts.cloud.onprem.storage import (
    RGWScopeBinding as CanonicalRGWScopeBinding,
)
from shared.contracts.cloud.onprem.storage import (
    RGWStorageConfig as CanonicalRGWStorageConfig,
)

from cloud.onprem.storage import ALL_RGW_OPERATIONS, RGWObjectStorage, RGWScopeBinding, RGWStorageConfig


def test_provisioner_reexports_canonical_rgw_adapter() -> None:
    assert ALL_RGW_OPERATIONS is CanonicalAllRgwOperations
    assert RGWObjectStorage is CanonicalRGWObjectStorage
    assert RGWScopeBinding is CanonicalRGWScopeBinding
    assert RGWStorageConfig is CanonicalRGWStorageConfig
