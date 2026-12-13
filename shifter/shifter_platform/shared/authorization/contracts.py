"""Dependency-neutral authorization request and decision contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from shared.identity_scope import PrincipalRef, ResourceScope

from .catalog import AuthorizationContractError, TargetType, action_definition


def _valid_uuid(value: object) -> bool:
    """Accept only nonzero UUID instances as public object identities."""
    return isinstance(value, UUID) and value.int != 0


@dataclass(frozen=True, slots=True)
class TargetRef:
    """Stable public identity of the object an action targets."""

    type: TargetType
    uuid: UUID | None = None

    def __post_init__(self) -> None:
        if self.type == "installation":
            if self.uuid is not None:
                raise AuthorizationContractError("Installation target cannot have an object identity")
            return
        if self.type not in {"account", "organization", "workspace", "event", "range"} or not _valid_uuid(self.uuid):
            raise AuthorizationContractError("Invalid authorization target")


@dataclass(frozen=True, slots=True)
class CredentialCeiling:
    """Server-derived exact action ceiling for the admitted credential."""

    actions: frozenset[str]
    target: TargetRef | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.actions, frozenset):
            raise AuthorizationContractError("Credential ceiling must be immutable")
        if self.target is not None and not isinstance(self.target, TargetRef):
            raise AuthorizationContractError("Credential target must be an exact target reference")
        for action in self.actions:
            action_definition(action)

    def permits(self, action: str, target: TargetRef | None = None) -> bool:
        return action in self.actions and (self.target is None or self.target == target)


def _validate_target_scope(target: TargetRef, scope: ResourceScope) -> None:
    """Reject targets that disagree with the server-resolved ancestry."""
    if target.type == "installation":
        if scope.kind != "installation":
            raise AuthorizationContractError("Installation target requires installation scope")
        return
    if scope.kind != "account":
        raise AuthorizationContractError("Customer target requires account scope")
    expected = {
        "account": scope.account_uuid,
        "organization": scope.organization_uuid,
        "workspace": scope.workspace_uuid,
    }.get(target.type)
    if target.type in {"account", "organization", "workspace"} and target.uuid != expected:
        raise AuthorizationContractError("Authorization target does not match resolved scope")


@dataclass(frozen=True, slots=True)
class AuthorizationRequest:
    """One validated application authorization check."""

    principal: PrincipalRef
    action: str
    target: TargetRef
    scope: ResourceScope
    credential: CredentialCeiling
    parent: TargetRef | None = None
    temporary_participation: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.principal, PrincipalRef) or not isinstance(self.scope, ResourceScope):
            raise AuthorizationContractError("Invalid principal or scope")
        definition = action_definition(self.action)
        if definition.target_type != self.target.type:
            raise AuthorizationContractError("Action target type does not match target")
        _validate_target_scope(self.target, self.scope)
        if self.parent is not None:
            if self.target.type != "range" or not isinstance(self.parent, TargetRef):
                raise AuthorizationContractError("Only a range has an explicit resource parent")
            if self.parent.type not in {"account", "organization", "workspace", "event"}:
                raise AuthorizationContractError("Invalid range parent")
            _validate_target_scope(self.parent, self.scope)
        if not self.credential.permits(self.action, self.target):
            raise AuthorizationContractError("Action exceeds credential ceiling")
        _validate_temporary_participation(self)


def _validate_temporary_participation(request: AuthorizationRequest) -> None:
    """Confine the owning service's verified participation fact to one event."""
    if not isinstance(request.temporary_participation, bool):
        raise AuthorizationContractError("Invalid temporary participation")
    if request.temporary_participation and (
        request.principal.kind != "human"
        or request.action != "event.participate"
        or request.credential.target != request.target
        or not request.credential.actions <= {"event.read", "event.participate"}
    ):
        raise AuthorizationContractError("Temporary participation must remain event scoped")


class DecisionKind(StrEnum):
    """Closed authorization outcomes, including fail-closed evaluator failures."""

    ALLOWED = "allowed"
    DENIED = "denied"
    EVALUATOR_ERROR = "evaluator_error"


_REASONS = frozenset(
    {
        "policy_allowed",
        "policy_denied",
        "credential_denied",
        "invalid_request",
        "evaluator_unavailable",
        "incomplete_batch",
    }
)


@dataclass(frozen=True, slots=True)
class AuthorizationDecision:
    """Bounded result that never carries provider data or exception text."""

    kind: DecisionKind
    reason: str

    def __post_init__(self) -> None:
        if self.reason not in _REASONS:
            raise AuthorizationContractError("Unknown authorization decision reason")

    @property
    def allowed(self) -> bool:
        return self.kind == DecisionKind.ALLOWED


@dataclass(frozen=True, slots=True)
class PermittedObjectsRequest:
    """Ask for every object of the action's target type that a principal may act on."""

    principal: PrincipalRef
    action: str
    limit: int

    def __post_init__(self) -> None:
        definition = action_definition(self.action)
        if definition.target_type == "installation":
            raise AuthorizationContractError("Installation actions have no object list")
        if not isinstance(self.limit, int) or isinstance(self.limit, bool) or not 1 <= self.limit <= 10_000:
            raise AuthorizationContractError("Object list limit must be between 1 and 10000")

    @property
    def target_type(self) -> TargetType:
        """Return the object type that the action targets."""
        return action_definition(self.action).target_type


@dataclass(frozen=True, slots=True)
class PermittedObjects:
    """A provably complete object list, or a fail-closed result that lists nothing.

    ``complete`` is false when the evaluator failed, when the list exceeds the
    request limit, or when the provider cannot prove that it did not truncate.
    The list is a shortlist only; each object still needs its live decision.
    """

    complete: bool
    uuids: frozenset[UUID] = frozenset()

    def __post_init__(self) -> None:
        if not self.complete and self.uuids:
            raise AuthorizationContractError("An incomplete object list must be empty")
        if not all(_valid_uuid(value) for value in self.uuids):
            raise AuthorizationContractError("Object lists contain only object identities")
