"""Compatibility re-export shim for :mod:`shared.contracts.operation_envelope`."""

from shared.contracts.operation_envelope import (
    ACCEPTED_CONTRACT_VERSIONS,
    AUTHORITY_CONTRACT_VERSION,
    CONTRACT_KEY,
    CONTRACT_VERSION,
    MAX_ENVELOPE_BYTES,
    MAX_RAES_INPUT_BYTES,
    OPERATIONS,
    RESOURCES,
    OperationEnvelopeError,
    build_operation_envelope,
    canonical_payload_digest,
    validate_operation_envelope,
)

__all__ = [
    "ACCEPTED_CONTRACT_VERSIONS",
    "AUTHORITY_CONTRACT_VERSION",
    "CONTRACT_KEY",
    "CONTRACT_VERSION",
    "MAX_ENVELOPE_BYTES",
    "MAX_RAES_INPUT_BYTES",
    "OPERATIONS",
    "RESOURCES",
    "OperationEnvelopeError",
    "build_operation_envelope",
    "canonical_payload_digest",
    "validate_operation_envelope",
]
