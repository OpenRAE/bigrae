"""Closed, versioned transport envelope for the provisioner operation boundary.

ADR-043: the engine and the separately deployed provisioner exchange operation
inputs and results as one operation-shaped envelope anchored to the canonical
``operation_id`` generation, not as ORM/table projections. This module owns the
*transport* shape and the canonical digest; the bounded operation-specific
``payload`` composes the existing persisted contracts (RangeSpec / RAES
ProvisioningPlan / ``shared.range_cells`` / ``shared.remote_access`` / …) and is
validated by those contracts, not re-modelled here.

This module stays dependency-light: the standalone provisioner image imports it
without loading Django or the platform schema graph. There is exactly one native
shared boundary error type; callers do not add a parallel exception hierarchy.
"""

from __future__ import annotations

import json
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, model_validator
from shifter_adapter_sdk.runtime import Digest, canonical_digest

from shared.contracts.exceptions import ValidationError as OperationEnvelopeError
from shared.contracts.model_validation import CLOSED_STRICT, UuidText, one_of, validate_contract

__all__ = [
    "ACCEPTED_CONTRACT_VERSIONS",
    "AUTHORITY_CONTRACT_VERSION",
    "CONTRACT_KEY",
    "CONTRACT_VERSION",
    "MAX_ENVELOPE_BYTES",
    "OPERATIONS",
    "RESOURCES",
    "OperationEnvelopeError",
    "build_operation_envelope",
    "canonical_payload_digest",
    "validate_operation_envelope",
]

CONTRACT_KEY = "shifter.provisioner-operation"
# Contract version is independent of application / image release versions. Both
# producer and consumer honour a rolling compatibility window; removing an
# accepted version requires evidence no retained input or replayable result
# still uses it (ADR-043-R2/R7).
CONTRACT_VERSION = "1"
AUTHORITY_CONTRACT_VERSION = "2"
ACCEPTED_CONTRACT_VERSIONS = frozenset({CONTRACT_VERSION, AUTHORITY_CONTRACT_VERSION})

# Closed discriminators. The specific operation legal for a resource is enforced
# by the domain authorization (engine.services._launch.intents); the envelope only bounds
# the vocabulary so an unknown discriminator fails closed at the wire.
RESOURCES = frozenset(
    {"range", "raes-range", "ngfw", "vpn-profile", "range-project", "worker-trial", "range-credentials"}
)
# ``activate`` (#28, ADR-039-R11) hands an atomically claimed warm generation to
# its claimant with fresh, fully sanitized access. Like every other value here it
# is only a wire discriminator; engine.services._launch.intents authorizes which resource
# may carry it (raes-range only).
OPERATIONS = frozenset(
    {
        "register",
        "verify",
        "provision",
        "destroy",
        "pause",
        "resume",
        "deprovision",
        "start",
        "stop",
        "activate",
        "issue",
        "revoke",
        "refresh-crl",
        "purge",
        # worker-trial (#2743): run a trial, or collect one without starting it.
        "run",
        "collect",
        # range-credentials: rotate a ready range's per-range access credentials.
        "rotate",
    }
)

# Bounded transport size; operation payloads compose reference-only contracts and
# must never carry raw provider state, so a few hundred KiB is generous.
MAX_ENVELOPE_BYTES = 262144
# Native cloud declarations occur in both plan resources and operations. Keep
# room for that valid producer output plus retained preparation and cleanup.
MAX_RAES_INPUT_BYTES = 16 * 1024 * 1024


def envelope_byte_limit(value: dict[str, Any]) -> int:
    """Only native plan inputs need a larger bound; result budgets stay unchanged."""
    payload = value.get("payload", {})
    if value.get("resource") == "range-credentials" and isinstance(payload, dict):
        # A rotation carries the range's RAES projection under ``raes_input``.
        payload = payload.get("raes_input", {})
    if (
        value.get("resource") in {"raes-range", "range-credentials"}
        and isinstance(payload, dict)
        and isinstance(payload.get("plan"), dict)
        and payload["plan"].get("kind") == "raes_provisioning_plan"
    ):
        return MAX_RAES_INPUT_BYTES
    return MAX_ENVELOPE_BYTES


ContractDict = dict[str, Any]


class _OperationEnvelope(BaseModel):
    """The closed transport shape; ``authority_digest`` exists only in version 2."""

    model_config = CLOSED_STRICT

    contract_version: Annotated[str, one_of(ACCEPTED_CONTRACT_VERSIONS)]
    operation_id: UuidText
    request_id: UuidText
    resource: Annotated[str, one_of(RESOURCES)]
    operation: Annotated[str, one_of(OPERATIONS)]
    payload: dict[str, Any]
    authority_digest: Digest | None = None

    @model_validator(mode="after")
    def _version_fields(self) -> _OperationEnvelope:
        """Version 1 forbids ``authority_digest``; version 2 requires it."""
        present = "authority_digest" in self.model_fields_set
        if self.contract_version != AUTHORITY_CONTRACT_VERSION and present:
            raise ValueError("has unexpected field(s): authority_digest")
        if self.contract_version == AUTHORITY_CONTRACT_VERSION and self.authority_digest is None:
            raise ValueError("authority_digest must be a canonical SHA-256 digest")
        return self


def canonical_payload_digest(payload: object, *, ensure_ascii: bool = True, allow_nan: bool = True) -> str:
    """Return the one canonical ``sha256:`` JSON digest in ``shared``, independent of key order.

    Result identity replay detection compares this digest: the same result
    identity with an equal digest is a harmless replay; an unequal digest is a
    conflict that must fail closed (ADR-043-R2). The defaults keep the operation
    and RAES record bytes. A caller with a retained digest selects the options
    that keep its existing bytes; a request never selects them.
    """
    return canonical_digest(payload, ensure_ascii=ensure_ascii, allow_nan=allow_nan)


def validate_operation_envelope(envelope: object) -> ContractDict:
    """Validate the transport envelope shape and return the normalized copy.

    Closed on keys, types, enum values, UUID form, and serialized byte size. This
    is the wire contract only; the bounded ``payload`` is validated by the
    operation-specific contract it composes, not here.
    """
    model = validate_contract(_OperationEnvelope, envelope, error=OperationEnvelopeError, label="operation envelope")
    normalized: ContractDict = model.model_dump(exclude={"authority_digest"})
    if model.authority_digest is not None:
        normalized["authority_digest"] = model.authority_digest

    serialized = json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode("utf-8")
    limit = envelope_byte_limit(normalized)
    if len(serialized) > limit:
        raise OperationEnvelopeError(f"operation envelope exceeds {limit} bytes ({len(serialized)} bytes)")
    return normalized


def build_operation_envelope(
    *,
    operation_id: str | UUID,
    request_id: str | UUID,
    resource: str,
    operation: str,
    payload: ContractDict,
    contract_version: str = CONTRACT_VERSION,
    authority_digest: str | None = None,
) -> ContractDict:
    """Construct and validate an operation envelope in one step."""
    envelope = {
        "contract_version": contract_version,
        "operation_id": str(operation_id),
        "request_id": str(request_id),
        "resource": resource,
        "operation": operation,
        "payload": payload,
    }
    if authority_digest is not None:
        envelope["authority_digest"] = authority_digest
    return validate_operation_envelope(envelope)
