"""Signed invitations add explicit principal facts, without application grants."""

import json
from dataclasses import replace
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from config.logging import ECSFormatter
from management import services as identities
from management.models import Principal, UserProfile
from shared.audit import AuditAction, AuditEntityType, RequestAudit
from shared.authorization import AuthorizationDecision, CredentialCeiling, DecisionKind
from shared.credentials import CredentialContext
from shared.identity_platform_email import is_allowed_identity_email
from shared.models import AuditLog
from shared.verified_identity import VerifiedIdentity
from tests._credential_helpers import persisted_credential
from tests.workspaces.policy_support import (
    Provider,
    create_account_workspace,
    create_invitation_recipient,
    create_legacy_invitation,
    create_policy_invitation,
    policy_actor,
)
from workspaces import services
from workspaces.models import (
    QUOTA_MODE_ENFORCING,
    QUOTA_OUTCOME_REJECTED,
    QUOTA_RESOURCE_MEMBER_SEATS,
    Workspace,
    WorkspaceInvitation,
    WorkspaceInvitationRemovalFence,
    WorkspaceMembership,
    WorkspaceQuotaDecision,
    WorkspaceQuotaPolicy,
)
from workspaces.roles import WorkspaceRole
from workspaces.services._invitations import _token

pytestmark = pytest.mark.django_db


def test_service_issues_rotates_and_revokes_invitation_without_human_creator(monkeypatch):
    workspace = create_account_workspace()
    actor = policy_actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    invitation = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "recipient@example.test")
    row = WorkspaceInvitation.objects.get(public_id=invitation.invitation_uuid)
    assert row.created_by_id is None
    assert row.created_by_principal_uuid == actor.principal.uuid
    assert row.role == ""
    old_token = _token(row)
    services.admin_resend_workspace_invitation(actor, Provider(), workspace.uuid, row.public_id)
    with pytest.raises(services.WorkspaceInvitationError):
        services.stage_workspace_invitation_token(old_token)
    services.admin_revoke_workspace_invitation(actor, Provider(), workspace.uuid, row.public_id)
    row.refresh_from_db()
    assert row.revoked_at is not None
    assert not WorkspaceMembership.objects.filter(workspace=workspace).exists()


def test_resend_requires_current_inviter_authority(monkeypatch):
    workspace = create_account_workspace()
    actions = frozenset({"workspace.manage_invitations"})
    issuer = policy_actor("service", actions=actions)
    administrator = policy_actor("service", actions=actions)
    deliveries = []
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", deliveries.append)
    projection = services.admin_issue_workspace_invitation(issuer, Provider(), workspace.uuid, "recipient@example.test")
    row = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    generation = row.generation

    class CurrentPolicy(Provider):
        def check(self, request):
            if request.principal.uuid == issuer.principal.uuid:
                return AuthorizationDecision(DecisionKind.DENIED, "policy_denied")
            return super().check(request)

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.admin_resend_workspace_invitation(administrator, CurrentPolicy(), workspace.uuid, row.public_id)
    assert caught.value.code == "invitation_requires_reissue"
    row.refresh_from_db()
    assert row.generation == generation
    assert len(deliveries) == 1
    assert (
        services.admin_revoke_workspace_invitation(administrator, CurrentPolicy(), workspace.uuid, row.public_id).status
        == "revoked"
    )


@pytest.mark.parametrize(
    ("email", "eligible", "stored_email"),
    [
        ("recipient@organization.example", True, "recipient@organization.example"),
        ("partner@other.example", True, "partner@other.example"),
        ("recipient@straße.example", True, "recipient@xn--strae-oqa.example"),
        ("recipient@strasse.example", False, None),
        ("outside@other.example", False, None),
    ],
)
def test_identity_platform_invitation_uses_login_email_policy(monkeypatch, settings, email, eligible, stored_email):
    settings.AUTH_PROVIDER = "identity_platform"
    settings.IDENTITY_ALLOWED_EMAIL_DOMAIN = "organization.example"
    settings.IDENTITY_ALLOWED_EMAILS = ["partner@other.example", "recipient@straße.example"]
    assert is_allowed_identity_email(email) is eligible
    workspace = create_account_workspace()
    if eligible:
        assert create_policy_invitation(monkeypatch, workspace, email).email == stored_email
    else:
        with pytest.raises(services.WorkspaceInvitationError) as caught:
            create_policy_invitation(monkeypatch, workspace, email)
        assert caught.value.code == "invitation_email_invalid"
        assert not WorkspaceInvitation.objects.filter(workspace=workspace).exists()


