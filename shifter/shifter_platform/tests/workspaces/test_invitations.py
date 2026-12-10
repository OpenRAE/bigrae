"""Workspace member invitation token and delivery tests (#1942, PLAT-235)."""

from __future__ import annotations

import re
from datetime import timedelta
from urllib.parse import unquote

import pytest
from django.core import signing
from django.utils import timezone

from shared.audit import AuditAction, AuditEntityType
from shared.models import AuditLog
from tests.workspaces.test_account_policy_admin import Provider, _actor
from workspaces import services
from workspaces.models import Workspace, WorkspaceInvitation

pytestmark = pytest.mark.django_db(transaction=True)

_TOKEN_RE = re.compile(r"#token=([^\s<\"']+)")


def _policy_workspace():
    """Return an account workspace and a principal allowed to manage its invitations."""
    account = services.create_account(kind="team", name="Invitation customer")
    workspace = Workspace.objects.get(organization__account_id=account.id, is_default=True)
    # A human session actor: transactional teardown cannot flush immutable provider bindings.
    actor = _actor("human", actions=frozenset({"workspace.manage_invitations"}))
    return actor, workspace


def _delivered_token(recorded_workspace_email) -> str:
    message = recorded_workspace_email.get(timeout=2)
    html_token = _TOKEN_RE.search(message.alternatives[0][0])
    text_token = _TOKEN_RE.search(message.body)
    assert html_token is not None
    assert text_token is not None
    assert html_token.group(1) == text_token.group(1)
    return unquote(html_token.group(1))


def _issue(actor, workspace, email: str, recorded_workspace_email):
    projection = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, email)
    return projection, _delivered_token(recorded_workspace_email)


def test_issue_uses_django_timestamp_signing_and_post_commit_email(settings, recorded_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    actor, workspace = _policy_workspace()

    projection, token = _issue(actor, workspace, " New.Person@Example.COM ", recorded_workspace_email)

    payload = signing.loads(token, salt=services.WORKSPACE_INVITATION_SIGNING_SALT, max_age=3600)
    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    assert payload == {
        "v": 1,
        "invitation": str(invitation.public_id),
        "generation": str(invitation.generation),
    }
    assert projection.email == "new.person@example.com"
    assert projection.status == "pending"
    assert AuditLog.objects.filter(
        entity_type=AuditEntityType.WORKSPACE_INVITATION,
        entity_id=invitation.pk,
        action=AuditAction.CREATE,
    ).exists()


@pytest.mark.parametrize(
    "site_url",
    [
        "http://shifter.example.test",
        "https://user:password@shifter.example.test",
        "https://shifter.example.test/unexpected-path",
    ],
)
def test_issue_rejects_unsafe_delivery_origins(settings, site_url):
    settings.DEBUG = False
    settings.SITE_URL = site_url
    actor, workspace = _policy_workspace()

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "safe-origin@example.com")

    assert caught.value.code == "invitation_delivery_unavailable"
    assert not WorkspaceInvitation.objects.filter(workspace=workspace).exists()


@pytest.mark.parametrize("token", ["not-signed", "", "x" * 4097])
def test_stage_rejects_malformed_or_oversize_tokens(token):
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.stage_workspace_invitation_token(token)
    assert caught.value.code == "invitation_invalid"


def test_tampered_expired_and_revoked_tokens_share_bounded_failure(settings, recorded_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    actor, workspace = _policy_workspace()
    projection, token = _issue(actor, workspace, "invitee@example.com", recorded_workspace_email)

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.stage_workspace_invitation_token(f"{token}x")
    assert caught.value.code == "invitation_invalid"

    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    invitation.expires_at = timezone.now() - timedelta(seconds=1)
    invitation.save(update_fields=["expires_at"])
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.stage_workspace_invitation_token(token)
    assert caught.value.code == "invitation_invalid"

    invitation.expires_at = timezone.now() + timedelta(days=1)
    invitation.save(update_fields=["expires_at"])
    services.admin_revoke_workspace_invitation(actor, Provider(), workspace.uuid, invitation.public_id)
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.stage_workspace_invitation_token(token)
    assert caught.value.code == "invitation_invalid"


def test_resend_rotates_generation_and_invalidates_the_old_token(settings, recorded_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    actor, workspace = _policy_workspace()
    projection, first_token = _issue(actor, workspace, "rotate@example.com", recorded_workspace_email)
    first_generation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid).generation

    resent = services.admin_resend_workspace_invitation(actor, Provider(), workspace.uuid, projection.invitation_uuid)
    second_token = _delivered_token(recorded_workspace_email)
    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)

    assert resent.status == "pending"
    assert invitation.generation != first_generation
    with pytest.raises(services.WorkspaceInvitationError):
        services.stage_workspace_invitation_token(first_token)
    assert services.stage_workspace_invitation_token(second_token).generation == invitation.generation


