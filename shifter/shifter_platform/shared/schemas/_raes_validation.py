"""Compatibility re-export shim for :mod:`shared.contracts.schemas._raes_validation`."""

from shared.contracts.schemas._raes_validation import (
    DIAGNOSTIC_REF_KEYS,
    JsonObject,
    JsonValue,
    RaesRecordError,
    Scalar,
    _reject_secret_key,
    _reject_secret_value,
    _require_aware_datetime,
    _require_digest,
    _require_json_size,
    _require_single_line_ref,
    _require_uuid,
    _validate_json_value,
    canonical_raes_payload_digest,
    validate_diagnostic_refs,
)

__all__ = [
    "DIAGNOSTIC_REF_KEYS",
    "JsonObject",
    "JsonValue",
    "RaesRecordError",
    "Scalar",
    "_reject_secret_key",
    "_reject_secret_value",
    "_require_aware_datetime",
    "_require_digest",
    "_require_json_size",
    "_require_single_line_ref",
    "_require_uuid",
    "_validate_json_value",
    "canonical_raes_payload_digest",
    "validate_diagnostic_refs",
]