@pytest.mark.parametrize("departure", ["remove", "leave"])
def test_removing_member_revokes_matching_invitation_and_fences_prior_issues(monkeypatch, staged_invitation, departure):
    row, user, principal, identity, _claim = staged_invitation
    other = create_policy_invitation(monkeypatch, row.workspace, "unrelated@other.example")
    actions = frozenset({"workspace.manage_members", "workspace.manage_invitations"})
    administrator = policy_actor("service", actions=actions)
    services.admin_add_scope_member(administrator, Provider(), "workspace", row.workspace.uuid, principal)

    audit = RequestAudit(request_id="remove-member-with-invitation")
    actor_uuid = administrator.principal.uuid
    if departure == "leave":
        departing_actor = persisted_credential(
            CredentialContext(
                principal, "session", uuid4(), CredentialCeiling(frozenset({"workspace.leave"})), frozenset()
            )
        )
        services.policy_leave_workspace(departing_actor, Provider(), row.workspace.uuid, audit=audit)
        actor_uuid = principal.uuid
    else:
        services.admin_remove_scope_member(
            administrator, Provider(), "workspace", row.workspace.uuid, principal.uuid, audit=audit
        )

    row.refresh_from_db()
    other.refresh_from_db()
    assert row.revoked_at is not None
    assert other.revoked_at is None
    assert (
        WorkspaceInvitationRemovalFence.objects.get(
            workspace=row.workspace, principal_uuid=principal.uuid
        ).through_invitation_id
        == other.pk
    )
    assert AuditLog.objects.filter(
        entity_type=AuditEntityType.WORKSPACE_INVITATION,
        entity_id=row.pk,
        action=AuditAction.CANCEL,
        request_id=audit.request_id,
        actor_principal_uuid=actor_uuid,
    ).exists()
    user.email = other.email
    user.save(update_fields=["email"])
    identity = replace(identity, email=other.email)
    old_claim = services.stage_workspace_invitation_token(_token(other))
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.policy_accept_workspace_invitation(user, identity, old_claim, Provider())
    assert caught.value.code == "invitation_invalid"
    assert not WorkspaceMembership.objects.filter(workspace=row.workspace, principal_uuid=principal.uuid).exists()
    _assert_unconsumed(other)
    assert not AuditLog.objects.filter(
        entity_type=AuditEntityType.WORKSPACE_INVITATION, entity_id=other.pk, action=AuditAction.CLOSE
    ).exists()
    services.admin_revoke_workspace_invitation(administrator, Provider(), row.workspace.uuid, other.public_id)
    fresh = create_policy_invitation(monkeypatch, row.workspace, identity.email)
    claim = services.stage_workspace_invitation_token(_token(fresh))
    assert services.policy_accept_workspace_invitation(user, identity, claim, Provider()) == row.workspace.uuid


def _assert_unconsumed(row):
    row.refresh_from_db()
    assert row.accepted_at is None
    assert row.accepted_by_principal_uuid is None


