"""Closed payload shapes for the operation-result contract (ADR-043).

Split out of ``operation_results.py`` (Sonar S104), which grew past the
file-size budget when the RAES family was added in phase 5 (#1837). The seam is
deliberate rather than arbitrary: this module owns *what a result payload looks
like and how it is validated*, while ``operation_results`` owns *which steps
exist for a (resource, operation), what order they may arrive in, and how a
result is identified*.

Dependencies point one way -- ``operation_results`` imports this module, never
the reverse -- so the step tables can compose these shapes without a cycle.

Dependency-light on purpose: the standalone provisioner image imports this
without Django or the platform schema graph.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, Field, ValidationInfo, field_validator

from shared.contracts.enums import ResourceStatus
from shared.contracts.exceptions import ValidationError as OperationResultError
from shared.contracts.model_validation import CLOSED_STRICT, NotNull, UuidText, one_of, validate_contract
from shared.contracts.operation_result_members import _parse_private_host_results, _parse_raes_members
from shared.contracts.raes.status import RAES_OPERATION_STATES, RAES_STATE_SUCCEEDED
from shared.contracts.range_credentials import parse_rotation_result
from shared.contracts.worker_trial import parse_worker_trial_result

__all__ = [
    "MAX_DIAGNOSTIC_CHARS",
    "MAX_INSTANCE_OUTCOMES",
    "MAX_RAES_MEMBERS",
    "MAX_SNAPSHOT_RESOURCES",
    "NGFW_STATE_KEYS",
    "PARSERS",
    "REASON_CODES",
    "SNAPSHOT_ENTRY_KEYS",
    "OperationResultError",
    "Shape",
    "StepSpec",
    "failure",
    "progress",
    "raes_progress",
    "raes_ready",
    "raes_snapshot",
    "raes_success",
    "success",
]


class Shape(StrEnum):
    """Which closed payload parser a step uses."""

    INSTANCES = "instances"
    NGFW = "ngfw"
    RANGE_TERMINAL = "range_terminal"
    FAILURE = "failure"
    RAES_OPERATION = "raes_operation"
    RAES_SNAPSHOT = "raes_snapshot"
    RAES_READY = "raes_ready"
    VPN_PKI = "vpn_pki"
    WORKER_TRIAL = "worker_trial"
    RANGE_CREDENTIALS = "range_credentials"
    GCP_PROJECT = "gcp_project"


# Result kinds mirror ``engine.models.OperationResultKind`` without importing
# Django; the applier cross-checks the stored kind against this table.
_RESOURCE_STATE = "RESOURCE_STATE"
_TERMINAL_SUCCESS = "TERMINAL_SUCCESS"
_TERMINAL_FAILURE = "TERMINAL_FAILURE"

# Field label used in every parser error, so a caller can tell which contract
# rejected the value.
_PAYLOAD_FIELD = "result payload"

# Bounded per ADR-043: results carry summaries, never snapshots.
MAX_INSTANCE_OUTCOMES = 256
MAX_DIAGNOSTIC_CHARS = 512
# The RAES runtime snapshot is already byte-bounded by ``realization.plan.snapshot`` before
# it is published; this is the transport-side count bound so an oversized
# topology fails at the wire rather than at the sidecar's size validator.
MAX_SNAPSHOT_RESOURCES = 512

# Exactly the bounded fields ``realization.plan.snapshot.snapshot_resources`` emits. RAES
# addresses are compiled handles carrying no authored values or infrastructure
# detail, which is what makes the snapshot safe for the redacted sidecar; an IP,
# hostname, or provider id appearing here would defeat that.
SNAPSHOT_ENTRY_KEYS = frozenset({"address", "resource_type", "status"})

# Upper bound on realized members in one RAES terminal-ready result (#1710). The
# bounded per-member key set and its fail-closed parser live in
# ``operation_result_members`` (split out for Sonar S104).
MAX_RAES_MEMBERS = 256

# Closed failure vocabulary. An authored code, never an exception string.
REASON_CODES = frozenset(
    {
        "cloud_operation_failed",
        "cloud_timeout",
        "dependency_unavailable",
        "invalid_state",
        "internal_error",
        # ADR-039 unsupported-capability (issue #614): the range's realized asset
        # mix cannot be losslessly paused/resumed on its substrate adapter, so the
        # operation is refused before any mutation rather than faking success.
        "unsupported_capability",
    }
)

# The provider-neutral NGFW state already shaped by
# ``ngfw.provider_state._build_provider_state``. Raw Terraform output is not
# transported; only these normalized fields are.
NGFW_STATE_KEYS = frozenset(
    {
        "cloud_provider",
        "route_next_hop_ip",
        "attachment_mode",
        "data_attachment_id",
        "attached_ranges",
        "provider_metadata",
    }
)


@dataclass(frozen=True)
class StepSpec:
    """Declared properties of one step within one ``(resource, operation)``.

    ``status`` carries two meanings depending on the shape. For the families
    whose payload reports a ``ResourceStatus`` directly it *pins* that reported
    value. For the RAES shapes -- whose payload reports a coarse RAES operation
    state instead -- it is the range status the step projects, or ``None`` when
    the step is evidence only and must not move lifecycle state. ``raes_state``
    is what pins the RAES payload.
    """

    rank: int
    result_kind: str
    shape: Shape
    status: ResourceStatus | None
    terminal: bool = False
    raes_state: str | None = None


def progress(rank: int, shape: Shape, status: ResourceStatus) -> StepSpec:
    """Declare a non-terminal progress step."""
    return StepSpec(rank=rank, result_kind=_RESOURCE_STATE, shape=shape, status=status)


def success(rank: int, shape: Shape, status: ResourceStatus) -> StepSpec:
    """Declare a terminal-success step."""
    return StepSpec(rank=rank, result_kind=_TERMINAL_SUCCESS, shape=shape, status=status, terminal=True)


def failure(rank: int) -> StepSpec:
    """Declare a terminal-failure step."""
    return StepSpec(rank=rank, result_kind=_TERMINAL_FAILURE, shape=Shape.FAILURE, status=None, terminal=True)


def raes_progress(rank: int, raes_state: str, status: ResourceStatus | None) -> StepSpec:
    """Declare a non-terminal RAES observation, optionally projecting a range status."""
    return StepSpec(
        rank=rank, result_kind=_RESOURCE_STATE, shape=Shape.RAES_OPERATION, status=status, raes_state=raes_state
    )


def raes_success(rank: int, status: ResourceStatus) -> StepSpec:
    """Declare an RAES terminal-success observation."""
    return StepSpec(
        rank=rank,
        result_kind=_TERMINAL_SUCCESS,
        shape=Shape.RAES_OPERATION,
        status=status,
        terminal=True,
        raes_state=RAES_STATE_SUCCEEDED,
    )


def raes_ready(rank: int, status: ResourceStatus) -> StepSpec:
    """Declare the RAES terminal-success step that carries realized access.

    The realized member/access projection travels *in* this generation's
    terminal result rather than a separate pre-terminal one (ADR-032-R10), so
    the applier validates it, persists it, audits, and transitions READY in a
    single transaction. Splitting them would drop the generation association at
    persistence, letting stale state satisfy the gate.
    """
    return StepSpec(
        rank=rank,
        result_kind=_TERMINAL_SUCCESS,
        shape=Shape.RAES_READY,
        status=status,
        terminal=True,
        raes_state=RAES_STATE_SUCCEEDED,
    )


def raes_snapshot(rank: int) -> StepSpec:
    """Declare the bounded runtime-snapshot evidence step.

    Evidence only: ``status=None`` keeps it out of the lifecycle write path, so
    a snapshot can never produce an audit row or a range event.
    """
    return StepSpec(rank=rank, result_kind=_RESOURCE_STATE, shape=Shape.RAES_SNAPSHOT, status=None)


def _pinned_status(value: str, info: ValidationInfo) -> str:
    """Return a known status, pinned to the one the step reports when it declares one."""
    try:
        status = ResourceStatus(value)
    except ValueError:
        raise ValueError("is not a known resource status") from None
    expected = (info.context or {}).get("spec", _UNPINNED).status
    if expected is not None and status != expected:
        raise ValueError(f"must be '{expected.value}' for this step, got '{status.value}'")
    return status.value


def _pinned_raes_state(value: str, info: ValidationInfo) -> str:
    """Return an RAES state, pinned to the step's declared state when it declares one."""
    expected = (info.context or {}).get("spec", _UNPINNED).raes_state
    if expected is not None and value != expected:
        raise ValueError(f"must be '{expected}' for this step")
    return value


