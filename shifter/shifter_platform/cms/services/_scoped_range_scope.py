"""CMS-owned principal scope moves fence source, destination and all projections."""

from __future__ import annotations

from functools import partial
from uuid import UUID

from django.db import transaction

from cms.content_authority import ContentAuthorityError, require_content_scope
from cms.exceptions import RangeScopeAdminError
from cms.models import RangeInstance, Request
from engine.services import (
    commit_range_scope_move,
    has_range_parent_publication,
    prepare_range_scope_move,
    publish_range_relationships,
)
from shared.audit import AuditAction, AuditEntityType, AuditEvent, RequestAudit, audit_log, principal_actor_fields
from shared.authorization import AuthorizationProvider
from shared.credentials import CredentialContext
from shared.identity_scope import PrincipalRef, ResourceScope
from shared.principal_port import resolve_principal_uuid
from shared.range_workspace_aggregate import range_in_domain_aggregate
from workspaces.services import (
    WorkspaceQuotaAuditContext,
    WorkspaceQuotaRejected,
    assert_scope_principal_member,
    hierarchy_target_scope,
    lock_resource_scope_bindings,
    move_workspace_range_reservation,
    record_workspace_quota_rejection,
    resolve_resource_scope,
    scope_has_principal_member,
)

from ._range_scope_records import RangeRebindResult
from ._unified_authorization import range_authorization_binding


def _resolve_range_owner(instance: RangeInstance) -> PrincipalRef:
    """Resolve the persisted principal owner or reject an unowned range."""
    if instance.owner_principal_uuid is None:
        raise ValueError("Range owner unavailable")
    return resolve_principal_uuid(instance.owner_principal_uuid)


def _assert_locked_destination_membership(target: ResourceScope, owner: PrincipalRef) -> None:
    """Lock the account before checking the owner's exact workspace membership."""
    assert_scope_principal_member(target, owner, for_update=True)
    if not scope_has_principal_member(target, owner, lock=True):
        raise ValueError("Range owner is not a destination workspace member")


def _admit_source_range(
    credential: CredentialContext, provider: AuthorizationProvider, request_id: UUID
) -> tuple[RangeInstance, ResourceScope]:
    """Resolve and authorize a source before exposing move eligibility."""
    try:
        instance = RangeInstance.objects.select_related("request").get(request__request_id=request_id)
        _, scope = range_authorization_binding(instance.uuid, allow_archived=True)
        require_content_scope(credential, scope, "manage_range_scope", allow_archived=True, provider=provider)
    except (RangeInstance.DoesNotExist, RangeInstance.MultipleObjectsReturned, ContentAuthorityError, ValueError):
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.NOT_FOUND, "Range scope unavailable") from None
    return instance, scope


def _publish_committed_scope(request_id: UUID, provider: AuthorizationProvider) -> None:
    """Confirm the committed move or return a bounded, retryable outcome."""
    try:
        publish_range_relationships(request_id, provider=provider, moves_only=True)
    except ValueError:
        raise RangeScopeAdminError(
            RangeScopeAdminError.Kind.PUBLICATION_PENDING, "Range authorization update pending"
        ) from None


def _is_scope_retry(request_id: UUID, target: UUID | str, source: ResourceScope) -> bool:
    """Recognize a recorded move whose destination matches the current scope."""
    return str(source.workspace_uuid) == str(target) and has_range_parent_publication(request_id)


def _lock_current_source(
    instance: RangeInstance, request_id: UUID, source: ResourceScope
) -> tuple[RangeInstance, Request]:
    """Lock the CMS projections and reject a stale or aggregate-owned source."""
    row = RangeInstance.objects.select_for_update().get(pk=instance.pk)
    request = Request.objects.select_for_update().get(pk=instance.request_id)
    if row.status != instance.status or range_authorization_binding(row.uuid, allow_archived=True)[1] != source:
        raise ValueError("Range scope changed")
    if range_in_domain_aggregate(request_id, row.pk):
        raise ValueError("Range aggregate changed")
    return row, request


def _move_scope_reservation(
    row: RangeInstance, request_id: UUID, workspace_id: int | None, quota_audit: WorkspaceQuotaAuditContext
) -> None:
    """Move the existing reservation for a range that can still consume quota."""
    if row.status != "failed":
        move_workspace_range_reservation(row.workspace_id, workspace_id, request_id, quota_audit)


def rebind_scoped_range_workspace(
    credential: CredentialContext,
    provider: AuthorizationProvider,
    *,
    request_id: UUID,
    target_workspace_uuid: UUID | str,
    audit: RequestAudit,
) -> RangeRebindResult:
    """Authorize both parents before atomically moving runtime and quota custody.

    This is the move for a range that a principal owns.
    """
    instance, source = _admit_source_range(credential, provider, request_id)
    if _is_scope_retry(request_id, target_workspace_uuid, source):
        transaction.on_commit(partial(_publish_committed_scope, request_id, provider))
        return RangeRebindResult(False)
    try:
        if range_in_domain_aggregate(request_id, instance.pk):
            raise ValueError("Range belongs to an immutable aggregate")
        target = hierarchy_target_scope("workspace", UUID(str(target_workspace_uuid)))
        current = require_content_scope(credential, target, "manage_range_scope", provider=provider)
        quota_audit = WorkspaceQuotaAuditContext(
            **principal_actor_fields(current.principal),
            request_id=audit.request_id,
            source_ip=audit.source_ip,
            user_agent=audit.user_agent,
        )
        owner = _resolve_range_owner(instance)
        if source != target:
            assert_scope_principal_member(target, owner)
        prepared = prepare_range_scope_move(current, request_id, target, provider=provider)
        with transaction.atomic():
            lock_resource_scope_bindings(
                (source, prepared.source.scope, target),
                archived_sources={source, prepared.source.scope} - {target},
            )
            row, request = _lock_current_source(instance, request_id, source)
            destination = resolve_resource_scope(target)
            if source != target:
                _assert_locked_destination_membership(target, _resolve_range_owner(row))
                _move_scope_reservation(row, request_id, destination.workspace_id, quota_audit)
            changed = commit_range_scope_move(prepared)
            transaction.on_commit(partial(_publish_committed_scope, request_id, provider))
            if not changed:
                return RangeRebindResult(False)
            for projection in (row, request):
                projection.scope_kind = destination.kind
                projection.account_id = destination.account_id
                projection.organization_id = destination.organization_id
                projection.workspace_id = destination.workspace_id
                projection.save(update_fields=["scope_kind", "account_id", "organization_id", "workspace_id"])
            audit_log(
                AuditEvent(
                    entity_type=AuditEntityType.RANGE,
                    entity_id=row.pk,
                    entity_ref=str(row.uuid),
                    action=AuditAction.UPDATE,
                    **principal_actor_fields(current.principal),
                    previous_state={"workspace_uuid": str(source.workspace_uuid)},
                    new_state={"workspace_uuid": str(target.workspace_uuid)},
                    request_id=audit.request_id,
                    source_ip=audit.source_ip,
                    user_agent=audit.user_agent,
                    context="range workspace scope reassignment",
                ),
                strict=True,
            )
            return RangeRebindResult(True)
    except RangeScopeAdminError:
        raise
    except WorkspaceQuotaRejected as rejected:
        record_workspace_quota_rejection(
            rejected.workspace_id, rejected.verdict, quota_audit, correlation_key=str(request_id)
        )
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.TARGET_DENIED, "Range scope move unavailable") from None
    except Exception:  # noqa: BLE001  # fail-closed authority boundary; the cause stays out of the chain
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.CONFLICT, "Range scope move unavailable") from None