def test_acceptance_requires_fresh_matching_provider_binding_and_current_inviter_authority(staged_invitation):
    row, user, principal, identity, claim = staged_invitation
    sibling = create_account_workspace()
    _, _, other_identity = create_invitation_recipient("other@example.test")
    denied_cases = (
        (replace(identity, issuer="https://other.example.test"), Provider()),
        (replace(identity, subject="different-subject"), Provider()),
        (replace(identity, email="different@example.test"), Provider()),
        (replace(other_identity, email=identity.email), Provider()),
        (identity, Provider(allowed=False)),
        (identity, Provider(allowed_targets=frozenset({sibling.uuid}))),
    )
    for evidence, provider in denied_cases:
        with pytest.raises(services.WorkspaceInvitationError) as caught:
            services.policy_accept_workspace_invitation(user, evidence, claim, provider)
        assert caught.value.code == "invitation_invalid"
        _assert_unconsumed(row)
        assert not WorkspaceMembership.objects.filter(workspace=row.workspace).exists()

    provider = Provider(allowed_targets=frozenset({row.workspace.uuid}))
    audit = RequestAudit(request_id="acceptance-request")
    token = _token(row)
    assert (
        services.policy_accept_workspace_invitation(user, identity, claim, provider, audit=audit) == row.workspace.uuid
    )
    (check,) = provider.requests
    assert check.action == "workspace.manage_invitations"
    assert check.principal.uuid == row.created_by_principal_uuid
    assert check.target.uuid == row.workspace.uuid
    assert check.scope.organization_uuid == row.workspace.organization.uuid
    assert check.scope.account_uuid == row.workspace.organization.account.uuid
    assert check.credential.actions == frozenset({"workspace.manage_invitations"})
    assert check.credential.target == check.target
    membership = WorkspaceMembership.objects.get(workspace=row.workspace, principal_uuid=principal.uuid)
    assert membership.role == "" and membership.user_id is None
    row.refresh_from_db()
    assert row.accepted_at is not None
    assert row.accepted_by_principal_uuid == principal.uuid
    events = AuditLog.objects.filter(request_id=audit.request_id)
    assert {(event.entity_type, event.action) for event in events} >= {
        (AuditEntityType.WORKSPACE_INVITATION, AuditAction.CLOSE),
        (AuditEntityType.WORKSPACE, AuditAction.CREATE),
    }
    for event in events:
        assert event.actor_principal_uuid == principal.uuid
        assert event.actor_id is None
        serialized = repr((event.previous_state, event.new_state, event.context))
        assert row.email not in serialized
        assert token not in serialized
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.policy_accept_workspace_invitation(user, identity, claim, Provider())
    assert caught.value.code == "invitation_invalid"
    assert WorkspaceMembership.objects.filter(workspace=row.workspace).count() == 1


@pytest.mark.parametrize("temporary_recipient", [False, True])
def test_account_origin_is_checked_using_current_sql_state(staged_invitation, temporary_recipient):
    row, user, principal, identity, claim = staged_invitation

    class DirectoryChangeProvider(Provider):
        def check(self, request):
            if temporary_recipient:
                UserProfile.objects.filter(user=user).update(is_ctf_account=True, user_type="ctf_participant")
            else:
                Principal.objects.filter(uuid=row.created_by_principal_uuid).update(is_active=False)
            return super().check(request)

    # The login user can already have a cached profile when the provider check runs.
    assert not user.profile.is_ctf_account
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.policy_accept_workspace_invitation(user, identity, claim, DirectoryChangeProvider())
    assert caught.value.code == "invitation_invalid"
    _assert_unconsumed(row)
    assert not WorkspaceMembership.objects.filter(workspace=row.workspace, principal_uuid=principal.uuid).exists()


@pytest.mark.parametrize("field", ["generation", "expires_at"])
def test_acceptance_rechecks_the_current_invitation_after_the_policy_decision(staged_invitation, field):
    row, user, principal, identity, claim = staged_invitation
    updated = uuid4() if field == "generation" else timezone.now()

    class InvitationChangeProvider(Provider):
        def check(self, request):
            WorkspaceInvitation.objects.filter(pk=row.pk).update(**{field: updated})
            return super().check(request)

    provider = InvitationChangeProvider()
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.policy_accept_workspace_invitation(user, identity, claim, provider)

    assert len(provider.requests) == 1
    assert caught.value.code == "invitation_invalid"
    _assert_unconsumed(row)
    assert getattr(row, field) == updated
    assert not WorkspaceMembership.objects.filter(workspace=row.workspace, principal_uuid=principal.uuid).exists()


def test_ambiguity_checks_all_active_non_temporary_accounts(monkeypatch):
    email = "shared-email@example.test"
    for index in range(3):
        temporary = get_user_model().objects.create_user(username=f"temporary-{index}", email=email)
        UserProfile.objects.filter(user=temporary).update(is_ctf_account=True, user_type="ctf_participant")
    conflict = get_user_model().objects.create_user(username="eligible-conflict", email=email.upper())
    UserProfile.objects.filter(user=conflict).delete()
    user, principal, identity = create_invitation_recipient(email)
    row = create_policy_invitation(monkeypatch, create_account_workspace(), email)
    claim = services.stage_workspace_invitation_token(_token(row))

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.policy_accept_workspace_invitation(user, identity, claim, Provider())

    assert caught.value.code == "invitation_invalid"
    _assert_unconsumed(row)
    assert not WorkspaceMembership.objects.filter(workspace=row.workspace, principal_uuid=principal.uuid).exists()


