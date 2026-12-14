"""Pydantic field types and error translation for closed ``shared`` contracts (#2873).

Each contract keeps its own model, public parser, and exception class. This
module holds only what several contracts use: the strict closed model
configuration, the common field types, and the translation of a Pydantic
failure into the contract's own exception.

A translated message names field locations and authored rule text only. It
never repeats the rejected input, and the contract exception does not chain the
Pydantic error, because that error holds the input.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, overload
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter, ValidationError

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

#: Closed, strict, immutable: no extra key, no type coercion, no mutation.
CLOSED_STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)
#: A closed input that, like the transport parsers it replaces, also admits any
#: ``Mapping`` for an object and a tuple for a list. Make each scalar field strict.
CLOSED_MAPPING = ConfigDict(extra="forbid", frozen=True)
#: Strict validation for a ``TypeAdapter`` over a non-model type.
STRICT = ConfigDict(strict=True)


def _canonical_uuid_text(value: str) -> str:
    """Return the canonical spelling of a UUID string."""
    try:
        return str(UUID(value))
    except ValueError:
        raise ValueError("must be a valid UUID") from None


def _uuid_value(value: object) -> UUID:
    """Return a UUID from a UUID object or its text form."""
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except ValueError:
        raise ValueError("must be a UUID") from None


def _non_blank(value: str) -> str:
    """Require text that is not empty after whitespace removal; keep it unchanged."""
    if not value.strip():
        raise ValueError("must be a non-empty string")
    return value


def _stripped(value: str) -> str:
    """Require non-blank text and return it without outer whitespace."""
    return _non_blank(value).strip()


def _not_null(value: object) -> object:
    """Reject an explicit null for a field that may only be absent."""
    if value is None:
        raise ValueError("must not be null")
    return value


#: Put on an ``X | None = None`` field that may be absent but never an explicit null.
NotNull = BeforeValidator(_not_null)
#: A UUID string, returned in canonical spelling. Other types are rejected.
UuidText = Annotated[str, AfterValidator(_canonical_uuid_text)]
#: A UUID object or a non-empty UUID string, returned as canonical text.
UuidLikeText = Annotated[
    str,
    BeforeValidator(lambda value: str(value) if isinstance(value, UUID) else value),
    AfterValidator(_canonical_uuid_text),
]
#: A UUID object or UUID text, returned as a UUID object.
UuidValue = Annotated[UUID, BeforeValidator(_uuid_value)]
#: A string that is not blank; returned unchanged.
#: Put after a string bound, so that the bound reports its own failure first.
NOT_BLANK = AfterValidator(_non_blank)
NonBlankText = Annotated[str, NOT_BLANK]
#: A string that is not blank; returned without outer whitespace.
StrippedText = Annotated[str, AfterValidator(_stripped)]
#: A TCP or UDP port number.
Port = Annotated[int, Field(ge=1, le=65535)]
#: An integer greater than zero.
PositiveInt = Annotated[int, Field(gt=0)]


_MUST_BE_OBJECT = "must be an object"
#: Authored phrases for Pydantic's built-in type failures, in the contracts' existing wording.
_TYPE_PHRASES = {
    "dict_type": _MUST_BE_OBJECT,
    "model_type": _MUST_BE_OBJECT,
    "model_attributes_type": _MUST_BE_OBJECT,
    "dataclass_type": _MUST_BE_OBJECT,
    "list_type": "must be a list",
    "tuple_type": "must be a list",
    "string_type": "must be a string",
    "int_type": "must be an integer",
    "bool_type": "must be a boolean",
    "float_type": "must be a number",
    "datetime_type": "must be a datetime",
    "timezone_aware": "must be timezone-aware",
}
#: Authored phrases for bound failures. They name only the declared bound, never the input.
_BOUND_PHRASES = {
    "too_long": "has more than {max_length} items",
    "too_short": "has fewer than {min_length} items",
    "string_too_long": "exceeds {max_length} characters",
    "string_too_short": "is shorter than {min_length} characters",
    "greater_than": "must be greater than {gt}",
    "greater_than_equal": "must be at least {ge}",
    "less_than": "must be less than {lt}",
    "less_than_equal": "must be at most {le}",
}


def checked_by[ValueT](check: Callable[[ValueT], object], message: str) -> AfterValidator:
    """Run an existing check function and report its failure as ``message``."""

    def _check(value: ValueT) -> ValueT:
        """Run ``check`` and replace its failure message with ``message``."""
        try:
            check(value)
        except ValueError:
            raise ValueError(message) from None
        return value

    return AfterValidator(_check)


def one_of(choices: frozenset[str]) -> AfterValidator:
    """Return a validator that admits only a member of an existing closed vocabulary."""
    message = f"must be one of: {', '.join(sorted(choices))}"

    def _member(value: str) -> str:
        """Admit ``value`` only if it is one of ``choices``."""
        if value not in choices:
            raise ValueError(message)
        return value

    return AfterValidator(_member)


#: A key name comes from the caller, so a message echoes at most this many characters of each name.
_MAX_NAME_CHARS = 64
#: A message lists at most this many unexpected or missing field names.
_MAX_LISTED_NAMES = 8


def _name(part: object) -> str:
    """Return a caller-supplied key name, cut to ``_MAX_NAME_CHARS`` characters."""
    text = str(part)
    return text if len(text) <= _MAX_NAME_CHARS else f"{text[:_MAX_NAME_CHARS]}..."


def _location(label: str, loc: tuple[int | str, ...]) -> str:
    """Return ``label`` followed by a readable field path such as ``items[0].name``."""
    path = ""
    for part in loc:
        if isinstance(part, int):
            path += f"[{part}]"
        else:
            path += f".{_name(part)}" if path else _name(part)
    if not path:
        return label
    return f"{label}{path}" if path.startswith("[") else f"{label} {path}"


def contract_error_message(error: ValidationError, label: str) -> str:
    """Return a bounded, input-free message for the first contract violation."""
    details = error.errors(include_url=False, include_input=False)
    for kind, phrase in (("extra_forbidden", "has unexpected field(s)"), ("missing", "is missing field(s)")):
        grouped: dict[str, list[str]] = {}
        for detail in details:
            if detail["type"] == kind:
                *parent, name = detail["loc"]
                grouped.setdefault(_location(label, tuple(parent)), []).append(_name(name))
        if grouped:
            where, names = next(iter(grouped.items()))
            listed = sorted(names)[:_MAX_LISTED_NAMES]
            more = len(names) - len(listed)
            suffix = f" and {more} more" if more else ""
            return f"{where} {phrase}: {', '.join(listed)}{suffix}"
    first = details[0]
    where = _location(label, first["loc"])
    context = first.get("ctx", {})
    bound = _BOUND_PHRASES.get(first["type"])
    authored = context.get("error") or _TYPE_PHRASES.get(first["type"]) or (bound and bound.format(**context))
    if authored is not None:
        return f"{where} {authored}"
    return f"{where}: {first['msg']}"


@overload
def validate_contract[ModelT: BaseModel](
    schema: type[ModelT],
    value: object,
    *,
    error: type[Exception],
    label: str,
    context: dict[str, Any] | None = None,
) -> ModelT:
    """Validate ``value`` against a model class."""


@overload
def validate_contract[ValueT](
    schema: TypeAdapter[ValueT],
    value: object,
    *,
    error: type[Exception],
    label: str,
    context: dict[str, Any] | None = None,
) -> ValueT:
    """Validate ``value`` against a type adapter."""


def validate_contract(
    schema: type[BaseModel] | TypeAdapter[Any],
    value: object,
    *,
    error: type[Exception],
    label: str,
    context: dict[str, Any] | None = None,
) -> object:
    """Validate ``value`` against ``schema`` or raise ``error`` with a translated message.

    ``context`` reaches the model's validators, for a rule that depends on the
    caller's trusted state rather than on the input.
    """
    try:
        if isinstance(schema, TypeAdapter):
            return schema.validate_python(value, context=context)
        return schema.model_validate(value, context=context)
    except ValidationError as exc:
        raise error(contract_error_message(exc, label)) from None
