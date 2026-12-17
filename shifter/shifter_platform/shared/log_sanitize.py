"""Compatibility re-export shim for :mod:`shared.contracts.log_sanitize`."""

from shared.contracts.log_sanitize import (
    safe_log_fingerprint,
    safe_log_id,
    safe_log_value,
)

__all__ = [
    "safe_log_fingerprint",
    "safe_log_id",
    "safe_log_value",
]
