"""Compatibility re-export shim for :mod:`shared.contracts.model_validation`."""

from shared.contracts.model_validation import (
    CLOSED_MAPPING,
    CLOSED_STRICT,
    NOT_BLANK,
    STRICT,
    NonBlankText,
    NotNull,
    Port,
    PositiveInt,
    StrippedText,
    UuidLikeText,
    UuidText,
    UuidValue,
    checked_by,
    contract_error_message,
    one_of,
    validate_contract,
)

__all__ = [
    "CLOSED_MAPPING",
    "CLOSED_STRICT",
    "NOT_BLANK",
    "STRICT",
    "NonBlankText",
    "NotNull",
    "Port",
    "PositiveInt",
    "StrippedText",
    "UuidLikeText",
    "UuidText",
    "UuidValue",
    "checked_by",
    "contract_error_message",
    "one_of",
    "validate_contract",
]
