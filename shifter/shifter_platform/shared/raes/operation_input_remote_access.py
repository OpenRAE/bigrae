"""Compatibility re-export shim for :mod:`shared.contracts.raes.operation_input_remote_access`."""

from shared.contracts.raes.operation_input_remote_access import (
    RaesRemoteAccess,
    parse_remote_access,
)

__all__ = [
    "RaesRemoteAccess",
    "parse_remote_access",
]