def test_archived_workspace_rejects_invitation_issue(settings):
    settings.SITE_URL = "https://shifter.example.test"
    actor, workspace = _policy_workspace()
    workspace.archived_at = timezone.now()
    workspace.save(update_fields=["archived_at"])

    with pytest.raises(services.WorkspaceInvitationError):
        services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "archived@example.com")

    assert not WorkspaceInvitation.objects.filter(workspace=workspace).exists()


def test_expired_status_is_derived_without_mutating_the_row(settings, recorded_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    actor, workspace = _policy_workspace()
    projection, _token_value = _issue(actor, workspace, "expired@example.com", recorded_workspace_email)
    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    invitation.expires_at = timezone.now() - timedelta(seconds=1)
    invitation.save(update_fields=["expires_at"])

    _count, listed = services.admin_list_workspace_invitations(actor, Provider(), workspace.uuid)

    assert listed[0].status == "expired"
    invitation.refresh_from_db()
    assert invitation.accepted_at is None
    assert invitation.revoked_at is None


# ---------------------------------------------------------------------------
# Delivery outcome (ADR-071, #1525)
# ---------------------------------------------------------------------------


def test_issue_reports_backend_acceptance_after_commit(settings, recorded_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    actor, workspace = _policy_workspace()

    projection, _token_value = _issue(actor, workspace, "accepted@example.com", recorded_workspace_email)

    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    assert projection.delivery_status == "accepted"
    assert (invitation.delivery_status, invitation.delivery_reason) == ("accepted", "backend_accepted")
    assert invitation.delivery_observed_at is not None


def test_refused_delivery_is_recorded_without_undoing_the_invitation(settings, refused_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    actor, workspace = _policy_workspace()

    projection = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "refused@example.com")

    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    assert len(refused_workspace_email) == 1
    assert projection.status == "pending"
    assert projection.delivery_status == "failed"
    assert invitation.delivery_reason == "recipient_rejected"


def test_unavailable_transport_sends_nothing_and_says_so(settings, recorded_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    settings.EMAIL_DELIVERY_AVAILABLE = False
    actor, workspace = _policy_workspace()

    projection = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "nowhere@example.com")

    assert recorded_workspace_email.empty()
    assert projection.delivery_status == "unavailable"


def test_resend_fences_the_superseded_generation_send(settings, recorded_workspace_email):
    """Issue and resend commit together: only the current generation is sent."""
    from django.db import transaction

    settings.SITE_URL = "https://shifter.example.test"
    actor, workspace = _policy_workspace()

    with transaction.atomic():
        issued = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "fenced@example.com")
        services.admin_resend_workspace_invitation(actor, Provider(), workspace.uuid, issued.invitation_uuid)

    token = _delivered_token(recorded_workspace_email)
    assert recorded_workspace_email.empty()
    invitation = WorkspaceInvitation.objects.get(public_id=issued.invitation_uuid)
    assert services.stage_workspace_invitation_token(token).generation == invitation.generation
    assert invitation.delivery_status == "accepted"


def test_revoke_in_the_same_transaction_suppresses_the_send(settings, recorded_workspace_email):
    from django.db import transaction

    settings.SITE_URL = "https://shifter.example.test"
    actor, workspace = _policy_workspace()

    with transaction.atomic():
        issued = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "revoked@example.com")
        services.admin_revoke_workspace_invitation(actor, Provider(), workspace.uuid, issued.invitation_uuid)

    assert recorded_workspace_email.empty()
    assert WorkspaceInvitation.objects.get(public_id=issued.invitation_uuid).delivery_status == "pending"
