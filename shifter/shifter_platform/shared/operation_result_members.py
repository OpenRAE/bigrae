"""Compatibility re-export shim for :mod:`shared.contracts.operation_result_members`."""

from shared.contracts.operation_result_members import (
    RAES_MEMBER_CHANNELS,
    RAES_MEMBER_OPTIONAL_KEYS,
    RAES_MEMBER_REQUIRED_KEYS,
    _parse_private_host_results,
    _parse_raes_members,
)

__all__ = [
    "RAES_MEMBER_CHANNELS",
    "RAES_MEMBER_OPTIONAL_KEYS",
    "RAES_MEMBER_REQUIRED_KEYS",
    "_parse_private_host_results",
    "_parse_raes_members",
]