@pytest.mark.parametrize("principal_keyed", [False, True])
def test_eligible_existing_membership_consumes_invitation(staged_invitation, principal_keyed):
    row, user, principal, identity, claim = staged_invitation
    membership = WorkspaceMembership.objects.create(
        workspace=row.workspace,
        **(
            {"principal_uuid": principal.uuid, "role": ""}
            if principal_keyed
            else {"user": user, "role": WorkspaceRole.MEMBER}
        ),
    )
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.policy_accept_workspace_invitation(user, identity, claim, Provider())

    assert caught.value.code == "membership_exists"
    row.refresh_from_db()
    assert row.accepted_at is not None
    assert row.accepted_by_principal_uuid == principal.uuid
    assert list(WorkspaceMembership.objects.filter(workspace=row.workspace)) == [membership]
    assert AuditLog.objects.filter(
        entity_type=AuditEntityType.WORKSPACE_INVITATION,
        entity_id=row.pk,
        action=AuditAction.CLOSE,
        actor_principal_uuid=principal.uuid,
    ).exists()


def test_legacy_member_occupies_a_seat(staged_invitation):
    row, user, principal, identity, claim = staged_invitation
    other = get_user_model().objects.create_user(username="existing-seat")
    WorkspaceMembership.objects.create(workspace=row.workspace, user=other, role=WorkspaceRole.MEMBER)
    WorkspaceQuotaPolicy.objects.create(
        workspace=row.workspace, resource=QUOTA_RESOURCE_MEMBER_SEATS, limit=1, mode=QUOTA_MODE_ENFORCING
    )

    audit = RequestAudit(request_id="seat-limit-request")
    with pytest.raises(services.WorkspaceMembershipError) as caught:
        services.policy_accept_workspace_invitation(user, identity, claim, Provider(), audit=audit)

    assert caught.value.code == "workspace_member_seats_exhausted"
    rejection = WorkspaceQuotaDecision.objects.get(workspace=row.workspace, resource=QUOTA_RESOURCE_MEMBER_SEATS)
    assert rejection.outcome == QUOTA_OUTCOME_REJECTED
    assert rejection.usage_before == 1
    assert rejection.actor_principal_uuid == principal.uuid
    assert AuditLog.objects.filter(request_id=audit.request_id, actor_principal_uuid=principal.uuid).exists()
    _assert_unconsumed(row)
    assert not WorkspaceMembership.objects.filter(workspace=row.workspace, principal_uuid=principal.uuid).exists()


def test_evaluator_error_is_bounded_and_logged_with_request_id(staged_invitation, caplog):
    row, user, principal, identity, claim = staged_invitation
    audit = RequestAudit(request_id="evaluator-request")
    provider_reason = "incomplete_batch"

    class UnavailableProvider(Provider):
        def check(self, request):
            return AuthorizationDecision(DecisionKind.EVALUATOR_ERROR, provider_reason)

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.policy_accept_workspace_invitation(user, identity, claim, UnavailableProvider(), audit=audit)

    assert caught.value.code == "invitation_invalid"
    formatter = ECSFormatter()
    (record,) = [record for record in caplog.records if record.name == "workspaces.services._policy_invitations"]
    formatted = formatter.format(record)
    assert (
        json.loads(formatted)["message"] == f"Workspace invitation evaluator_unavailable request_id={audit.request_id}"
    )
    assert provider_reason not in formatted
    _assert_unconsumed(row)
    assert not WorkspaceMembership.objects.filter(workspace=row.workspace, principal_uuid=principal.uuid).exists()


