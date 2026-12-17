"""Compatibility re-export shim for :mod:`shared.contracts.warm_pool.compatibility`."""

from shared.contracts.warm_pool.compatibility import (
    COMPATIBILITY_SCHEMA,
    CompatibilityKey,
    WarmPoolCompatibilityError,
    compatibility_digest,
)

__all__ = [
    "COMPATIBILITY_SCHEMA",
    "CompatibilityKey",
    "WarmPoolCompatibilityError",
    "compatibility_digest",
]
