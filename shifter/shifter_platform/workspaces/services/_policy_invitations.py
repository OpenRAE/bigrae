"""Principal-policy invitations using the shared signing and delivery contract."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import TYPE_CHECKING

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from shared.audit import AuditAction, RequestAudit, accepted_request_id
from shared.auth import is_temporary_ctf_account
from shared.authorization import (
    AuthorizationProvider,
    AuthorizationRequest,
    AuthorizationUnavailable,
    CredentialCeiling,
    DecisionKind,
    TargetRef,
)
from shared.credentials import CredentialContext
from shared.identity_platform_email import is_allowed_identity_email
from shared.identity_scope import PrincipalRef, ResourceScope
from shared.principal_port import (
    PrincipalResolutionError,
    principal_for_user,
    resolve_principal_uuid,
    resolve_verified_principal,
)
from shared.verified_identity import VerifiedIdentity
from shared.workspace_invitation_handoff import WorkspaceInvitationClaim
from workspaces.models import Workspace, WorkspaceInvitation, WorkspaceInvitationRemovalFence, WorkspaceMembership

from ._account import AccountScopeError, hierarchy_target_scope
from ._account_policy_admin import _fence_actor, _require_action, _valid_account_page
from ._invitation_delivery import reset_delivery
from ._invitations import (
    WORKSPACE_INVITATION_TOKEN_MAX_AGE_SECONDS,
    WorkspaceInvitationError,
    WorkspaceInvitationProjection,
    _audit_state,
    _cancel_locked_invitation,
    _committed_projection,
    _consume_delivery_budget,
    _email_query,
    _normalized_email,
    _pending_policy_invitation,
    _projection,
    _require_workspace_eligible,
    _schedule_delivery,
    _write_audit,
)
from ._memberships import MembershipAuditContext, raise_member_seats_exhausted
from ._policy_memberships import _add_scope_member_locked, _locked_scope
from ._quota import WorkspaceQuotaRejected

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from django.db.models import QuerySet

_ACTION = "workspace.manage_invitations"
logger = logging.getLogger(__name__)


def _unavailable() -> WorkspaceInvitationError:
    """Do not disclose the state or ancestry of an inaccessible invitation."""
    return WorkspaceInvitationError("invitation_invalid", "Invitation is invalid")


def _authorize(
    actor: CredentialContext, provider: AuthorizationProvider, workspace_uuid: uuid.UUID
) -> tuple[ResourceScope, CredentialContext]:
    """Check exact SQL ancestry and live policy before opening the write transaction."""
    try:
        scope = hierarchy_target_scope("workspace", workspace_uuid)
        actor = _require_action(
            actor, provider, _ACTION, TargetRef("workspace", workspace_uuid), scope, report_evaluator_error=True
        )
        return scope, actor
    except AccountScopeError as exc:
        raise _unavailable() from exc


def _attribution(principal_uuid: uuid.UUID, audit: RequestAudit | None) -> MembershipAuditContext:
    """Bind invitation evidence to the authenticated principal and request."""
    request = audit or RequestAudit()
    return MembershipAuditContext(
        actor_type="principal",
        actor_id=None,
        actor_principal_uuid=principal_uuid,
        source_ip=request.source_ip,
        user_agent=request.user_agent,
        request_id=request.request_id,
    )


def _check_inviter(
    provider: AuthorizationProvider,
    issuer: PrincipalRef,
    scope: ResourceScope,
    workspace_uuid: uuid.UUID,
    audit: RequestAudit | None,
) -> DecisionKind:
    """Check the stored inviter's exact authority and record bounded evaluator failures."""
    target = TargetRef("workspace", workspace_uuid)
    decision = provider.check(
        AuthorizationRequest(issuer, _ACTION, target, scope, CredentialCeiling(frozenset({_ACTION}), target))
    )
    if decision.kind == DecisionKind.EVALUATOR_ERROR:
        request_id = accepted_request_id(audit.request_id) if audit is not None else None
        logger.warning("Workspace invitation evaluator_unavailable request_id=%s", request_id or "")
    return decision.kind


