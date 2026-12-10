"""Policy source/destination scope moves reuse locks, quotas and Engine CAS."""

from dataclasses import dataclass
from uuid import UUID

from django.db import transaction
from django.db.models import QuerySet

from cms.exceptions import RangeScopeAdminError
from cms.models import RangeInstance, Request
from engine.services import (
    RangeProjectionIntegrityError,
    RangeWorkspaceRebindOutcome,
    legacy_range_scope_move_candidates,
    rebind_range_workspace_by_request,
)
from shared.audit import AuditAction, AuditEntityType, AuditEvent, RequestAudit, audit_log
from shared.authorization import AuthorizationProvider
from shared.credentials import CredentialContext
from shared.principal_port import PrincipalResolutionError, principal_identity_for_user
from shared.range_workspace_aggregate import range_in_domain_aggregate
from workspaces.services import (
    PolicyRangeRebindAuthorization,
    RangeRebindSourceUnavailable,
    WorkspaceAuthorizationError,
    WorkspaceQuotaAuditContext,
    WorkspaceQuotaError,
    WorkspaceQuotaRejected,
    authorize_policy_range_rebind,
    authorize_policy_range_scope_listing,
    lock_policy_range_rebind,
    move_workspace_concurrent_range_reservation,
    open_workspace_range_reservations,
    record_workspace_quota_rejection,
    resolve_resource_scope,
)

_SCOPE_UNAVAILABLE = "Range scope unavailable"
_SCOPE_PROJECTIONS_DISAGREE = "Range scope projections disagree"
_RANGE_NOT_FOUND = "Range not found"
_PROJECTION_INCONSISTENT = "Range projection is inconsistent"


@dataclass(frozen=True, slots=True)
class RangeRebindResult:
    """Bounded, secret-free result of a range workspace scope reassignment."""

    changed: bool


def _resolve_locked_range(request_id: UUID) -> tuple[RangeInstance, Request, int]:
    """Lock and uniquely resolve the CMS range projection + request for ``request_id``.

    Returns ``(range_instance, request, source_workspace_id)`` with both rows
    locked ``FOR UPDATE`` and the source scope confirmed consistent between them.
    Missing, duplicate, or disagreeing projections fail closed rather than let the
    move guess which row to touch.
    """
    instances = list(RangeInstance.objects.select_for_update().filter(request__request_id=request_id))
    if not instances:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.NOT_FOUND, _RANGE_NOT_FOUND)
    if len(instances) > 1:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.CONFLICT, _PROJECTION_INCONSISTENT)
    instance = instances[0]

    request = Request.objects.select_for_update().filter(request_id=request_id).first()
    if request is None or instance.request_id != request.id:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.NOT_FOUND, _RANGE_NOT_FOUND)

    source_workspace_id = instance.workspace_id
    if request.workspace_id != source_workspace_id:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.CONFLICT, _SCOPE_PROJECTIONS_DISAGREE)

    return instance, request, source_workspace_id


def policy_list_range_scope_bindings(
    actor: CredentialContext, provider: AuthorizationProvider, *, workspace_uuid: UUID
) -> QuerySet[RangeInstance]:
    """Authorize the owning workspace before returning a countable projection."""
    try:
        workspace_id = authorize_policy_range_scope_listing(actor, provider, workspace_uuid)
    except (ValueError, WorkspaceAuthorizationError) as exc:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.NOT_FOUND, "Workspace unavailable") from exc
    return (
        RangeInstance.objects.filter(workspace_id=workspace_id).select_related("request").order_by("-created_at", "-id")
    )


def legacy_range_scope_move_ids(rows: list[RangeInstance]) -> set[int]:
    """Return list rows whose legacy runtime, source ancestry and quota agree."""
    scoped = [
        (row, intent, workspace_id)
        for row in rows
        if (intent := row.request) is not None
        and (workspace_id := row.workspace_id) is not None
        and row.owner_principal_uuid is None
    ]
    request_ids = [intent.request_id for _, intent, _ in scoped]
    runtimes = legacy_range_scope_move_candidates(request_ids)
    reservations = open_workspace_range_reservations({workspace_id for _, _, workspace_id in scoped}, request_ids)
    eligible = set()
    for row, intent, workspace_id in scoped:
        scope = (row.scope_kind, row.account_id, row.organization_id, workspace_id)
        if (
            scope == (intent.scope_kind, intent.account_id, intent.organization_id, intent.workspace_id)
            and (intent.request_id, *scope) in runtimes
            and (workspace_id, str(intent.request_id)) in reservations
        ):
            eligible.add(row.pk)
    return eligible


