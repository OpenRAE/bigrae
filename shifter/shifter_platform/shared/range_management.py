"""Compatibility re-export shim for :mod:`shared.contracts.range_management`."""

from shared.contracts.range_management import (
    validate_management_access,
    validate_management_targets,
)

__all__ = [
    "validate_management_access",
    "validate_management_targets",
]
