"""Compatibility re-export shim for :mod:`shared.contracts.schemas.raes_operation`."""

from shared.contracts.schemas.raes_operation import (
    DIAGNOSTIC_REF_KEYS,
    RaesOperationRecordData,
    RaesOperationRecordError,
    ValidatedRaesOperationRecord,
    canonical_raes_payload_digest,
    validate_raes_operation_record,
)

__all__ = [
    "DIAGNOSTIC_REF_KEYS",
    "RaesOperationRecordData",
    "RaesOperationRecordError",
    "ValidatedRaesOperationRecord",
    "canonical_raes_payload_digest",
    "validate_raes_operation_record",
]