def test_acceptance_rolls_back_membership_and_consumption_on_strict_audit_failure(staged_invitation, monkeypatch):
    row, user, principal, identity, claim = staged_invitation
    audit = RequestAudit(request_id="failed-acceptance-audit")

    def reject_audit(event, *, strict):
        assert strict
        raise RuntimeError("synthetic audit failure")

    monkeypatch.setattr("workspaces.services._invitations.audit_log", reject_audit)
    with pytest.raises(RuntimeError, match="synthetic audit failure"):
        services.policy_accept_workspace_invitation(user, identity, claim, Provider(), audit=audit)

    _assert_unconsumed(row)
    assert not WorkspaceMembership.objects.filter(workspace=row.workspace, principal_uuid=principal.uuid).exists()
    assert not AuditLog.objects.filter(request_id=audit.request_id).exists()


def test_invitation_sibling_scope_cannot_be_managed(monkeypatch):
    first, sibling = create_account_workspace(), create_account_workspace()
    actor = policy_actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    invitation = services.admin_issue_workspace_invitation(actor, Provider(), first.uuid, "recipient@example.test")
    with pytest.raises(services.WorkspaceInvitationError):
        services.admin_revoke_workspace_invitation(actor, Provider(), sibling.uuid, invitation.invitation_uuid)
    assert WorkspaceInvitation.objects.get(public_id=invitation.invitation_uuid).revoked_at is None


def test_database_rejects_partial_principal_acceptance_and_mixed_creator(monkeypatch):
    from django.db import IntegrityError, transaction

    workspace = create_account_workspace()
    actor = policy_actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    invitation = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "recipient@example.test")
    for changes in ({"accepted_by_principal_uuid": actor.principal.uuid}, {"role": "owner"}):
        with pytest.raises(IntegrityError), transaction.atomic():
            WorkspaceInvitation.objects.filter(public_id=invitation.invitation_uuid).update(**changes)


@pytest.mark.parametrize("expired", [False, True])
def test_authorized_issue_retires_legacy_invitation(monkeypatch, expired):
    workspace = create_account_workspace()
    legacy = create_legacy_invitation(workspace, expired=expired)
    original_generation = legacy.generation
    actor = policy_actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    audit = RequestAudit(request_id="replace-legacy-invitation")

    with pytest.raises(services.WorkspaceInvitationError):
        services.admin_issue_workspace_invitation(actor, Provider(allowed=False), workspace.uuid, legacy.email)
    legacy.refresh_from_db()
    assert legacy.revoked_at is None
    assert legacy.generation == original_generation

    replacement = services.admin_issue_workspace_invitation(
        actor, Provider(), workspace.uuid, legacy.email.upper(), audit=audit
    )
    legacy.refresh_from_db()
    assert legacy.revoked_at is not None
    assert legacy.generation != original_generation
    current = WorkspaceInvitation.objects.get(public_id=replacement.invitation_uuid)
    assert current.public_id != legacy.public_id
    assert current.email == legacy.email
    assert current.role == ""
    assert current.created_by_principal_uuid == actor.principal.uuid
    assert current.revoked_at is None
    assert current.generation != original_generation
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, legacy.email)
    assert caught.value.code == "invitation_exists"
    events = AuditLog.objects.filter(request_id=audit.request_id, entity_type=AuditEntityType.WORKSPACE_INVITATION)
    assert {(event.entity_id, event.action, event.actor_principal_uuid) for event in events} == {
        (legacy.pk, AuditAction.CANCEL, actor.principal.uuid),
        (current.pk, AuditAction.CREATE, actor.principal.uuid),
    }


def test_reissue_restores_legacy_invitation_if_create_audit_fails(monkeypatch):
    from workspaces.services._invitations import audit_log

    legacy = create_legacy_invitation(create_account_workspace())
    original_generation = legacy.generation
    actor = policy_actor("service", actions=frozenset({"workspace.manage_invitations"}))
    audit = RequestAudit(request_id="failed-reissue-audit")

    def reject_create(event, *, strict):
        assert strict
        if event.action == AuditAction.CREATE:
            raise RuntimeError("synthetic create audit failure")
        audit_log(event, strict=strict)

    monkeypatch.setattr("workspaces.services._invitations.audit_log", reject_create)
    with pytest.raises(RuntimeError, match="synthetic create audit failure"):
        services.admin_issue_workspace_invitation(actor, Provider(), legacy.workspace.uuid, legacy.email, audit=audit)

    legacy.refresh_from_db()
    assert legacy.revoked_at is None
    assert legacy.generation == original_generation
    assert list(WorkspaceInvitation.objects.filter(workspace=legacy.workspace)) == [legacy]
    assert not AuditLog.objects.filter(request_id=audit.request_id).exists()


