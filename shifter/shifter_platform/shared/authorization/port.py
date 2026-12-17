"""Provider port for the application authorization evaluator."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol

from .contracts import AuthorizationDecision, AuthorizationRequest, PermittedObjects, PermittedObjectsRequest
from .relationships import (
    AuthorizationRelationshipChange,
    RangeParentMove,
    RelationshipChangePage,
    RelationshipObjectType,
    RelationshipState,
    VersionedRelationshipChange,
)


class AuthorizationProvider(Protocol):
    """The only evaluator surface owning services may consume."""

    @property
    def store_id(self) -> str: ...

    @property
    def model_id(self) -> str: ...

    def check(self, request: AuthorizationRequest) -> AuthorizationDecision: ...

    def batch_check(self, requests: Sequence[AuthorizationRequest]) -> tuple[AuthorizationDecision, ...]: ...

    def list_permitted_objects(self, request: PermittedObjectsRequest) -> PermittedObjects:
        """List the objects whose decision relation holds for the principal.

        Return ``complete=False`` unless the list is provably complete. Callers use
        the list only to scope a query; every returned object still needs ``check``.
        """
        ...

    def write_relationships(self, change: AuthorizationRelationshipChange | VersionedRelationshipChange) -> None: ...

    def write_range_parent_move(self, move: RangeParentMove) -> None:
        """Replace one range parent using the durable move identity."""
        ...

    def range_parent_move_confirmed(self, move: RangeParentMove) -> bool:
        """Read back the exact result of a parent replacement."""
        ...

    def read_relationships(
        self,
        change: AuthorizationRelationshipChange | VersionedRelationshipChange,
    ) -> RelationshipState: ...

    def read_changes(
        self,
        object_type: RelationshipObjectType,
        *,
        continuation_token: str = "",
        page_size: int = 100,
    ) -> RelationshipChangePage: ...

    def read_relationship_subjects(self, relation: str, object_value: str, *, limit: int = 2) -> tuple[str, ...]:
        """Read a bounded set of subjects for the exact provider relation and object."""
        ...


class AuthorizationProviderBindingError(RuntimeError):
    """No unique runtime authorization provider factory is available."""


class AuthorizationUnavailable(PermissionError):
    """The authorization evaluator could not decide, so access stays denied.

    Owning services raise this bounded denial only for an evaluator outage. A
    caller that renews an active grant can then retry later instead of revoking
    it. Every other caller handles it as the ``PermissionError`` that it is.
    """


AuthorizationProviderFactory = Callable[[], AuthorizationProvider]
_provider_factory: AuthorizationProviderFactory | None = None


def bind_authorization_provider_factory(factory: AuthorizationProviderFactory) -> None:
    """Bind the config-owned SDK factory once at composition startup."""
    global _provider_factory
    if _provider_factory is not None and _provider_factory is not factory:
        raise AuthorizationProviderBindingError("A different authorization provider factory is already bound")
    _provider_factory = factory


def configured_authorization_provider() -> AuthorizationProvider:
    """Build the configured provider or fail closed when composition is absent."""
    if _provider_factory is None:
        raise AuthorizationProviderBindingError("No authorization provider factory is bound")
    try:
        return _provider_factory()
    except Exception as exc:
        raise AuthorizationProviderBindingError("Authorization provider is unavailable") from exc
