"""Native range scope moves independently authorize both current parent bindings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q, QuerySet

from shared.authorization import AuthorizationProvider, AuthorizationRequest
from shared.authorization.policy import require_authorization, scope_parent
from shared.credentials import CredentialContext, resolve_current_credential, resolve_local_credential
from shared.identity_scope import ResourceScope
from shared.principal_port import resolve_principal_uuid

from .._range.authority import RANGE_SCOPE_FIELDS, RangeAuthorityProjection, project_range_authority, range_scope_ids
from .range_owner import MOVE_SUPPORTED_STATUSES, _assert_move_supported

if TYPE_CHECKING:
    from engine.models import Range, Request


@dataclass(frozen=True, slots=True)
class PreparedRangeScopeMove:
    """Frozen source runtime custody and admitted destination customer scope."""

    source: RangeAuthorityProjection
    target: ResourceScope
    status: str
    credential: CredentialContext


def _range_scope_move_candidates(request_ids: list[UUID]) -> QuerySet[Range]:
    """Resolve unique projections without active cloud project custody."""
    from engine.models import GcpRangeProjectUse, Range

    duplicates = Range.objects.filter(request_id=OuterRef("request_id")).exclude(pk=OuterRef("pk"))
    active_project = GcpRangeProjectUse.objects.filter(range_id=OuterRef("pk"), released_at__isnull=True)
    return Range.objects.filter(~Exists(duplicates), ~Exists(active_project), request__request_id__in=request_ids)


def legacy_range_scope_move_candidates(
    request_ids: list[UUID],
) -> set[tuple[UUID, str, int | None, int | None, int | None]]:
    """Return the exact persisted ancestry of eligible legacy projections."""
    candidates = _range_scope_move_candidates(request_ids).filter(
        owner_principal_uuid__isnull=True,
        scope_kind="account",
        account_id__isnull=False,
        organization_id__isnull=False,
        workspace_id__isnull=False,
    )
    return set(
        candidates.values_list("request__request_id", "scope_kind", "account_id", "organization_id", "workspace_id")
    )


def principal_range_scope_move_candidates(request_ids: list[UUID]) -> set[UUID]:
    """Return the page's native ranges with no known runtime or custody blocker."""
    from engine.models import RangeParentPublication, VpnAccessProfile

    active_vpn = VpnAccessProfile.objects.filter(range_id=OuterRef("pk"), secret_removed_at__isnull=True)
    pending = RangeParentPublication.objects.filter(receipt__range_id=OuterRef("pk"), confirmed_at__isnull=True)
    matching_scope = Q()
    for field in RANGE_SCOPE_FIELDS:
        matching_scope &= Q(**{f"request__{field}": F(field)}) | Q(
            **{f"request__{field}__isnull": True, f"{field}__isnull": True}
        )
    unbound_request = Q(
        request__scope_kind="",
        request__account_id__isnull=True,
        request__organization_id__isnull=True,
        request__workspace_id__isnull=True,
    )
    candidates = _range_scope_move_candidates(request_ids).filter(
        matching_scope | unbound_request,
        ~Exists(active_vpn),
        ~Exists(pending),
        owner_principal_uuid__isnull=False,
        resource_generation__isnull=False,
        cms_range_uuid__isnull=False,
        event_uuid__isnull=True,
        vpn_access_binding__isnull=True,
        disposable_worker__isnull=True,
        status__in=MOVE_SUPPORTED_STATUSES,
    )
    return set(candidates.values_list("request__request_id", flat=True))


def prepare_range_scope_move(
    credential: CredentialContext,
    request_id: UUID,
    target: ResourceScope,
    *,
    provider: AuthorizationProvider | None = None,
) -> PreparedRangeScopeMove:
    """Admit both parents and destination ownership before moving runtime custody.

    The source may be an archived workspace so that ranges can leave it. The
    destination must be live.
    """
    from engine.models import Range
    from workspaces.services import resolve_range_scope_binding

    source = project_range_authority(request_id, allow_archived=True)
    current = resolve_current_credential(credential)
    for scope, allow_archived in ((source.scope, True), (target, False)):
        resolve_range_scope_binding(scope, allow_archived=allow_archived)
        parent = scope_parent(scope)
        require_authorization(
            AuthorizationRequest(
                current.principal, f"{parent.type}.manage_range_scope", parent, scope, current.ceiling
            ),
            provider=provider,
        )
    if (
        resolve_current_credential(current) != current
        or project_range_authority(request_id, allow_archived=True) != source
    ):
        raise ValueError("Range scope changed")
    row = Range.objects.get(pk=source.native_id)
    _assert_move_supported(row)
    if source.scope != target:
        resolve_range_scope_binding(target, member=resolve_principal_uuid(source.owner_principal_uuid))
    return PreparedRangeScopeMove(source, target, row.status, current)


