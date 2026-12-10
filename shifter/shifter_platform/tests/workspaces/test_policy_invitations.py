"""Signed invitations add explicit principal facts, without application grants."""

from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model

from management import services as identities
from shared.verified_identity import VerifiedIdentity
from tests.workspaces.test_account_policy_admin import Provider, _actor
from workspaces import services
from workspaces.models import Workspace, WorkspaceInvitation, WorkspaceMembership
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


def test_acceptance_requires_fresh_matching_provider_binding_and_current_inviter_authority(monkeypatch):
    workspace = _workspace()
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    invitation = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "recipient@example.test")
    row = WorkspaceInvitation.objects.get(public_id=invitation.invitation_uuid)
    claim = services.stage_workspace_invitation_token(_token(row))
    user = get_user_model().objects.create_user(username=f"recipient-{uuid4()}", email="recipient@example.test")
    principal = identities.principal_for_user(user)
    identities.bind_principal_provider_identity(principal, "https://identity.example.test", "subject-one")
    identity = VerifiedIdentity("https://identity.example.test", "subject-one", user.email, True)
    wrong = VerifiedIdentity(identity.issuer, "different-subject", user.email, True)
    for evidence, provider in ((wrong, Provider()), (identity, Provider(allowed=False))):
        with pytest.raises(services.WorkspaceInvitationError):
            services.policy_accept_workspace_invitation(user, evidence, claim, provider)
        assert not WorkspaceMembership.objects.filter(workspace=workspace, principal_uuid=principal.uuid).exists()
    services.policy_accept_workspace_invitation(user, identity, claim, Provider())
    membership = WorkspaceMembership.objects.get(workspace=workspace, principal_uuid=principal.uuid)
    assert membership.role == "" and membership.user_id is None
    row.refresh_from_db()
    assert row.accepted_by_principal_uuid == principal.uuid
    with pytest.raises(services.WorkspaceInvitationError):
        services.policy_accept_workspace_invitation(user, identity, claim, Provider())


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
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    monkeypatch.setattr("shared.authorization.configured_authorization_provider", Provider)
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
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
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
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    first = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "current@example.test")

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "current@example.test")

    assert caught.value.code == "invitation_exists"
    assert WorkspaceInvitation.objects.get(public_id=first.invitation_uuid).revoked_at is None


def _policy_claim(monkeypatch, email):
    workspace = _workspace()
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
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


def test_acceptance_never_changes_an_existing_membership(monkeypatch):
    workspace, row, _token_value, claim = _policy_claim(monkeypatch, "existing@example.test")
    user, principal, identity = _bound_recipient("existing@example.test", "existing-subject")
    WorkspaceMembership.objects.create(workspace=workspace, principal_uuid=principal.uuid, role="")

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.policy_accept_workspace_invitation(user, identity, claim, Provider())

    assert caught.value.code == "membership_exists"
    assert WorkspaceMembership.objects.filter(workspace=workspace, principal_uuid=principal.uuid).count() == 1
    row.refresh_from_db()
    assert row.accepted_at is None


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
