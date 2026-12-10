"""Workspace member invitation lifecycle tests (#1942, PLAT-235)."""

from __future__ import annotations

import re
from datetime import timedelta
from urllib.parse import unquote

import pytest
from django.contrib.auth import get_user_model
from django.core import signing
from django.utils import timezone

from shared.audit import AuditAction, AuditActorType, AuditEntityType
from shared.models import AuditLog
from workspaces import services
from workspaces.models import Organization, Workspace, WorkspaceInvitation, WorkspaceMembership
from workspaces.roles import WorkspaceRole

pytestmark = pytest.mark.django_db(transaction=True)

User = get_user_model()
_TOKEN_RE = re.compile(r"#token=([^\s<\"']+)")


def _user(suffix: str, *, email: str | None = None, staff: bool = False):
    address = email or f"invite-{suffix}@example.com"
    return User.objects.create_user(username=address, email=address, is_staff=staff)


def _shared_workspace():
    owner = _user("owner", staff=True)
    workspace = Workspace.objects.create(
        organization=Organization.objects.create(name="Invitation Lab"),
        name="Shared",
    )
    WorkspaceMembership.objects.create(workspace=workspace, user=owner, role=WorkspaceRole.OWNER)
    return owner, workspace


def _audit(actor) -> services.MembershipAuditContext:
    return services.MembershipAuditContext(
        actor_type=AuditActorType.USER,
        actor_id=actor.pk,
        source_ip="192.0.2.44",
        user_agent="invitation-test",
        request_id="invitation-request",
    )


def _issue(owner, workspace, email: str, recorded_workspace_email, role: str = WorkspaceRole.MEMBER):
    projection = services.issue_workspace_invitation(
        owner,
        workspace.uuid,
        email,
        role,
        audit=_audit(owner),
    )
    message = recorded_workspace_email.get(timeout=2)
    html = message.alternatives[0][0]
    text = message.body
    html_token = _TOKEN_RE.search(html)
    text_token = _TOKEN_RE.search(text)
    assert html_token is not None
    assert text_token is not None
    assert html_token.group(1) == text_token.group(1)
    return projection, unquote(html_token.group(1))


def test_issue_uses_django_timestamp_signing_and_post_commit_email(settings, recorded_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    owner, workspace = _shared_workspace()

    projection, token = _issue(
        owner, workspace, " New.Person@Example.COM ", recorded_workspace_email, WorkspaceRole.ADMIN
    )

    payload = signing.loads(token, salt=services.WORKSPACE_INVITATION_SIGNING_SALT, max_age=3600)
    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    assert payload == {
        "v": 1,
        "invitation": str(invitation.public_id),
        "generation": str(invitation.generation),
    }
    assert projection.email == "new.person@example.com"
    assert projection.role == WorkspaceRole.ADMIN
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
    owner, workspace = _shared_workspace()
    audit = _audit(owner)

    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.issue_workspace_invitation(
            owner,
            workspace.uuid,
            "safe-origin@example.com",
            WorkspaceRole.MEMBER,
            audit=audit,
        )

    assert caught.value.code == "invitation_delivery_unavailable"
    assert not WorkspaceInvitation.objects.filter(workspace=workspace).exists()


@pytest.mark.parametrize("token", ["not-signed", "", "x" * 4097])
def test_stage_rejects_malformed_or_oversize_tokens(token):
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.stage_workspace_invitation_token(token)
    assert caught.value.code == "invitation_invalid"


@pytest.mark.django_db
def test_tampered_expired_and_revoked_policy_tokens_share_bounded_failure(monkeypatch):
    from tests.workspaces.test_account_policy_admin import Provider, _actor
    from tests.workspaces.test_policy_invitations import _workspace
    from workspaces.services._invitations import _token

    workspace = _workspace()
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    projection = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, "invitee@example.test")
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
    services.admin_revoke_workspace_invitation(actor, Provider(), workspace.uuid, invitation.public_id)
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.stage_workspace_invitation_token(token)
    assert caught.value.code == "invitation_invalid"