def test_accepted_invitation_history_survives_account_deletion(staged_invitation):
    row, user, principal, identity, claim = staged_invitation
    services.policy_accept_workspace_invitation(user, identity, claim, Provider())

    identities.mark_user_deleted(user)

    row.refresh_from_db()
    user.refresh_from_db()
    assert row.accepted_at is not None
    assert row.accepted_by_principal_uuid == principal.uuid
    assert user.is_active is False


@pytest.mark.parametrize("terminal_field", ["accepted_at", "revoked_at"])
def test_issue_preserves_terminal_legacy_history(monkeypatch, terminal_field):
    legacy = create_legacy_invitation(create_account_workspace())
    updates = {terminal_field: timezone.now()}
    if terminal_field == "accepted_at":
        updates["accepted_by_id"] = legacy.created_by_id
    WorkspaceInvitation.objects.filter(pk=legacy.pk).update(**updates)
    original_generation = legacy.generation
    actor = policy_actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)

    replacement = services.admin_issue_workspace_invitation(actor, Provider(), legacy.workspace.uuid, legacy.email)

    assert replacement.invitation_uuid != legacy.public_id
    legacy.refresh_from_db()
    assert legacy.generation == original_generation
    for field, value in updates.items():
        assert getattr(legacy, field) == value


def _workspace():
    account = services.create_account(kind="team", name="Team")
    return Workspace.objects.get(organization__account_id=account.id)


def _staged_login_request(user, claim, identity):
    from django.contrib.sessions.middleware import SessionMiddleware
    from django.test import RequestFactory

    from config.workspace_invitation_auth import attach_fresh_verified_identity
    from shared.workspace_invitation_handoff import STAGED_INVITATION_SESSION_KEY

    request = RequestFactory().get("/login/")
    SessionMiddleware(lambda value: value).process_request(request)
    request.user = user
    request.session[STAGED_INVITATION_SESSION_KEY] = {
        "invitation_uuid": str(claim.invitation_uuid),
        "generation": str(claim.generation),
    }
    attach_fresh_verified_identity(request, identity)
    return request


def test_login_handoff_accepts_an_invitation_from_the_mounted_issuer(monkeypatch):
    from config.workspace_invitation_auth import consume_staged_workspace_invitation
    from shared.workspace_invitation_handoff import INVITATION_OUTCOME_SESSION_KEY

    workspace = _workspace()
    actor = policy_actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    monkeypatch.setattr("workspaces.invitation_adapter.configured_authorization_provider", Provider)
    issued = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "handoff@example.test")
    claim = services.stage_workspace_invitation_token(
        _token(WorkspaceInvitation.objects.get(public_id=issued.invitation_uuid))
    )
    user = get_user_model().objects.create_user(username=f"handoff-{uuid4()}", email="handoff@example.test")
    principal = identities.principal_for_user(user)
    identities.bind_principal_provider_identity(principal, "https://identity.example.test", "handoff-subject")
    identity = VerifiedIdentity("https://identity.example.test", "handoff-subject", user.email, True)
    request = _staged_login_request(user, claim, identity)

    consume_staged_workspace_invitation(object(), request, user)

    assert request.session[INVITATION_OUTCOME_SESSION_KEY] == {
        "status": "accepted",
        "workspace_uuid": str(workspace.uuid),
    }
    membership = WorkspaceMembership.objects.get(workspace=workspace, principal_uuid=principal.uuid)
    assert membership.role == "" and membership.user_id is None


