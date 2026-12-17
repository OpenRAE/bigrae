"""Closed input and receipt for the native ``range-credentials rotate`` operation.

Engine writes the input; the provisioner reads it. The input carries the range's
RAES operation projection, so the provisioner rebuilds the management channel of
each guest from the same immutable facts that realized the range. The receipt
carries a count only. No field carries a credential value.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from shared.contracts.exceptions import ValidationError

RESOURCE = "range-credentials"
OPERATIONS = frozenset({"rotate"})
#: Age at which a ready range's per-range credentials rotate.
ROTATION_INTERVAL = timedelta(days=30)
#: Upper bound on the credentials that one range can hold.
MAX_ROTATED = 4096


class _Closed(BaseModel):
    """A frozen model that refuses unknown fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class RangeCredentialRotationInput(_Closed):
    """One rotation's native operation input."""

    rotation_id: UUID
    generation: UUID
    range_request_id: UUID
    raes_input: dict[str, Any]


class RangeCredentialRotationReceipt(_Closed):
    """The closed result of one completed rotation."""

    rotation_id: UUID
    rotated: Annotated[int, Field(ge=0, le=MAX_ROTATED)]


def parse_rotation_input(payload: object) -> RangeCredentialRotationInput:
    """Validate a native ``range-credentials`` operation input."""
    return RangeCredentialRotationInput.model_validate(payload)


def parse_rotation_receipt(payload: object) -> RangeCredentialRotationReceipt:
    """Validate a closed ``range-credentials`` operation receipt."""
    return RangeCredentialRotationReceipt.model_validate(payload)


def parse_rotation_result(payload: dict[str, Any], _spec: object) -> dict[str, Any]:
    """Return the closed receipt of a terminal ``range-credentials`` operation result."""
    try:
        return parse_rotation_receipt(payload).model_dump(mode="json")
    except ValueError:
        raise ValidationError("Range credential rotation receipt unavailable") from None