def test_legacy_resend_rotates_the_signed_delivery_generation(settings, recorded_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    owner, workspace = _shared_workspace()
    projection, first_token = _issue(owner, workspace, "rotate@example.com", recorded_workspace_email)
    first_generation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid).generation

    resent = services.resend_workspace_invitation(
        owner,
        workspace.uuid,
        projection.invitation_uuid,
        audit=_audit(owner),
    )
    second_message = recorded_workspace_email.get(timeout=2)
    second_token = unquote(_TOKEN_RE.search(second_message.body).group(1))
    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)

    assert resent.status == "pending"
    assert invitation.generation != first_generation
    first_payload = signing.loads(first_token, salt=services.WORKSPACE_INVITATION_SIGNING_SALT, max_age=3600)
    second_payload = signing.loads(second_token, salt=services.WORKSPACE_INVITATION_SIGNING_SALT, max_age=3600)
    assert first_payload["generation"] == str(first_generation)
    assert second_payload["generation"] == str(invitation.generation)


def test_admin_cannot_manage_owner_invitation_and_member_cannot_manage_any_invitation(
    settings, recorded_workspace_email
):
    settings.SITE_URL = "https://shifter.example.test"
    owner, workspace = _shared_workspace()
    admin = _user("admin")
    member = _user("member")
    WorkspaceMembership.objects.create(workspace=workspace, user=admin, role=WorkspaceRole.ADMIN)
    WorkspaceMembership.objects.create(workspace=workspace, user=member, role=WorkspaceRole.MEMBER)
    admin_audit = _audit(admin)
    member_audit = _audit(member)

    with pytest.raises(services.WorkspaceMembershipError) as caught:
        services.issue_workspace_invitation(
            admin,
            workspace.uuid,
            "future-owner@example.com",
            WorkspaceRole.OWNER,
            audit=admin_audit,
        )
    assert caught.value.code == "owner_authority_required"

    with pytest.raises(services.WorkspaceAuthorizationError):
        services.issue_workspace_invitation(
            member,
            workspace.uuid,
            "future-member@example.com",
            WorkspaceRole.MEMBER,
            audit=member_audit,
        )

    projection, _token = _issue(
        owner, workspace, "owner-invite@example.com", recorded_workspace_email, WorkspaceRole.OWNER
    )
    with pytest.raises(services.WorkspaceMembershipError) as caught:
        services.revoke_workspace_invitation(
            admin,
            workspace.uuid,
            projection.invitation_uuid,
            audit=admin_audit,
        )
    assert caught.value.code == "owner_authority_required"


def test_personal_and_archived_workspaces_reject_invitation_mutation(settings):
    settings.SITE_URL = "https://shifter.example.test"
    personal_owner = _user("personal", staff=True)
    personal = services.resolve_personal_workspace(personal_owner)
    personal_audit = _audit(personal_owner)

    with pytest.raises(services.WorkspaceMembershipError) as caught:
        services.issue_workspace_invitation(
            personal_owner,
            personal.workspace_uuid,
            "collaborator@example.com",
            WorkspaceRole.MEMBER,
            audit=personal_audit,
        )
    assert caught.value.code == "personal_workspace_protected"

    owner, workspace = _shared_workspace()
    workspace.archived_at = timezone.now()
    workspace.save(update_fields=["archived_at"])
    owner_audit = _audit(owner)
    with pytest.raises(services.WorkspaceInvitationError) as caught:
        services.issue_workspace_invitation(
            owner,
            workspace.uuid,
            "archived@example.com",
            WorkspaceRole.MEMBER,
            audit=owner_audit,
        )
    assert caught.value.code == "workspace_archived"


