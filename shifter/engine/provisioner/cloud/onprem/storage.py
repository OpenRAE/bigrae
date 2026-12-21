"""Compatibility re-export for canonical dedicated RGW storage adapter."""

from shared.contracts.cloud.onprem.storage import (
    ALL_RGW_OPERATIONS,
    RGWObjectStorage,
    RGWScopeBinding,
    RGWStorageConfig,
)

__all__ = ["ALL_RGW_OPERATIONS", "RGWObjectStorage", "RGWScopeBinding", "RGWStorageConfig"]
