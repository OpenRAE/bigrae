"""Closed warm-pool ``activate`` operation-input contract (#28, ADR-039-R11).

``shared.operation_envelope`` owns the transport shape; this module owns the
bounded ``payload`` the Engine materializes into an ``OperationInput`` for a
warm-pool ``activate`` generation, and the fail-closed parser the provisioner runs
before it rotates or scrubs anything on a claimed generation.

Warm-prepare reuses the ordinary RAES provision input (:mod:`shared.raes.operation_input`),
which is deliberately ownership-neutral. Activation is the *only* warm operation
that carries a claimant identity, and it carries exactly the trusted
owner/workspace/product projection needed to create fresh claimant-specific access
and prove isolation -- nothing more. The claimant identity is loaded from this
immutable operation input, never from HTTP, environment, or process arguments
(preflight #28 security gate 6).

Deliberately absent: any secret or credential material, provider inventory,
policy JSON, registry rows, or command fragments. The provisioner resolves secret
stores itself at the current-owner boundary; this input carries references and
bounded identity metadata only.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field

from shared.contracts.identity_scope import PrincipalRef, ResourceScope
from shared.contracts.model_validation import CLOSED_MAPPING, NOT_BLANK, validate_contract
from shared.contracts.raes.operation_input import (
    RaesOperationInput,
    RaesOperationInputError,
    parse_raes_operation_input,
)

__all__ = [
    "ActivationClaimant",
    "ActivationGeneration",
    "ActivationInput",
    "ActivationInputError",
    "build_activation_input",
    "parse_activation_input",
]

#: Schema tag so a future change to the activation projection cannot be read under
#: an older parser. Bump when a field's meaning changes or a field is added/removed.
ACTIVATION_SCHEMA = "range-warm-activation/v2"


class ActivationInputError(Exception):
    """The activation operation input is not a valid, bounded projection."""


def _require(condition: bool, message: str) -> None:
    """Raise :class:`ActivationInputError` with ``message`` unless ``condition`` holds."""
    if not condition:
        raise ActivationInputError(message)


def _canonical_identity(value: object) -> UUID:
    """Parse one canonical non-nil UUID identity."""
    try:
        parsed = UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        raise ValueError("must be a UUID") from None
    if parsed.int == 0 or str(value) != str(parsed):
        raise ValueError("must be a canonical non-nil UUID")
    return parsed


def _activation_schema(value: object) -> object:
    """Require the current activation schema tag."""
    if value != ACTIVATION_SCHEMA:
        raise ValueError(f"must be {ACTIVATION_SCHEMA!r}")
    return value


_Identity = Annotated[UUID, BeforeValidator(_canonical_identity)]
_Text64 = Annotated[str, Field(strict=True, max_length=64), NOT_BLANK]


class _ActivationPayload(BaseModel):
    """The exact activation projection; every key is required.

    ``raes_input`` is the full ownership-neutral RAES realization projection for
    the claimed generation (plan, participant-access bindings, and image
    candidates). The provisioner uses it to locate the realized hosts and
    accounts, and to realize the claimant's fresh access after it scrubs the
    pre-claim state. Its own parser validates it.
    """

    model_config = CLOSED_MAPPING

    schema_tag: Annotated[Any, Field(alias="schema"), AfterValidator(_activation_schema)]
    claimant_principal_uuid: _Identity
    claimant_principal_kind: object
    scope_kind: object
    account_uuid: _Identity | None
    organization_uuid: _Identity | None
    workspace_uuid: _Identity | None
    range_source: _Text64
    instantiation_purpose: _Text64
    range_backend: Annotated[str, Field(strict=True, max_length=8), NOT_BLANK]
    legacy_range_id: Annotated[int, Field(strict=True, gt=0)]
    compatibility_digest: Annotated[str, Field(strict=True, max_length=80), NOT_BLANK]
    prepared_generation_fence: _Text64
    raes_input: object


@dataclass(frozen=True)
class ActivationInput:
    """The parsed, validated claimant projection for one warm activation."""

    claimant: PrincipalRef
    scope: ResourceScope
    range_source: str
    instantiation_purpose: str
    range_backend: str
    #: The realized warm generation's opaque naming key (its ``Range.id``), used to
    #: reconstruct deterministic cloud-resource and secret names for the generation
    #: being activated. Never used to select or authorize an Engine row.
    legacy_range_id: int
    #: The expected compatibility digest of the claimed generation (fence): the
    #: provisioner refuses to activate a generation whose realized digest differs.
    compatibility_digest: str
    #: The expected warm-prepare adapter-state generation (the prepare operation_id):
    #: a stale prepare result cannot be activated (generation fencing, ADR-043).
    prepared_generation_fence: str
    #: The parsed ownership-neutral RAES realization projection for the generation.
    raes_input: RaesOperationInput


def parse_activation_input(payload: object) -> ActivationInput:
    """Validate an activation operation-input payload and return the projection.

    Fails closed on an unexpected or missing key, a non-mapping payload, a wrong
    schema tag, a non-positive identity, an over-long username, or a blank fence.
    """
    fields = validate_contract(_ActivationPayload, payload, error=ActivationInputError, label="activation input")
    try:
        raes_input = parse_raes_operation_input(fields.raes_input)
    except RaesOperationInputError as exc:
        raise ActivationInputError(f"activation input raes_input is invalid: {exc}") from None
    _require(not raes_input.gcp_projects, "registered project ranges are not eligible for warm activation")
    try:
        principal = PrincipalRef(
            fields.claimant_principal_uuid,
            cast(Literal["human", "service"], fields.claimant_principal_kind),
        )
        scope = ResourceScope(
            cast(Literal["installation", "account"], fields.scope_kind),
            fields.account_uuid,
            fields.organization_uuid,
            fields.workspace_uuid,
        )
    except Exception:  # noqa: BLE001  # fail-closed authority boundary; suppress private causes
        raise ActivationInputError("activation input claimant or scope is invalid") from None
    return ActivationInput(
        claimant=principal,
        scope=scope,
        range_source=fields.range_source,
        instantiation_purpose=fields.instantiation_purpose,
        range_backend=fields.range_backend,
        legacy_range_id=fields.legacy_range_id,
        compatibility_digest=fields.compatibility_digest,
        prepared_generation_fence=fields.prepared_generation_fence,
        raes_input=raes_input,
    )


@dataclass(frozen=True)
class ActivationClaimant:
    """The trusted claimant identity projection for one warm activation."""

    principal: PrincipalRef
    scope: ResourceScope


@dataclass(frozen=True)
class ActivationGeneration:
    """The claimed warm generation's realization-identity projection."""

    range_source: str
    instantiation_purpose: str
    range_backend: str
    legacy_range_id: int
    compatibility_digest: str
    prepared_generation_fence: str