def test_expired_status_is_derived_without_mutating_the_row(settings, recorded_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    owner, workspace = _shared_workspace()
    projection, _token = _issue(owner, workspace, "expired@example.com", recorded_workspace_email)
    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    invitation.expires_at = timezone.now() - timedelta(seconds=1)
    invitation.save(update_fields=["expires_at"])

    listed = services.list_workspace_invitations(owner, workspace.uuid)

    assert listed[0].status == "expired"
    invitation.refresh_from_db()
    assert invitation.accepted_at is None
    assert invitation.revoked_at is None


# ---------------------------------------------------------------------------
# Delivery outcome (ADR-071, #1525)
# ---------------------------------------------------------------------------


def test_issue_reports_backend_acceptance_after_commit(settings, recorded_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    owner, workspace = _shared_workspace()

    projection, _token = _issue(owner, workspace, "accepted@example.com", recorded_workspace_email)

    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    assert projection.delivery_status == "accepted"
    assert (invitation.delivery_status, invitation.delivery_reason) == ("accepted", "backend_accepted")
    assert invitation.delivery_observed_at is not None


def test_refused_delivery_is_recorded_without_undoing_the_invitation(settings, refused_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    owner, workspace = _shared_workspace()

    projection = services.issue_workspace_invitation(
        owner, workspace.uuid, "refused@example.com", WorkspaceRole.MEMBER, audit=_audit(owner)
    )

    invitation = WorkspaceInvitation.objects.get(public_id=projection.invitation_uuid)
    assert len(refused_workspace_email) == 1
    assert projection.status == "pending"
    assert projection.delivery_status == "failed"
    assert invitation.delivery_reason == "recipient_rejected"


def test_unavailable_transport_sends_nothing_and_says_so(settings, recorded_workspace_email):
    settings.SITE_URL = "https://shifter.example.test"
    settings.EMAIL_DELIVERY_AVAILABLE = False
    owner, workspace = _shared_workspace()

    projection = services.issue_workspace_invitation(
        owner, workspace.uuid, "nowhere@example.com", WorkspaceRole.MEMBER, audit=_audit(owner)
    )

    assert recorded_workspace_email.empty()
    assert projection.delivery_status == "unavailable"


def test_resend_fences_the_superseded_generation_send(settings, recorded_workspace_email):
    """Issue and resend commit together: only the current generation is sent."""
    from django.db import transaction

    settings.SITE_URL = "https://shifter.example.test"
    owner, workspace = _shared_workspace()

    with transaction.atomic():
        issued = services.issue_workspace_invitation(
            owner, workspace.uuid, "fenced@example.com", WorkspaceRole.MEMBER, audit=_audit(owner)
        )
        services.resend_workspace_invitation(owner, workspace.uuid, issued.invitation_uuid, audit=_audit(owner))

    message = recorded_workspace_email.get(timeout=2)
    assert recorded_workspace_email.empty()
    token = unquote(_TOKEN_RE.search(message.body).group(1))
    invitation = WorkspaceInvitation.objects.get(public_id=issued.invitation_uuid)
    payload = signing.loads(token, salt=services.WORKSPACE_INVITATION_SIGNING_SALT, max_age=3600)
    assert payload["generation"] == str(invitation.generation)
    assert invitation.delivery_status == "accepted"


def test_revoke_in_the_same_transaction_suppresses_the_send(settings, recorded_workspace_email):
    from django.db import transaction

    settings.SITE_URL = "https://shifter.example.test"
    owner, workspace = _shared_workspace()

    with transaction.atomic():
        issued = services.issue_workspace_invitation(
            owner, workspace.uuid, "revoked@example.com", WorkspaceRole.MEMBER, audit=_audit(owner)
        )
        services.revoke_workspace_invitation(owner, workspace.uuid, issued.invitation_uuid, audit=_audit(owner))

    assert recorded_workspace_email.empty()
    assert WorkspaceInvitation.objects.get(public_id=issued.invitation_uuid).delivery_status == "pending"
