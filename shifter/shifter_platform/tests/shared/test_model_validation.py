"""Shared Pydantic field types and error translation for closed contracts (#2873)."""

from __future__ import annotations

from uuid import UUID

import pytest
from pydantic import BaseModel, TypeAdapter, field_validator

from shared.contracts.model_validation import (
    CLOSED_STRICT,
    STRICT,
    NonBlankText,
    Port,
    PositiveInt,
    StrippedText,
    UuidText,
    UuidValue,
    validate_contract,
)

_SECRET = "AKIAABCDEFGHIJKLMNOP"


class _ContractError(ValueError):
    pass


class _Inner(BaseModel):
    model_config = CLOSED_STRICT

    name: StrippedText


class _Sample(BaseModel):
    model_config = CLOSED_STRICT

    identifier: UuidText
    owner: UuidValue | None = None
    count: PositiveInt = 1
    port: Port = 22
    label: NonBlankText = "x"
    items: list[_Inner] = []

    @field_validator("label")
    @classmethod
    def _no_secret(cls, value: str) -> str:
        if value == _SECRET:
            raise ValueError("must not carry a credential")
        return value


def _parse(value: object) -> _Sample:
    return validate_contract(_Sample, value, error=_ContractError, label="sample")


def test_uuid_text_is_canonicalized() -> None:
    assert _parse({"identifier": "A0000000-0000-4000-8000-000000000001"}).identifier == (
        "a0000000-0000-4000-8000-000000000001"
    )


def test_uuid_value_accepts_objects_and_text() -> None:
    owner = UUID("00000000-0000-4000-8000-000000000002")

    assert _parse({"identifier": str(owner), "owner": owner}).owner == owner
    assert _parse({"identifier": str(owner), "owner": str(owner)}).owner == owner


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ({"identifier": "not-a-uuid"}, "sample identifier must be a valid UUID"),
        ({"identifier": 1}, "sample identifier must be a string"),
        ({"identifier": "00000000-0000-4000-8000-000000000001", "owner": "x"}, "sample owner must be a UUID"),
        ({"identifier": "00000000-0000-4000-8000-000000000001", "count": True}, "sample count"),
        ({"identifier": "00000000-0000-4000-8000-000000000001", "count": "1"}, "sample count"),
        ({"identifier": "00000000-0000-4000-8000-000000000001", "count": 0}, "sample count"),
        ({"identifier": "00000000-0000-4000-8000-000000000001", "port": 65536}, "sample port"),
        ({"identifier": "00000000-0000-4000-8000-000000000001", "label": " "}, "sample label must be a non-empty"),
        ({"identifier": "00000000-0000-4000-8000-000000000001", "items": [{"name": ""}]}, "sample items[0].name"),
        (
            {"identifier": "00000000-0000-4000-8000-000000000001", "b": 1, "a": 2},
            "sample has unexpected field(s): a, b",
        ),
        ({"identifier": "00000000-0000-4000-8000-000000000001", "items": [{"x": 1}]}, "sample items[0] has unexpected"),
        ({}, "sample is missing field(s): identifier"),
    ],
)
def test_violations_raise_the_contract_error_with_a_located_message(value: object, message: str) -> None:
    with pytest.raises(_ContractError) as caught:
        _parse(value)

    assert message in str(caught.value)


def test_rejected_input_never_appears_in_the_message_or_the_exception_chain() -> None:
    with pytest.raises(_ContractError) as caught:
        _parse({"identifier": "00000000-0000-4000-8000-000000000001", "label": _SECRET})

    assert str(caught.value) == "sample label must not carry a credential"
    assert _SECRET not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True


def test_type_adapters_use_the_same_translation() -> None:
    adapter = TypeAdapter(list[UuidText], config=STRICT)

    with pytest.raises(_ContractError, match=r"^ids\[1\] must be a valid UUID$"):
        validate_contract(adapter, ["00000000-0000-4000-8000-000000000001", "x"], error=_ContractError, label="ids")


def test_caller_supplied_key_names_are_bounded_in_the_message() -> None:
    extras = {f"{index:02d}{'k' * 500}": 1 for index in range(40)}

    with pytest.raises(_ContractError) as caught:
        _parse({"identifier": "00000000-0000-4000-8000-000000000001", **extras})

    message = str(caught.value)
    assert message.startswith("sample has unexpected field(s): 00" + "k" * 62 + "...")
    assert message.endswith(" and 32 more")
    assert message.count("...") == 8
    assert len(message) < 700


def test_caller_supplied_mapping_keys_are_bounded_in_the_location() -> None:
    adapter = TypeAdapter(dict[str, UuidText], config=STRICT)

    with pytest.raises(_ContractError) as caught:
        validate_contract(adapter, {"k" * 500: "x"}, error=_ContractError, label="refs")

    assert str(caught.value) == f"refs {'k' * 64}... must be a valid UUID"