def test_reissue_supersedes_a_role_bearing_invitation_from_before_cutover(monkeypatch):
    from datetime import timedelta

    from django.utils import timezone

    from shared.audit import AuditAction, AuditEntityType
    from shared.models import AuditLog

    workspace = _workspace()
    actor = policy_actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    creator = get_user_model().objects.create_user(username=f"creator-{uuid4()}")
    row = WorkspaceInvitation.objects.create(
        workspace=workspace,
        email="earlier@example.test",
        role="member",
        created_by=creator,
        expires_at=timezone.now() + timedelta(days=1),
    )

    assert services.admin_list_workspace_invitations(actor, Provider(), workspace.uuid)[0] == 0
    generation = row.generation
    with pytest.raises(services.WorkspaceInvitationError):
        services.admin_resend_workspace_invitation(actor, Provider(), workspace.uuid, row.public_id)
    reissued = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "Earlier@Example.test")

    row.refresh_from_db()
    assert row.revoked_at is not None
    assert row.generation != generation
    assert reissued.invitation_uuid != row.public_id
    assert AuditLog.objects.filter(
        entity_type=AuditEntityType.WORKSPACE_INVITATION,
        entity_id=row.pk,
        action=AuditAction.CANCEL,
        actor_principal_uuid=actor.principal.uuid,
    ).exists()


def test_reissue_still_refuses_a_current_policy_invitation(monkeypatch):
    workspace = _workspace()
    actor = policy_actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    first = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "current@example.test")

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "current@example.test")

    assert caught.value.code == "invitation_exists"
    assert WorkspaceInvitation.objects.get(public_id=first.invitation_uuid).revoked_at is None


def _policy_claim(monkeypatch, email):
    workspace = _workspace()
    actor = policy_actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    issued = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, email)
    row = WorkspaceInvitation.objects.get(public_id=issued.invitation_uuid)
    token = _token(row)
    return workspace, row, token, services.stage_workspace_invitation_token(token)


def _bound_recipient(email, subject):
    user = get_user_model().objects.create_user(username=f"recipient-{uuid4()}", email=email)
    principal = identities.principal_for_user(user)
    identities.bind_principal_provider_identity(principal, "https://identity.example.test", subject)
    return user, principal, VerifiedIdentity("https://identity.example.test", subject, email, True)


def test_acceptance_fails_closed_for_ambiguous_active_accounts(monkeypatch):
    workspace, _row, _token_value, claim = _policy_claim(monkeypatch, "ambiguous@example.test")
    user, principal, identity = _bound_recipient("ambiguous@example.test", "ambiguous-subject")
    get_user_model().objects.create_user(username=f"other-{uuid4()}", email="AMBIGUOUS@example.test")

    with pytest.raises(services.WorkspaceInvitationError):
        services.policy_accept_workspace_invitation(user, identity, claim, Provider())

    assert not WorkspaceMembership.objects.filter(workspace=workspace, principal_uuid=principal.uuid).exists()


def test_acceptance_preserves_existing_membership_and_consumes_invitation(monkeypatch):
    workspace, row, _token_value, claim = _policy_claim(monkeypatch, "existing@example.test")
    user, principal, identity = _bound_recipient("existing@example.test", "existing-subject")
    WorkspaceMembership.objects.create(workspace=workspace, principal_uuid=principal.uuid, role="")

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.policy_accept_workspace_invitation(user, identity, claim, Provider())

    assert caught.value.code == "membership_exists"
    assert WorkspaceMembership.objects.filter(workspace=workspace, principal_uuid=principal.uuid).count() == 1
    row.refresh_from_db()
    assert row.accepted_at is not None


def test_acceptance_audit_records_no_recipient_address_or_token(monkeypatch):
    from shared.audit import AuditAction, AuditEntityType
    from shared.models import AuditLog

    workspace, row, token, claim = _policy_claim(monkeypatch, "audited@example.test")
    user, principal, identity = _bound_recipient("audited@example.test", "audited-subject")

    services.policy_accept_workspace_invitation(user, identity, claim, Provider())

    membership = WorkspaceMembership.objects.get(workspace=workspace, principal_uuid=principal.uuid)
    assert AuditLog.objects.filter(
        entity_type=AuditEntityType.WORKSPACE_INVITATION, entity_id=row.pk, action=AuditAction.CLOSE
    ).exists()
    serialized = " ".join(
        str(value)
        for event in AuditLog.objects.filter(entity_id__in=[row.pk, membership.pk])
        for value in (event.previous_state, event.new_state, event.context)
    )
    assert "audited@example.test" not in serialized
    assert token not in serialized