def _require_reissue() -> WorkspaceInvitationError:
    """Explain how an authorized administrator can replace an ineligible invitation."""
    return WorkspaceInvitationError("invitation_requires_reissue", "Revoke this invitation and issue a new one")


def _require_delivery_eligible_email(email: str) -> None:
    """Apply the configured sign-in address policy before invitation delivery."""
    if settings.AUTH_PROVIDER == "identity_platform" and not is_allowed_identity_email(email):
        raise WorkspaceInvitationError("invitation_email_invalid", "The email is not eligible for platform sign-in")


def _resend_issuer(
    invitation: WorkspaceInvitation,
    provider: AuthorizationProvider,
    scope: ResourceScope,
    workspace_uuid: uuid.UUID,
    audit: RequestAudit | None,
) -> PrincipalRef:
    """Require the original inviter to remain active and authorized for resend."""
    issuer_uuid = invitation.created_by_principal_uuid
    if issuer_uuid is None:
        raise _unavailable()
    try:
        issuer = resolve_principal_uuid(issuer_uuid)
    except PrincipalResolutionError as exc:
        raise _require_reissue() from exc
    decision = _check_inviter(provider, issuer, scope, workspace_uuid, audit)
    if decision == DecisionKind.EVALUATOR_ERROR:
        raise AuthorizationUnavailable("Authorization unavailable")
    if decision != DecisionKind.ALLOWED:
        raise _require_reissue()
    return issuer


def admin_list_workspace_invitations(
    actor: CredentialContext,
    provider: AuthorizationProvider,
    workspace_uuid: uuid.UUID,
    *,
    offset: int = 0,
    limit: int = 50,
) -> tuple[int, tuple[WorkspaceInvitationProjection, ...]]:
    """Count/page only invitations of the policy-authorized exact workspace."""
    _valid_account_page(offset, limit)
    _authorize(actor, provider, workspace_uuid)
    rows = (
        WorkspaceInvitation.objects.select_related("workspace")
        .filter(
            workspace__uuid=workspace_uuid,
            created_by_principal_uuid__isnull=False,
        )
        .order_by("-created_at", "-pk")
    )
    return rows.count(), tuple(_projection(row) for row in rows[offset : offset + limit])


def admin_issue_workspace_invitation(
    actor: CredentialContext,
    provider: AuthorizationProvider,
    workspace_uuid: uuid.UUID,
    email: str,
    *,
    audit: RequestAudit | None = None,
) -> WorkspaceInvitationProjection:
    """A service can invite a verified human without impersonating its contact."""
    scope, actor = _authorize(actor, provider, workspace_uuid)
    email = _normalized_email(email)
    _require_delivery_eligible_email(email)
    _consume_delivery_budget(actor.principal.uuid)
    attribution = _attribution(actor.principal.uuid, audit)
    with transaction.atomic():
        workspace = _locked_scope("workspace", scope)
        _fence_actor(actor)
        _require_workspace_eligible(workspace)
        current = list(
            WorkspaceInvitation.objects.select_for_update()
            .filter(workspace=workspace, accepted_at__isnull=True, revoked_at__isnull=True)
            .filter(_email_query(email))
        )
        if any(invitation.created_by_principal_uuid is not None for invitation in current):
            raise WorkspaceInvitationError("invitation_exists", "A current invitation already exists")
        for invitation in current:
            _cancel_locked_invitation(invitation, attribution)
        invitation = WorkspaceInvitation.objects.create(
            workspace=workspace,
            email=email,
            role="",
            created_by_principal_uuid=actor.principal.uuid,
            expires_at=timezone.now() + timedelta(seconds=WORKSPACE_INVITATION_TOKEN_MAX_AGE_SECONDS),
        )
        _write_audit(invitation, AuditAction.CREATE, attribution, new_state=_audit_state(invitation))
        _schedule_delivery(invitation)
    return _committed_projection(invitation.pk)


