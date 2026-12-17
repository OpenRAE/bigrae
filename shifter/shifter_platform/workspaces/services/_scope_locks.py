"""Canonical ancestry lock order for commands spanning one or more resource scopes."""

from collections.abc import Iterable

from django.db import transaction

from shared.identity_scope import ResourceScope

from ._account import AccountScopeError, ResolvedResourceScope, resolve_range_scope_binding


def lock_resource_scope_bindings(
    scopes: Iterable[ResourceScope], *, archived_sources: Iterable[ResourceScope] = ()
) -> dict[ResourceScope, ResolvedResourceScope]:
    """Lock all parents before domain resources, ordered across source/destination accounts.

    Only a scope named in ``archived_sources`` may resolve to an archived workspace.
    """
    archived = frozenset(archived_sources)
    if not transaction.get_connection().in_atomic_block:
        raise AccountScopeError("Scope locks require a transaction")
    ordered = sorted(
        set(scopes),
        key=lambda scope: tuple(
            str(value or "")
            for value in (scope.kind, scope.account_uuid, scope.organization_uuid, scope.workspace_uuid)
        ),
    )
    return {
        scope: resolve_range_scope_binding(scope, for_update=True, allow_archived=scope in archived)
        for scope in ordered
    }