def build_activation_input(
    *,
    claimant: ActivationClaimant,
    generation: ActivationGeneration,
    raes_input: Mapping[str, Any],
) -> dict[str, Any]:
    """Compose and validate the activation operation-input payload in one step.

    Returns the JSON-serialisable payload for ``build_operation_envelope``.
    ``raes_input`` is the ownership-neutral RAES realization projection built by
    ``engine.services._launch.operation_inputs`` (already validated by ``build_raes_operation_input``).
    """
    payload = {
        "schema": ACTIVATION_SCHEMA,
        "claimant_principal_uuid": str(claimant.principal.uuid),
        "claimant_principal_kind": claimant.principal.kind,
        "scope_kind": claimant.scope.kind,
        "account_uuid": str(claimant.scope.account_uuid) if claimant.scope.account_uuid else None,
        "organization_uuid": str(claimant.scope.organization_uuid) if claimant.scope.organization_uuid else None,
        "workspace_uuid": str(claimant.scope.workspace_uuid) if claimant.scope.workspace_uuid else None,
        "range_source": generation.range_source,
        "instantiation_purpose": generation.instantiation_purpose,
        "range_backend": generation.range_backend,
        "legacy_range_id": generation.legacy_range_id,
        "compatibility_digest": generation.compatibility_digest,
        "prepared_generation_fence": generation.prepared_generation_fence,
        "raes_input": dict(raes_input),
    }
    parse_activation_input(payload)
    return payload
