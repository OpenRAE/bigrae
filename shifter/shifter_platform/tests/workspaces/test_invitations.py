"""Signing, staging, and delivery for the mounted workspace invitation policy."""

from __future__ import annotations

import re
from datetime import timedelta
from urllib.parse import unquote

import pytest
from django.contrib.auth import get_user_model
from django.core import signing
from django.db import transaction
from django.utils import timezone

from shared.audit import AuditAction, AuditEntityType
from shared.identity_platform_email import is_allowed_identity_email
from shared.models import AuditLog
from tests.workspaces.policy_support import (
    Provider,
    create_account_workspace,
    create_invitation_recipient,
    policy_actor,
)
from workspaces import services
from workspaces.models import WorkspaceInvitation
from workspaces.services._invitations import _token

pytestmark = pytest.mark.django_db(transaction=True)
_TOKEN_RE = re.compile(r"#token=([^\s<\"']+)")


@pytest.fixture
def invitation_admin(settings):
    """Use a persisted human session so delivery runs at the actual database commit."""
    settings.SITE_URL = "https://shifter.example.test"
    actor = policy_actor(actions=frozenset({"workspace.manage_invitations"}))
    return actor, Provider(), create_account_workspace()


def _issue(invitation_admin, email, recorded_workspace_email):
    actor, provider, workspace = invitation_admin
    projection = services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, email)
    message = recorded_workspace_email.get(timeout=2)
    html_token = _TOKEN_RE.search(message.alternatives[0][0])
    text_token = _TOKEN_RE.search(message.body)
    assert html_token is not None
    assert text_token is not None
    assert html_token.group(1) == text_token.group(1)
    return projection, unquote(html_token.group(1))


def _signed_payload(token):
    return signing.loads(token, salt=services.WORKSPACE_INVITATION_SIGNING_SALT, max_age=3600)


def test_issue_uses_django_timestamp_signing_and_post_commit_email(invitation_admin, recorded_workspace_email):
    actor, _, _ = invitation_admin
    projection, token = _issue(invitation_admin, " New.Person@Example.COM ", recorded_workspace_email)
    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)

    assert _signed_payload(token) == {
        "v": 1,
        "invitation": str(invitation.public_id),
        "generation": str(invitation.generation),
    }
    assert projection.email == "new.person@example.com"
    assert invitation.role == ""
    assert projection.status == "pending"
    assert AuditLog.objects.filter(
        entity_type=AuditEntityType.WORKSPACE_INVITATION,
        entity_id=invitation.pk,
        action=AuditAction.CREATE,
        actor_principal_uuid=actor.principal.uuid,
    ).exists()


def test_unicode_allowlist_keeps_the_actual_delivery_destination(invitation_admin, settings, recorded_workspace_email):
    settings.AUTH_PROVIDER = "identity_platform"
    settings.IDENTITY_ALLOWED_EMAIL_DOMAIN = "organization.example"
    settings.IDENTITY_ALLOWED_EMAILS = ["recipient@straße.example"]
    actor, provider, workspace = invitation_admin

    projection = services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, "recipient@straße.example")
    assert projection.email == "recipient@xn--strae-oqa.example"
    assert recorded_workspace_email.get(timeout=2).to == ["recipient@xn--strae-oqa.example"]
    assert is_allowed_identity_email("recipient@straße.example")
    assert is_allowed_identity_email("recipient@xn--strae-oqa.example")
    assert not is_allowed_identity_email("recipient@strasse.example")

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, "recipient@strasse.example")
    assert caught.value.code == "invitation_email_invalid"
    assert WorkspaceInvitation.objects.filter(workspace=workspace).count() == 1
    assert recorded_workspace_email.empty()