def _lock_range_projection(source: RangeAuthorityProjection) -> tuple[Range, Request]:
    """Lock both Engine projections and verify their original identity and ancestry."""
    from engine.models import Range, Request

    rows = list(
        Range.objects.select_for_update(of=("self",))
        .select_related("request")
        .filter(request__request_id=source.request_uuid)
    )
    if len(rows) != 1 or rows[0].pk != source.native_id:
        raise ValueError("Range scope projections disagree")
    row = rows[0]
    if row.request_id is None:
        raise ValueError("Range request unavailable")
    request = Request.objects.select_for_update().get(pk=row.request_id)
    if range_scope_ids(request) not in {range_scope_ids(row), ("", None, None, None)}:
        raise ValueError("Range scope projections disagree")
    return row, request


def commit_range_scope_move(prepared: PreparedRangeScopeMove) -> bool:
    """Fence original custody and commit the independently admitted scope move."""
    from workspaces.services import resolve_range_scope_binding

    from .._launch.authority import range_runtime_binding_digest
    from .._range.authority_history import record_range_authority_change
    from .._range.relationships import assert_no_pending_range_parent

    if not isinstance(prepared, PreparedRangeScopeMove):
        raise ValueError("Range scope unavailable")
    with transaction.atomic():
        scopes = sorted(
            {prepared.source.scope, prepared.target},
            key=lambda scope: tuple(
                str(value or "")
                for value in (scope.kind, scope.account_uuid, scope.organization_uuid, scope.workspace_uuid)
            ),
        )
        # Only the source may be archived; the destination always resolves live.
        locked = {
            scope: resolve_range_scope_binding(scope, for_update=True, allow_archived=scope != prepared.target)
            for scope in scopes
        }
        if prepared.source.scope != prepared.target:
            resolve_range_scope_binding(
                prepared.target, member=resolve_principal_uuid(prepared.source.owner_principal_uuid), for_update=True
            )
        row, request = _lock_range_projection(prepared.source)
        if resolve_local_credential(prepared.credential) != prepared.credential:
            raise ValueError("Range scope authority changed")
        current = project_range_authority(prepared.source.request_uuid, allow_archived=True)
        if current != prepared.source or row.status != prepared.status:
            raise ValueError("Range scope changed")
        _assert_move_supported(row)
        destination = locked[prepared.target]
        if prepared.target == prepared.source.scope:
            return False
        assert_no_pending_range_parent(row.pk)
        if row.owner_principal_uuid is None:
            raise ValueError("Range owner unavailable")
        resolve_range_scope_binding(
            prepared.target, member=resolve_principal_uuid(row.owner_principal_uuid), for_update=True
        )
        from .._receipt import _revoke_receipt_verifier_for_range

        _revoke_receipt_verifier_for_range(row)
        previous_digest = range_runtime_binding_digest(row)
        scope_ids = (destination.kind, destination.account_id, destination.organization_id, destination.workspace_id)
        row.scope_kind, row.account_id, row.organization_id, row.workspace_id = scope_ids
        request.scope_kind, request.account_id, request.organization_id, request.workspace_id = scope_ids
        row.save(update_fields=[*RANGE_SCOPE_FIELDS, "updated_at"])
        request.save(update_fields=RANGE_SCOPE_FIELDS)
        record_range_authority_change(
            row, prepared.credential, "scope", previous_digest, previous_parent=prepared.source.parent
        )
        from shared.audit import AuditAction, AuditEntityType, AuditEvent, audit_log, principal_actor_fields

        audit_log(
            AuditEvent(
                entity_type=AuditEntityType.RANGE,
                entity_id=row.pk,
                entity_ref=str(row.cms_range_uuid),
                action=AuditAction.UPDATE,
                **principal_actor_fields(prepared.credential.principal),
                request_id=str(prepared.source.request_uuid),
                previous_state={"workspace_uuid": str(prepared.source.scope.workspace_uuid)},
                new_state={"workspace_uuid": str(prepared.target.workspace_uuid)},
                context="range workspace scope reassignment",
            ),
            strict=True,
        )
        return True