def policy_rebind_range_workspace(
    actor: CredentialContext,
    provider: AuthorizationProvider,
    *,
    request_id: UUID,
    target_workspace_uuid: UUID,
    audit: RequestAudit | None = None,
) -> RangeRebindResult:
    """Authorize both scopes, then move every ancestry and reservation atomically.

    A range that a principal owns has no Django owner and may have only account
    ancestry, so it takes the native principal move.
    """
    hint = RangeInstance.objects.select_related("request__user").filter(request__request_id=request_id).first()
    if hint is None or hint.request is None:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.NOT_FOUND, _SCOPE_UNAVAILABLE)
    if hint.owner_principal_uuid is not None:
        from ._scoped_range_scope import rebind_scoped_range_workspace

        return rebind_scoped_range_workspace(
            actor,
            provider,
            request_id=request_id,
            target_workspace_uuid=target_workspace_uuid,
            audit=audit or RequestAudit(),
        )
    if hint.workspace_id is None or hint.request.user_id is None:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.NOT_FOUND, _SCOPE_UNAVAILABLE)
    try:
        proof = authorize_policy_range_rebind(
            actor, provider, hint.workspace_id, target_workspace_uuid, principal_identity_for_user(hint.request.user)
        )
    except (PrincipalResolutionError, RangeRebindSourceUnavailable) as exc:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.NOT_FOUND, _SCOPE_UNAVAILABLE) from exc
    except WorkspaceAuthorizationError as exc:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.TARGET_DENIED, _SCOPE_UNAVAILABLE) from exc
    request = audit or RequestAudit()
    quota_audit = WorkspaceQuotaAuditContext(
        actor_type="principal",
        actor_id=None,
        actor_principal_uuid=actor.principal.uuid,
        source_ip=request.source_ip,
        user_agent=request.user_agent,
        request_id=request.request_id,
    )
    try:
        with transaction.atomic():
            return _rebind_locked(actor, proof, (hint.user_id, hint.request.user_id), request_id, request, quota_audit)
    except WorkspaceQuotaRejected as exc:
        record_workspace_quota_rejection(exc.workspace_id, exc.verdict, quota_audit)
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.TARGET_DENIED, "Destination quota reached") from exc
    except (
        WorkspaceQuotaError,
        WorkspaceAuthorizationError,
        RangeProjectionIntegrityError,
        PermissionError,
        ValueError,
    ) as exc:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.CONFLICT, _SCOPE_UNAVAILABLE) from exc


def _validate_rebind_source(
    proof: PolicyRangeRebindAuthorization,
    instance: RangeInstance,
    intent: Request,
    owner_ids: tuple[int | None, int],
    source_id: int,
    locked_source: int,
    request_id: UUID,
) -> tuple[str, int | None, int | None]:
    """Reject ownership, aggregate and ancestry drift before moving quota or Engine state."""
    if locked_source != source_id or instance.user_id != owner_ids[0] or intent.user_id != owner_ids[1]:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.CONFLICT, "Range scope changed")
    if range_in_domain_aggregate(request_id, instance.pk):
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.NOT_REASSIGNABLE, "Range scope cannot be moved")
    expected = (instance.scope_kind, instance.account_id, instance.organization_id)
    if expected != (intent.scope_kind, intent.account_id, intent.organization_id):
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.CONFLICT, _SCOPE_PROJECTIONS_DISAGREE)
    if (instance.scope_kind, instance.account_id, instance.organization_id, source_id) != (
        "account",
        proof.source_account_id,
        proof.source_organization_id,
        proof.source_workspace_id,
    ):
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.CONFLICT, _SCOPE_PROJECTIONS_DISAGREE)
    return expected


def _rebind_locked(
    actor: CredentialContext,
    proof: PolicyRangeRebindAuthorization,
    owner_ids: tuple[int | None, int],
    request_id: UUID,
    request: RequestAudit,
    quota_audit: WorkspaceQuotaAuditContext,
) -> RangeRebindResult:
    """Apply the admitted scope move under the caller's existing atomic boundary."""
    source_id, destination_id = lock_policy_range_rebind(proof)
    instance, intent, locked_source = _resolve_locked_range(request_id)
    expected = _validate_rebind_source(proof, instance, intent, owner_ids, source_id, locked_source, request_id)
    target = resolve_resource_scope(proof.target_scope)
    ancestry = (target.kind, target.account_id, target.organization_id)
    move_workspace_concurrent_range_reservation(source_id, destination_id, request_id, quota_audit)
    outcome = rebind_range_workspace_by_request(
        request_id,
        expected_workspace_id=source_id,
        new_workspace_id=destination_id,
        expected_ancestry=expected,
        new_ancestry=ancestry,
    )
    if outcome is RangeWorkspaceRebindOutcome.NOT_FOUND or outcome is RangeWorkspaceRebindOutcome.SOURCE_MISMATCH:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.CONFLICT, _SCOPE_PROJECTIONS_DISAGREE)
    if source_id == destination_id:
        return RangeRebindResult(changed=False)
    if outcome is RangeWorkspaceRebindOutcome.UNCHANGED:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.CONFLICT, _SCOPE_PROJECTIONS_DISAGREE)
    for row in (instance, intent):
        row.scope_kind, row.account_id, row.organization_id = ancestry
        row.workspace_id = destination_id
        row.save(update_fields=["scope_kind", "account_id", "organization_id", "workspace_id"])
    audit_log(
        AuditEvent(
            entity_type=AuditEntityType.RANGE,
            entity_id=instance.pk,
            action=AuditAction.UPDATE,
            actor_type="principal",
            actor_principal_uuid=actor.principal.uuid,
            previous_state={"workspace_id": source_id},
            new_state={"workspace_id": destination_id},
            context="range workspace scope reassignment",
            source_ip=request.source_ip,
            user_agent=request.user_agent[:500],
            request_id=request.request_id[:64],
        ),
        strict=True,
    )
    return RangeRebindResult(changed=True)