def _manage(
    actor: CredentialContext,
    provider: AuthorizationProvider,
    workspace_uuid: uuid.UUID,
    invitation_uuid: uuid.UUID,
    *,
    revoke: bool,
    audit: RequestAudit | None,
) -> WorkspaceInvitationProjection:
    """Use the same generation/status/signing invariants for resend and revoke."""
    scope, actor = _authorize(actor, provider, workspace_uuid)
    pending = WorkspaceInvitation.objects.filter(
        public_id=invitation_uuid,
        role="",
        created_by_principal_uuid__isnull=False,
        accepted_at__isnull=True,
        revoked_at__isnull=True,
    )
    issuer = None
    if not revoke:
        hint = pending.filter(workspace__uuid=workspace_uuid).first()
        if hint is None:
            raise _unavailable()
        issuer = _resend_issuer(hint, provider, scope, workspace_uuid, audit)
        _consume_delivery_budget(actor.principal.uuid)
    with transaction.atomic():
        workspace = _locked_scope("workspace", scope)
        _fence_actor(actor)
        _require_workspace_eligible(workspace)
        invitation = pending.select_for_update().filter(workspace=workspace).first()
        if invitation is None:
            raise _unavailable()
        attribution = _attribution(actor.principal.uuid, audit)
        if issuer is None:
            _cancel_locked_invitation(invitation, attribution)
        else:
            try:
                if invitation.created_by_principal_uuid != issuer.uuid or resolve_principal_uuid(issuer.uuid) != issuer:
                    raise _require_reissue()
            except PrincipalResolutionError as exc:
                raise _require_reissue() from exc
            _require_delivery_eligible_email(invitation.email)
            previous = _audit_state(invitation)
            invitation.generation = uuid.uuid4()
            invitation.expires_at = timezone.now() + timedelta(seconds=WORKSPACE_INVITATION_TOKEN_MAX_AGE_SECONDS)
            invitation.save(update_fields=["generation", "expires_at", *reset_delivery(invitation), "updated_at"])
            _write_audit(
                invitation,
                AuditAction.UPDATE,
                attribution,
                previous_state=previous,
                new_state=_audit_state(invitation),
            )
            _schedule_delivery(invitation)
    return _committed_projection(invitation.pk)


def admin_resend_workspace_invitation(
    actor: CredentialContext,
    provider: AuthorizationProvider,
    workspace_uuid: uuid.UUID,
    invitation_uuid: uuid.UUID,
    *,
    audit: RequestAudit | None = None,
) -> WorkspaceInvitationProjection:
    """Rotate the generation; a token from any earlier delivery stops working."""
    return _manage(actor, provider, workspace_uuid, invitation_uuid, revoke=False, audit=audit)


def admin_revoke_workspace_invitation(
    actor: CredentialContext,
    provider: AuthorizationProvider,
    workspace_uuid: uuid.UUID,
    invitation_uuid: uuid.UUID,
    *,
    audit: RequestAudit | None = None,
) -> WorkspaceInvitationProjection:
    """Revoke only the invitation in the exact authorized workspace."""
    return _manage(actor, provider, workspace_uuid, invitation_uuid, revoke=True, audit=audit)


def _verified_recipient(user: User, identity: VerifiedIdentity, invited_email: str) -> PrincipalRef:
    """Resolve the exact provider binding and check the current account and email."""
    recipient = resolve_verified_principal(identity)
    if recipient != principal_for_user(user):
        raise _unavailable()
    accounts = get_user_model().objects.filter(is_active=True)
    current = accounts.select_related("profile").filter(pk=user.pk).first()
    if current is None or is_temporary_ctf_account(current):
        raise _unavailable()
    invited_email = _normalized_email(invited_email)
    if identity.email_verified is not True or _normalized_email(identity.email) != invited_email:
        raise _unavailable()
    if accounts.filter(_email_query(invited_email)).exclude(pk=user.pk).exclude(profile__is_ctf_account=True).exists():
        raise _unavailable()
    return recipient