@pytest.mark.django_db(transaction=False)
def test_historical_unicode_domain_preserves_duplicate_and_recipient_checks(
    invitation_admin, recorded_workspace_email, django_capture_on_commit_callbacks
):
    actor, provider, workspace = invitation_admin
    with django_capture_on_commit_callbacks(execute=True):
        projection = services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, "recipient@é.example")
    assert recorded_workspace_email.get(timeout=2).to == ["recipient@xn--9ca.example"]
    row = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    row.email = "recipient@é.example"
    row.save(update_fields=["email"])

    with pytest.raises(services.WorkspaceInvitationError) as duplicate:
        services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, "recipient@xn--9ca.example")
    assert duplicate.value.code == "invitation_exists"
    with django_capture_on_commit_callbacks(execute=True):
        services.admin_resend_workspace_invitation(actor, provider, workspace.uuid, row.public_id)
    assert recorded_workspace_email.get(timeout=2).to == ["recipient@xn--9ca.example"]
    row.refresh_from_db()
    claim = services.stage_workspace_invitation_token(_token(row))
    user, principal, identity = create_invitation_recipient("recipient@é.example")
    conflict = get_user_model().objects.create_user(
        username="canonical-email-conflict", email="recipient@xn--9ca.example"
    )

    with pytest.raises(services.WorkspaceInvitationError) as ambiguous:
        services.policy_accept_workspace_invitation(user, identity, claim, provider)
    assert ambiguous.value.code == "invitation_invalid"
    conflict.is_active = False
    conflict.save(update_fields=["is_active"])
    assert services.policy_accept_workspace_invitation(user, identity, claim, provider) == workspace.uuid
    row.refresh_from_db()
    assert row.accepted_by_principal_uuid == principal.uuid


@pytest.mark.parametrize(
    "site_url",
    [
        "http://shifter.example.test",
        "https://user:password@shifter.example.test",
        "https://shifter.example.test/unexpected-path",
    ],
)
def test_issue_rejects_unsafe_delivery_origins(invitation_admin, settings, site_url):
    settings.DEBUG = False
    settings.SITE_URL = site_url
    actor, provider, workspace = invitation_admin

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, "safe-origin@example.com")

    assert caught.value.code == "invitation_delivery_unavailable"
    assert not WorkspaceInvitation.objects.filter(workspace=workspace).exists()


@pytest.mark.parametrize("token", ["not-signed", "", "x" * 4097])
def test_stage_rejects_malformed_or_oversize_tokens(token):
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.stage_workspace_invitation_token(token)
    assert caught.value.code == "invitation_invalid"


def test_tampered_expired_and_revoked_policy_tokens_share_bounded_failure(invitation_admin, monkeypatch):
    actor, provider, workspace = invitation_admin
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    projection = services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, "invitee@example.test")
    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    token = _token(invitation)

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.stage_workspace_invitation_token(f"{token}x")
    assert caught.value.code == "invitation_invalid"

    invitation.expires_at = timezone.now() - timedelta(seconds=1)
    invitation.save(update_fields=["expires_at"])
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.stage_workspace_invitation_token(token)
    assert caught.value.code == "invitation_invalid"

    invitation.expires_at = timezone.now() + timedelta(days=1)
    invitation.save(update_fields=["expires_at"])
    services.admin_revoke_workspace_invitation(actor, provider, workspace.uuid, invitation.public_id)
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.stage_workspace_invitation_token(token)
    assert caught.value.code == "invitation_invalid"


def test_resend_rotates_the_signed_delivery_generation(invitation_admin, recorded_workspace_email):
    actor, provider, workspace = invitation_admin
    projection, first_token = _issue(invitation_admin, "rotate@example.com", recorded_workspace_email)
    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    first_generation = invitation.generation

    resent = services.admin_resend_workspace_invitation(actor, provider, workspace.uuid, invitation.public_id)
    second_message = recorded_workspace_email.get(timeout=2)
    second_token = unquote(_TOKEN_RE.search(second_message.body).group(1))
    invitation.refresh_from_db()

    assert resent.status == "pending"
    assert invitation.generation != first_generation
    assert _signed_payload(first_token)["generation"] == str(first_generation)
    assert _signed_payload(second_token)["generation"] == str(invitation.generation)


def test_denied_policy_cannot_issue_resend_or_revoke(invitation_admin, recorded_workspace_email):
    actor, _, workspace = invitation_admin
    denied = Provider(allowed=False)
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.admin_issue_workspace_invitation(actor, denied, workspace.uuid, "denied@example.com")
    assert caught.value.code == "invitation_invalid"
    assert not WorkspaceInvitation.objects.filter(workspace=workspace).exists()

    projection, token = _issue(invitation_admin, "current@example.com", recorded_workspace_email)
    for command in (services.admin_resend_workspace_invitation, services.admin_revoke_workspace_invitation):
        with pytest.raises(services.WorkspaceInvitationError) as caught:
            command(actor, denied, workspace.uuid, projection.invitation_uuid)
        assert caught.value.code == "invitation_invalid"
    assert services.stage_workspace_invitation_token(token).invitation_uuid == projection.invitation_uuid
    assert recorded_workspace_email.empty()


