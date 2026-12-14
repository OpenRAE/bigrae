"""Shared Pydantic base models and field types for the serialized RAES plan wire.

The models validate the plan at the separate provisioner trust boundary
(ADR-032-R7). They are frozen and process-local: they are never persisted,
published, hashed, or dispatched in place of the original serialized plan.
Scalar fields are strict, so ``True`` never becomes a port and ``"2"`` never
becomes a count. Containers accept a list or a tuple.
"""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, StrictStr, StringConstraints, model_validator

__all__ = [
    "Bounded256",
    "Bounded1024",
    "CanonicalOrEmpty",
    "CanonicalText",
    "ClosedWireModel",
    "NonBlank",
    "NonEmpty",
    "NullableObject",
    "OptionalName",
    "Port",
    "PositiveNumber",
    "Sha256Digest",
    "WireModel",
    "blank_as_none",
]


class WireModel(BaseModel):
    """Frozen wire model that ignores producer fields outside the realization projection."""

    model_config = ConfigDict(frozen=True, extra="ignore", hide_input_in_errors=True, allow_inf_nan=False)


class ClosedWireModel(WireModel):
    """Wire model whose field set is closed by the plan contract."""

    model_config = ConfigDict(extra="forbid")


class NullableObject(WireModel):
    """Optional nested object: an explicit ``null`` reads as an empty object.

    A present value of another type still fails, so a malformed object never
    becomes a backend default.
    """

    @model_validator(mode="before")
    @classmethod
    def _null_is_empty(cls, data: object) -> object:
        """Read an explicit ``null`` as the empty object."""
        return {} if data is None else data


#: A string with at least one non-space character, kept verbatim.
NonBlank = Annotated[StrictStr, StringConstraints(pattern=r"\S")]
#: A string with at least one character, kept verbatim.
NonEmpty = Annotated[StrictStr, StringConstraints(min_length=1)]
#: A non-empty string without surrounding whitespace.
CanonicalText = Annotated[StrictStr, StringConstraints(pattern=re.compile(r"\A\S(?:.*\S)?\Z", re.DOTALL))]
#: The empty string (omitted policy term) or a canonical string.
CanonicalOrEmpty = Annotated[StrictStr, StringConstraints(pattern=re.compile(r"\A(?:\S(?:.*\S)?)?\Z", re.DOTALL))]
#: An optional authored name: empty, or a string with at least one non-space character.
OptionalName = Annotated[StrictStr, StringConstraints(pattern=re.compile(r"\A\Z|\S"))]
Bounded256 = Annotated[StrictStr, StringConstraints(min_length=1, max_length=256)]
Bounded1024 = Annotated[StrictStr, StringConstraints(min_length=1, max_length=1024)]
Sha256Digest = Annotated[StrictStr, StringConstraints(pattern=r"^sha256:[a-f0-9]{64}$")]
Port = Annotated[StrictInt, Field(ge=1, le=65535)]
PositiveNumber = Annotated[StrictInt, Field(gt=0)] | Annotated[StrictFloat, Field(gt=0)]


def blank_as_none(value: str | None) -> str | None:
    """Return the stripped string, or ``None`` when it is absent or blank."""
    return (value or "").strip() or None
