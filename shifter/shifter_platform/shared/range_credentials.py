"""Compatibility re-export shim for :mod:`shared.contracts.range_credentials`."""

from shared.contracts.range_credentials import (
    MAX_ROTATED,
    OPERATIONS,
    RESOURCE,
    ROTATION_INTERVAL,
    RangeCredentialRotationInput,
    RangeCredentialRotationReceipt,
    parse_rotation_input,
    parse_rotation_receipt,
    parse_rotation_result,
)

__all__ = [
    "MAX_ROTATED",
    "OPERATIONS",
    "RESOURCE",
    "ROTATION_INTERVAL",
    "RangeCredentialRotationInput",
    "RangeCredentialRotationReceipt",
    "parse_rotation_input",
    "parse_rotation_receipt",
    "parse_rotation_result",
]
