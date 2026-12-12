"""Compatibility re-export shim for :mod:`shared.contracts.exceptions`."""

from shared.contracts.exceptions import (
    AssetError,
    CMSError,
    ProvisioningError,
    ValidationError,
    logger,
)

__all__ = [
    "AssetError",
    "CMSError",
    "ProvisioningError",
    "ValidationError",
    "logger",
]
