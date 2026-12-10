"""Signed invitations add explicit principal facts, without application grants."""

import json
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from config.logging import ECSFormatter
from management import services as identities
from management.models import Principal, UserProfile
from shared.audit import AuditAction, AuditEntityType, RequestAudit
from shared.authorization import AuthorizationDecision, DecisionKind
from shared.models import AuditLog
from shared.verified_identity import VerifiedIdentity
from tests.workspaces.test_account_policy_admin import Provider, _actor
from workspaces import services
from workspaces.models import (
    QUOTA_MODE_ENFORCING,
    QUOTA_OUTCOME_REJECTED,
    QUOTA_RESOURCE_MEMBER_SEATS,
    Workspace,
    WorkspaceInvitation,
    WorkspaceMembership,
    WorkspaceQuotaDecision,
    WorkspaceQuotaPolicy,
)
from workspaces.roles import WorkspaceRole
from workspaces.services._invitations import _token

pytestmark = pytest.mark.django_db


def _workspace():
    account = services.create_account(kind="team", name="Team")
    return Workspace.objects.get(organization__account_id=account.id)


def test_service_issues_rotates_and_revokes_invitation_without_human_creator(monkeypatch):
    workspace = _workspace()
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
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


def _policy_invitation(monkeypatch, workspace, email):
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    invitation = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, email)
    return WorkspaceInvitation.objects.get(public_id=invitation.invitation_uuid)


def _recipient(email):
    user = get_user_model().objects.create_user(username=f"recipient-{uuid4()}", email=email)
    principal = identities.principal_for_user(user)
    identity = VerifiedIdentity("https://identity.example.test", f"subject-{user.pk}", email, True)
    identities.bind_principal_provider_identity(principal, identity.issuer, identity.subject)
    return user, principal, identity


@pytest.fixture
def staged_invitation(monkeypatch):
    row = _policy_invitation(monkeypatch, _workspace(), "recipient@example.test")
    user, principal, identity = _recipient(row.email)
    return row, user, principal, identity, services.stage_workspace_invitation_token(_token(row))


def _assert_unconsumed(row):
    row.refresh_from_db()
    assert row.accepted_at is None
    assert row.accepted_by_principal_uuid is None


def test_acceptance_requires_fresh_matching_provider_binding_and_current_inviter_authority(staged_invitation):
    row, user, principal, identity, claim = staged_invitation
    sibling = _workspace()
    _, _, other_identity = _recipient("other@example.test")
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
    user, principal, identity = _recipient(email)
    row = _policy_invitation(monkeypatch, _workspace(), email)
    claim = services.stage_workspace_invitation_token(_token(row))

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.policy_accept_workspace_invitation(user, identity, claim, Provider())

    assert caught.value.code == "invitation_invalid"
    _assert_unconsumed(row)
    assert not WorkspaceMembership.objects.filter(workspace=row.workspace, principal_uuid=principal.uuid).exists()


@pytest.mark.parametrize("principal_keyed", [False, True])
def test_eligible_existing_membership_leaves_invitation_unconsumed(staged_invitation, principal_keyed):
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
    _assert_unconsumed(row)
    assert list(WorkspaceMembership.objects.filter(workspace=row.workspace)) == [membership]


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
    first, sibling = _workspace(), _workspace()
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    invitation = services.admin_issue_workspace_invitation(actor, Provider(), first.uuid, "recipient@example.test")
    with pytest.raises(services.WorkspaceInvitationError):
        services.admin_revoke_workspace_invitation(actor, Provider(), sibling.uuid, invitation.invitation_uuid)
    assert WorkspaceInvitation.objects.get(public_id=invitation.invitation_uuid).revoked_at is None


def test_database_rejects_partial_principal_acceptance_and_mixed_creator(monkeypatch):
    from django.db import IntegrityError, transaction

    workspace = _workspace()
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    invitation = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "recipient@example.test")
    for changes in ({"accepted_by_principal_uuid": actor.principal.uuid}, {"role": "owner"}):
        with pytest.raises(IntegrityError), transaction.atomic():
            WorkspaceInvitation.objects.filter(public_id=invitation.invitation_uuid).update(**changes)


def _legacy_invitation(workspace, *, expired=False):
    creator = get_user_model().objects.create_user(username=f"legacy-creator-{uuid4()}")
    return WorkspaceInvitation.objects.create(
        workspace=workspace,
        email="legacy@example.test",
        role=WorkspaceRole.MEMBER,
        created_by=creator,
        expires_at=timezone.now() + timedelta(days=-1 if expired else 1),
    )


@pytest.mark.parametrize("expired", [False, True])
def test_authorized_issue_retires_legacy_invitation(monkeypatch, expired):
    workspace = _workspace()
    legacy = _legacy_invitation(workspace, expired=expired)
    original_generation = legacy.generation
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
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

    legacy = _legacy_invitation(_workspace())
    original_generation = legacy.generation
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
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
    legacy = _legacy_invitation(_workspace())
    updates = {terminal_field: timezone.now()}
    if terminal_field == "accepted_at":
        updates["accepted_by_id"] = legacy.created_by_id
    WorkspaceInvitation.objects.filter(pk=legacy.pk).update(**updates)
    original_generation = legacy.generation
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)

    replacement = services.admin_issue_workspace_invitation(actor, Provider(), legacy.workspace.uuid, legacy.email)

    assert replacement.invitation_uuid != legacy.public_id
    legacy.refresh_from_db()
    assert legacy.generation == original_generation
    for field, value in updates.items():
        assert getattr(legacy, field) == value