_UNPINNED = StepSpec(rank=0, result_kind=_RESOURCE_STATE, shape=Shape.FAILURE, status=None)
_Status = Annotated[str, AfterValidator(_pinned_status)]
_Text = Annotated[str, Field(min_length=1)]
_Bounded = Annotated[str, Field(max_length=MAX_DIAGNOSTIC_CHARS)]


class _InstanceOutcome(BaseModel):
    """The outcome of one instance in an instance-batch result."""

    model_config = CLOSED_STRICT

    instance_uuid: UuidText
    status: _Status


class _Instances(BaseModel):
    """A bounded list of instance outcomes."""

    model_config = CLOSED_STRICT

    instances: Annotated[list[_InstanceOutcome], Field(max_length=MAX_INSTANCE_OUTCOMES)]


class _Ngfw(BaseModel):
    """An NGFW step result: the instance and its optional state."""

    model_config = CLOSED_STRICT

    ngfw_instance_uuid: UuidText
    status: _Status
    ngfw_state: Annotated[dict[str, Any] | None, NotNull] = None

    @field_validator("ngfw_state")
    @classmethod
    def _normalized_state(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        """Admit only the provider-neutral fields; raw Terraform output never crosses."""
        unexpected = sorted(frozenset(value or {}) - NGFW_STATE_KEYS)
        if unexpected:
            raise ValueError(f"has unexpected field(s): {', '.join(unexpected)}")
        return value


class _RangeTerminal(BaseModel):
    """A range result that carries only its terminal status."""

    model_config = CLOSED_STRICT

    status: _Status


class _Failure(BaseModel):
    """A failed step result with a closed reason code."""

    model_config = CLOSED_STRICT

    reason_code: Annotated[str, one_of(REASON_CODES)]
    diagnostic: _Bounded


class _ResidualCategory(BaseModel):
    """The closed key set of one residual category; this contract does not check the values."""

    model_config = CLOSED_STRICT

    category: object
    count: object


_CLEANUP_OUTCOMES = frozenset({"VERIFIED_ABSENT", "RESIDUALS_FOUND", "INCOMPLETE"})
_CLEANUP_MAX_RESIDUAL_CATEGORIES = 32


class _CleanupInventory(BaseModel):
    """The bounded provider inventory/readback evidence (#2086, ADR-063-R4)."""

    model_config = CLOSED_STRICT

    outcome: Annotated[str, one_of(_CLEANUP_OUTCOMES)]
    residual_categories: Annotated[list[_ResidualCategory], Field(max_length=_CLEANUP_MAX_RESIDUAL_CATEGORIES)]
    scope: dict[str, Any]


class _RaesOperation(BaseModel):
    """An RAES operation observation, with an optional bounded reason and cleanup evidence.

    ``raes_status`` is pinned to the step's declared state: the RAES vocabulary
    is coarse and direction-free, so an unpinned body would let a late
    ``running`` result be recorded under a terminal step (or the reverse).
    """

    model_config = CLOSED_STRICT

    raes_status: Annotated[str, one_of(RAES_OPERATION_STATES), AfterValidator(_pinned_raes_state)]
    status_reason: Annotated[_Bounded | None, NotNull] = None
    cleanup_inventory: Annotated[_CleanupInventory | None, NotNull] = None


class _RaesReady(BaseModel):
    """The closed key set of an RAES terminal-ready result; owning parsers check each value."""

    model_config = CLOSED_STRICT

    raes_status: object
    members: object
    status_reason: object = None
    completion: object = None
    vpn_access: object = None
    management_access: object = None
    worker_observations: object = None


class _SnapshotResource(BaseModel):
    """One resource in an RAES runtime snapshot result."""

    model_config = CLOSED_STRICT

    address: _Text
    resource_type: _Text
    status: _Text


class _RaesSnapshot(BaseModel):
    """A bounded RAES runtime snapshot result."""

    model_config = CLOSED_STRICT

    resources: Annotated[list[_SnapshotResource], Field(max_length=MAX_SNAPSHOT_RESOURCES)]


def _validated[ModelT: BaseModel](model: type[ModelT], payload: dict[str, Any], spec: StepSpec) -> ModelT:
    """Validate one result payload against its closed shape for this step."""
    return validate_contract(model, payload, error=OperationResultError, label=_PAYLOAD_FIELD, context={"spec": spec})


def _parse_instances(payload: dict[str, Any], spec: StepSpec) -> dict[str, Any]:
    """Parse a bounded set of per-instance outcomes."""
    return _validated(_Instances, payload, spec).model_dump()


def _parse_ngfw(payload: dict[str, Any], spec: StepSpec) -> dict[str, Any]:
    """Parse an NGFW transition result, with optional normalized state."""
    return _validated(_Ngfw, payload, spec).model_dump(exclude_unset=True)


def _parse_range_terminal(payload: dict[str, Any], spec: StepSpec) -> dict[str, Any]:
    """Parse a range operation's terminal status result."""
    return _validated(_RangeTerminal, payload, spec).model_dump()


def _parse_failure(payload: dict[str, Any], spec: StepSpec) -> dict[str, Any]:
    """Parse a terminal failure: authored reason code plus bounded diagnostic."""
    return _validated(_Failure, payload, spec).model_dump()


def _parse_raes_operation(payload: dict[str, Any], spec: StepSpec) -> dict[str, Any]:
    """Parse an RAES operation observation; absent optional fields stay absent."""
    return _validated(_RaesOperation, payload, spec).model_dump(exclude_unset=True)


def _parse_raes_snapshot(payload: dict[str, Any], spec: StepSpec) -> dict[str, Any]:
    """Parse the bounded RAES runtime-snapshot evidence."""
    return _validated(_RaesSnapshot, payload, spec).model_dump()


def _parse_raes_ready(payload: dict[str, Any], spec: StepSpec) -> dict[str, Any]:
    """Parse an RAES terminal-ready result plus its realized access projection."""
    _validated(_RaesReady, payload, spec)
    operation = _parse_raes_operation(
        {
            key: payload[key]
            for key in payload
            if key not in {"members", "completion", "vpn_access", "management_access", "worker_observations"}
        },
        spec,
    )
    members = _parse_raes_members(payload["members"], limit=MAX_RAES_MEMBERS, field=_PAYLOAD_FIELD)
    result = {**operation, "members": members, **_parse_private_host_results(payload)}
    if "completion" in payload:
        from shared.contracts.raes.completion_evidence import validate_completion_evidence

        try:
            result["completion"] = validate_completion_evidence(payload["completion"])
        except ValueError:
            raise OperationResultError("invalid RAES completion evidence") from None
    if "vpn_access" in payload:
        # The owner-free OpenVPN access realization (#2030, #2480); the Engine binds
        # the owner from its locked range row before persisting it.
        from shared.contracts.remote_access import OpenVpnBindingError, parse_openvpn_realization

        try:
            result["vpn_access"] = parse_openvpn_realization(payload["vpn_access"])
        except OpenVpnBindingError:
            raise OperationResultError(f"{_PAYLOAD_FIELD} vpn_access is invalid") from None
    return result


def _parse_vpn_pki(payload: dict[str, Any], spec: StepSpec) -> dict[str, Any]:
    """Validate the closed public PKI receipt for this operation result."""
    from shared.contracts.vpn_pki import parse_vpn_pki_receipt

    try:
        return parse_vpn_pki_receipt(payload)
    except ValueError:
        raise OperationResultError("VPN PKI receipt unavailable") from None


def _parse_gcp_project(payload: dict[str, Any], _spec: StepSpec) -> dict[str, Any]:
    """Validate a reference-only project capture without leaking provider metadata."""
    from shared.contracts.gcp_project_registration import GcpProjectRegistrationReceipt

    try:
        return GcpProjectRegistrationReceipt.model_validate(payload).model_dump(mode="json")
    except ValueError:
        raise OperationResultError("Registered project receipt unavailable") from None


PARSERS = {
    Shape.GCP_PROJECT: _parse_gcp_project,
    Shape.VPN_PKI: _parse_vpn_pki,
    Shape.WORKER_TRIAL: parse_worker_trial_result,
    Shape.RANGE_CREDENTIALS: parse_rotation_result,
    Shape.INSTANCES: _parse_instances,
    Shape.NGFW: _parse_ngfw,
    Shape.RANGE_TERMINAL: _parse_range_terminal,
    Shape.FAILURE: _parse_failure,
    Shape.RAES_OPERATION: _parse_raes_operation,
    Shape.RAES_SNAPSHOT: _parse_raes_snapshot,
    Shape.RAES_READY: _parse_raes_ready,
}
