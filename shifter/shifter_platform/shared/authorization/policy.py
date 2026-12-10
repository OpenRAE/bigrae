"""Fail-closed checks shared by owning domain services, never HTTP permissions."""

from typing import cast

from shared.identity_scope import ResourceScope

from .catalog import TargetType
from .contracts import AuthorizationRequest, DecisionKind, TargetRef
from .port import AuthorizationProviderBindingError, configured_authorization_provider

_APPLICATION_AUTHORITY_UNAVAILABLE = "Application authority unavailable"


def scope_parent(scope: ResourceScope) -> TargetRef:
    """Select the deepest already-resolved parent; missing scope is never root."""
    if scope.kind == "installation":
        return TargetRef("installation")
    for kind, identity in (("workspace", scope.workspace_uuid), ("organization", scope.organization_uuid)):
        if identity is not None:
            return TargetRef(cast(TargetType, kind), identity)
    return TargetRef("account", scope.account_uuid)


def require_authorization(request: AuthorizationRequest) -> None:
    """Require the sole provider decision while keeping outages fail-closed."""
    try:
        decision = configured_authorization_provider().check(request)
    except Exception:  # noqa: BLE001  # fail-closed authority boundary; the cause stays out of the chain
        raise AuthorizationProviderBindingError(_APPLICATION_AUTHORITY_UNAVAILABLE) from None
    if decision.kind == DecisionKind.EVALUATOR_ERROR:
        raise AuthorizationProviderBindingError(_APPLICATION_AUTHORITY_UNAVAILABLE)
    if not decision.allowed:
        raise PermissionError("Application authority denied")