def test_personal_workspace_rejects_invitation_issue(invitation_admin):
    actor, provider, workspace = invitation_admin
    workspace.personal_for_user = get_user_model().objects.get(identity_principal__uuid=actor.principal.uuid)
    workspace.save(update_fields=["personal_for_user"])

    with pytest.raises(services.WorkspaceMembershipError) as caught:
        services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, "collaborator@example.com")
    assert caught.value.code == "personal_workspace_protected"
    assert not WorkspaceInvitation.objects.filter(workspace=workspace).exists()


def test_archived_workspace_rejects_invitation_issue(invitation_admin):
    actor, provider, workspace = invitation_admin
    workspace.archived_at = timezone.now()
    workspace.save(update_fields=["archived_at"])

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, "archived@example.com")
    assert caught.value.code == "invitation_invalid"
    assert not WorkspaceInvitation.objects.filter(workspace=workspace).exists()


def test_expired_status_is_derived_without_mutating_the_row(invitation_admin, recorded_workspace_email):
    actor, provider, workspace = invitation_admin
    projection, _ = _issue(invitation_admin, "expired@example.com", recorded_workspace_email)
    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    invitation.expires_at = timezone.now() - timedelta(seconds=1)
    invitation.save(update_fields=["expires_at"])

    count, (listed,) = services.admin_list_workspace_invitations(actor, provider, workspace.uuid)

    assert count == 1
    assert listed.status == "expired"
    invitation.refresh_from_db()
    assert invitation.accepted_at is None
    assert invitation.revoked_at is None


def test_issue_reports_backend_acceptance_after_commit(invitation_admin, recorded_workspace_email):
    projection, _ = _issue(invitation_admin, "accepted@example.com", recorded_workspace_email)
    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    assert projection.delivery_status == "accepted"
    assert (invitation.delivery_status, invitation.delivery_reason) == ("accepted", "backend_accepted")
    assert invitation.delivery_observed_at is not None


def test_refused_delivery_is_recorded_without_undoing_the_invitation(invitation_admin, refused_workspace_email):
    actor, provider, workspace = invitation_admin
    projection = services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, "refused@example.com")

    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    assert len(refused_workspace_email) == 1
    assert projection.status == "pending"
    assert projection.delivery_status == "failed"
    assert invitation.delivery_reason == "recipient_rejected"


def test_unavailable_transport_sends_nothing_and_says_so(invitation_admin, settings, recorded_workspace_email):
    settings.EMAIL_DELIVERY_AVAILABLE = False
    actor, provider, workspace = invitation_admin
    projection = services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, "nowhere@example.com")

    assert recorded_workspace_email.empty()
    assert projection.delivery_status == "unavailable"


def test_resend_fences_the_superseded_generation_send(invitation_admin, recorded_workspace_email):
    actor, provider, workspace = invitation_admin
    with transaction.atomic():
        issued = services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, "fenced@example.com")
        services.admin_resend_workspace_invitation(actor, provider, workspace.uuid, issued.invitation_uuid)
        assert recorded_workspace_email.empty()

    message = recorded_workspace_email.get(timeout=2)
    assert recorded_workspace_email.empty()
    token = unquote(_TOKEN_RE.search(message.body).group(1))
    invitation = WorkspaceInvitation.objects.get(public_id=issued.invitation_uuid)
    assert _signed_payload(token)["generation"] == str(invitation.generation)
    assert invitation.delivery_status == "accepted"


def test_revoke_in_the_same_transaction_suppresses_the_send(invitation_admin, recorded_workspace_email):
    actor, provider, workspace = invitation_admin
    with transaction.atomic():
        issued = services.admin_issue_workspace_invitation(actor, provider, workspace.uuid, "revoked@example.com")
        services.admin_revoke_workspace_invitation(actor, provider, workspace.uuid, issued.invitation_uuid)
        assert recorded_workspace_email.empty()

    assert recorded_workspace_email.empty()
    assert WorkspaceInvitation.objects.get(public_id=issued.invitation_uuid).delivery_status == "pending"
