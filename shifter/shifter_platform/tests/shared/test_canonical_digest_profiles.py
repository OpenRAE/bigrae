"""Fixed digest values for each canonical JSON digest profile in ``shared`` (#2873).

The expected values are literal. They were computed with the serializers that
were in use before the digest call sites moved to one function, so a changed
serialization option, prefix, or truncation fails here.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from shared.audit.integrity import canonical_record_digest
from shared.capacity.catalog import load_catalog
from shared.contracts.operation_envelope import canonical_payload_digest
from shared.contracts.raes.completion_evidence import plan_digest
from shared.contracts.range_cells import RangeCellContractError, validate_scenario_artifact
from shared.contracts.schemas._raes_validation import canonical_raes_payload_digest
from tests.shared.capacity.test_catalog import VALID as VALID_CATALOG

# Keys out of order, nested objects, a float, null, a boolean, and non-ASCII text.
_VALUE = {"zeta": [1, 2.5, None, True], "alpha": "café ☃", "mid": {"b": 1, "a": "x"}}
_ASCII_ESCAPED = "sha256:cf0b51dc5275d85440de246590097d5236a7b45cd8ca856081fd573b490d4837"
_LITERAL_UNICODE_ENVELOPE = "sha256:48c916e4897a03fb6f98ffd00186b8beae5759d179879d24c55f58340a627aae"
_AUDIT_RECORD_HEX = "f144df3df6b74a44641714286522b27cff8521c51b536d6c2e300b4f1c165521"
_CATALOG_VERSION = "41631742e711c1df"


def test_operation_payload_digest_escapes_non_ascii() -> None:
    assert canonical_payload_digest(_VALUE) == _ASCII_ESCAPED


def test_raes_sidecar_digest_escapes_non_ascii() -> None:
    assert canonical_raes_payload_digest(_VALUE) == _ASCII_ESCAPED


def test_completion_plan_digest_escapes_non_ascii() -> None:
    assert plan_digest(_VALUE) == _ASCII_ESCAPED


def test_payload_digest_keeps_non_finite_numbers() -> None:
    assert canonical_payload_digest({"value": float("nan")}).startswith("sha256:")


def test_completion_plan_digest_rejects_non_finite_numbers() -> None:
    with pytest.raises(ValueError):
        plan_digest({"value": float("nan")})


def test_scenario_artifact_digest_keeps_literal_unicode() -> None:
    envelope = {"spec_schema": "range_spec", "spec_version": "1", "payload": _VALUE}

    assert validate_scenario_artifact(envelope | {"digest": _LITERAL_UNICODE_ENVELOPE})["digest"] == (
        _LITERAL_UNICODE_ENVELOPE
    )
    with pytest.raises(RangeCellContractError, match="digest mismatch"):
        validate_scenario_artifact(envelope | {"digest": _ASCII_ESCAPED})


def test_audit_record_digest_is_unprefixed_literal_unicode_hex() -> None:
    record = {
        "action": "update",
        "actor_id": None,
        "actor_type": "principal",
        "canonicalization_version": 2,
        "chain_generation": 1,
        "context": "ctx",
        "deployment_scope": "scope",
        "entity_id": 7,
        "entity_ref": "ref",
        "entity_type": "range",
        "event_id": UUID("00000000-0000-4000-8000-000000000001"),
        "new_state": {"name": "café ☃"},
        "previous_digest": None,
        "previous_state": None,
        "recorded_at": datetime(2026, 12, 13, 1, 2, 3, 4, tzinfo=UTC),
        "request_id": "req",
        "sequence": 1,
        "source_ip": "10.0.0.1",
        "user_agent": "ua",
        "actor_principal_uuid": UUID("00000000-0000-4000-8000-000000000002"),
    }

    assert canonical_record_digest(record) == _AUDIT_RECORD_HEX


def test_capacity_catalog_version_is_truncated_unprefixed_hex() -> None:
    assert load_catalog(VALID_CATALOG).policy_version == _CATALOG_VERSION