def _lock_eligible_invitation(
    pending: QuerySet[WorkspaceInvitation],
    workspace: Workspace,
    *,
    issuer: PrincipalRef,
    recipient: PrincipalRef,
    user: User,
    identity: VerifiedIdentity,
    invited_email: str,
) -> WorkspaceInvitation:
    """Recheck the invitation and its principals after locking the workspace."""
    invitation = (
        pending.select_for_update()
        .filter(workspace=workspace, created_by_principal_uuid=issuer.uuid, email=invited_email)
        .first()
    )
    if invitation is None or _verified_recipient(user, identity, invitation.email) != recipient:
        raise _unavailable()
    if resolve_principal_uuid(issuer.uuid) != issuer:
        raise _unavailable()
    if WorkspaceInvitationRemovalFence.objects.filter(
        workspace=workspace, principal_uuid=recipient.uuid, through_invitation_id__gte=invitation.pk
    ).exists():
        raise _unavailable()
    return invitation


def policy_accept_workspace_invitation(
    user: User,
    identity: VerifiedIdentity,
    claim: WorkspaceInvitationClaim,
    provider: AuthorizationProvider,
    *,
    audit: RequestAudit | None = None,
) -> uuid.UUID:
    """Consume a policy invitation and add one membership during fresh provider login."""
    pending = _pending_policy_invitation(claim)
    hint = pending.select_related("workspace").filter(expires_at__gt=timezone.now()).first()
    if hint is None or hint.created_by_principal_uuid is None:
        raise _unavailable()
    try:
        recipient = _verified_recipient(user, identity, hint.email)
        issuer = resolve_principal_uuid(hint.created_by_principal_uuid)
        scope = hierarchy_target_scope("workspace", hint.workspace.uuid)
    except (PrincipalResolutionError, AccountScopeError) as exc:
        raise _unavailable() from exc
    if _check_inviter(provider, issuer, scope, hint.workspace.uuid, audit) != DecisionKind.ALLOWED:
        raise _unavailable()
    attribution = _attribution(recipient.uuid, audit)
    try:
        with transaction.atomic():
            workspace = _locked_scope("workspace", scope)
            _require_workspace_eligible(workspace)
            invitation = _lock_eligible_invitation(
                pending,
                workspace,
                issuer=issuer,
                recipient=recipient,
                user=user,
                identity=identity,
                invited_email=hint.email,
            )
            accepted_at = timezone.now()
            if invitation.expires_at <= accepted_at:
                raise _unavailable()
            membership_exists = (
                WorkspaceMembership.objects.filter(workspace=workspace)
                .filter(Q(principal_uuid=recipient.uuid) | Q(user_id=user.pk))
                .exists()
            )
            if not membership_exists:
                _add_scope_member_locked(workspace, recipient, recipient.uuid, audit)
            previous = _audit_state(invitation)
            invitation.accepted_at = accepted_at
            invitation.accepted_by_principal_uuid = recipient.uuid
            invitation.save(update_fields=["accepted_at", "accepted_by_principal_uuid", "updated_at"])
            _write_audit(
                invitation,
                AuditAction.CLOSE,
                attribution,
                previous_state=previous,
                new_state=_audit_state(invitation),
            )
    except (PrincipalResolutionError, AccountScopeError) as exc:
        raise _unavailable() from exc
    except WorkspaceQuotaRejected as rejected:
        raise_member_seats_exhausted(rejected, attribution)
    if membership_exists:
        raise WorkspaceInvitationError("membership_exists", "Workspace membership already exists")
    return workspace.uuid
