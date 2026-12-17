"""Compatibility re-export shim for :mod:`shared.contracts.range_lifecycle_capability`."""

from shared.contracts.range_lifecycle_capability import (
    ASSET_TYPE_GCE_VM,
    ASSET_TYPE_SCENARIO_POD,
    ASSET_TYPE_VM_RUNTIME_VM,
    LIFECYCLE_UNSUPPORTED_CODE,
    LIFECYCLE_UNSUPPORTED_REASON_CODE,
    LifecycleCapability,
    normalize_asset_key,
    normalize_backend,
    range_pause_resume_capability,
)

__all__ = [
    "ASSET_TYPE_GCE_VM",
    "ASSET_TYPE_SCENARIO_POD",
    "ASSET_TYPE_VM_RUNTIME_VM",
    "LIFECYCLE_UNSUPPORTED_CODE",
    "LIFECYCLE_UNSUPPORTED_REASON_CODE",
    "LifecycleCapability",
    "normalize_asset_key",
    "normalize_backend",
    "range_pause_resume_capability",
]
