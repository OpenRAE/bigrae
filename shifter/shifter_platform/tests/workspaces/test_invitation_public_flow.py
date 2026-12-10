"""Public fragment exchange and authenticated invitation handoff tests (#1942)."""

from __future__ import annotations

import json
from datetime import timedelta
from uuid import uuid4

import pytest
from django.contrib.auth import SESSION_KEY
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.core.cache import cache
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from config.workspace_invitation_auth import (
    attach_fresh_verified_identity,
    consume_staged_workspace_invitation,
)
from management import services as identities
from management.models import Principal
from shared.verified_identity import VerifiedIdentity
from shared.workspace_invitation_handoff import (
    INVITATION_OUTCOME_SESSION_KEY,
    POST_LOGIN_CONTINUATION_SESSION_KEY,
    STAGED_INVITATION_SESSION_KEY,
)
from tests.workspaces.test_account_policy_admin import Provider
from workspaces import services
from workspaces.models import Workspace, WorkspaceInvitation, WorkspaceMembership
from workspaces.roles import WorkspaceRole
from workspaces.services._invitations import _token

pytestmark = pytest.mark.django_db


def _invitation(workspace, email, **creator):
    invitation = WorkspaceInvitation.objects.create(
        workspace=workspace,
        email=email,
        expires_at=timezone.now() + timedelta(seconds=services.WORKSPACE_INVITATION_TOKEN_MAX_AGE_SECONDS),
        **creator,
    )
    return _token(invitation)


def _setup(django_user_model, settings):
    """Return an invitee, workspace, and token for an invitation that policy administration issued."""
    settings.SITE_URL = "https://shifter.example.test"
    invitee = django_user_model.objects.create_user(
        username="public-flow-invitee@example.com",
        email="public-flow-invitee@example.com",
    )
    account = services.create_account(kind="team", name="Public Flow Customer")
    workspace = Workspace.objects.get(organization__account_id=account.id, is_default=True)
    issuer = Principal.objects.create(uuid=uuid4(), kind="service", name="Invitation administrator")
    return invitee, workspace, _invitation(workspace, invitee.email, role="", created_by_principal_uuid=issuer.uuid)


def _fresh_identity(invitee):
    identity = VerifiedIdentity(
        issuer="https://issuer.example.test",
        subject="public-flow-subject",
        email=invitee.email,
        email_verified=True,
        source="test",
    )
    identities.bind_principal_provider_identity(
        identities.principal_for_user(invitee), identity.issuer, identity.subject
    )
    return identity


def _staged_request(invitee, token):
    claim = services.stage_workspace_invitation_token(token)
    request = _request_with_session()
    request.user = invitee
    request.session[STAGED_INVITATION_SESSION_KEY] = {
        "invitation_uuid": str(claim.invitation_uuid),
        "generation": str(claim.generation),
    }
    return request


def _request_with_session():
    request = RequestFactory().get(reverse("workspace_invitation_accept"))
    SessionMiddleware(lambda value: value).process_request(request)
    request.session.save()
    request.user = AnonymousUser()
    return request


def test_landing_serves_external_exchange_script_with_private_headers():
    response = Client().get(reverse("workspace_invitation_accept"))

    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert b"workspace_invitation_accept.js" in response.content


def test_stage_requires_csrf_and_stores_no_raw_token(django_user_model, settings):
    cache.clear()
    _invitee, _workspace, token = _setup(django_user_model, settings)
    client = Client(enforce_csrf_checks=True)

    denied = client.post(
        reverse("workspace_invitation_stage"),
        json.dumps({"token": token}),
        content_type="application/json",
    )
    client.get(reverse("workspace_invitation_accept"))
    csrf = client.cookies["csrftoken"].value
    accepted = client.post(
        reverse("workspace_invitation_stage"),
        json.dumps({"token": token}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
    )

    assert denied.status_code == 403
    assert accepted.status_code == 200
    assert accepted.json() == {"redirect_url": reverse("platform_login")}
    staged = client.session[STAGED_INVITATION_SESSION_KEY]
    assert set(staged) == {"invitation_uuid", "generation"}
    assert token not in json.dumps(dict(client.session))
    assert "no-store" in accepted.headers["Cache-Control"]
    assert accepted.headers["Referrer-Policy"] == "no-referrer"


def test_authenticated_landing_forces_fresh_login_while_preserving_staged_claim(django_user_model, settings):
    settings.AUTH_PROVIDER = "oidc"
    invitee, _workspace, token = _setup(django_user_model, settings)
    client = Client()
    client.force_login(invitee)
    client.get(reverse("workspace_invitation_accept"))
    staged_response = client.post(
        reverse("workspace_invitation_stage"),
        json.dumps({"token": token}),
        content_type="application/json",
    )
    staged = client.session[STAGED_INVITATION_SESSION_KEY]

    response = client.get(reverse("platform_login"))

    assert staged_response.status_code == 200
    assert response.status_code == 302
    assert response.url == reverse("oidc_authentication_init")
    assert SESSION_KEY not in client.session
    assert client.session[STAGED_INVITATION_SESSION_KEY] == staged


def test_dashboard_consumes_login_signal_continuation_once(django_user_model, settings):
    invitee, _workspace, token = _setup(django_user_model, settings)
    claim = services.stage_workspace_invitation_token(token)
    client = Client()
    session = client.session
    session[STAGED_INVITATION_SESSION_KEY] = {
        "invitation_uuid": str(claim.invitation_uuid),
        "generation": str(claim.generation),
    }
    session.save()

    client.force_login(invitee)
    assert client.session[POST_LOGIN_CONTINUATION_SESSION_KEY] == reverse("workspace_invitation_accept")

    response = client.get(reverse("dashboard_router"))

    assert response.status_code == 302
    assert response.url == reverse("workspace_invitation_accept")
    assert POST_LOGIN_CONTINUATION_SESSION_KEY not in client.session


def test_login_handoff_requires_fresh_identity_then_accepts_once(django_user_model, settings, monkeypatch):
    monkeypatch.setattr("shared.authorization.configured_authorization_provider", Provider)
    invitee, workspace, token = _setup(django_user_model, settings)
    request = _staged_request(invitee, token)
    attach_fresh_verified_identity(request, _fresh_identity(invitee))

    consume_staged_workspace_invitation(object(), request, invitee)

    principal = identities.principal_for_user(invitee)
    assert WorkspaceMembership.objects.filter(workspace=workspace, principal_uuid=principal.uuid).count() == 1
    assert request.session[INVITATION_OUTCOME_SESSION_KEY]["status"] == "accepted"
    assert request.session[POST_LOGIN_CONTINUATION_SESSION_KEY] == reverse("workspace_invitation_accept")
    assert STAGED_INVITATION_SESSION_KEY not in request.session


def test_login_handoff_refuses_a_role_bearing_invitation_from_before_cutover(django_user_model, settings, monkeypatch):
    monkeypatch.setattr("shared.authorization.configured_authorization_provider", Provider)
    invitee, workspace, _token_value = _setup(django_user_model, settings)
    creator = django_user_model.objects.create_user(username="pre-cutover-creator@example.com")
    WorkspaceInvitation.objects.filter(workspace=workspace).update(revoked_at=timezone.now())
    token = _invitation(workspace, invitee.email, role=WorkspaceRole.MEMBER, created_by=creator)
    with pytest.raises(services.WorkspaceInvitationError, match="Invitation is invalid"):
        services.stage_workspace_invitation_token(token)

    invitation = WorkspaceInvitation.objects.get(workspace=workspace, created_by=creator)
    request = _request_with_session()
    request.user = invitee
    request.session[STAGED_INVITATION_SESSION_KEY] = {
        "invitation_uuid": str(invitation.public_id),
        "generation": str(invitation.generation),
    }
    attach_fresh_verified_identity(request, _fresh_identity(invitee))

    consume_staged_workspace_invitation(object(), request, invitee)

    assert not WorkspaceMembership.objects.filter(workspace=workspace).exists()
    assert request.session[INVITATION_OUTCOME_SESSION_KEY] == {"status": "failed", "code": "invitation_invalid"}


def test_public_staging_rejects_an_archived_workspace(django_user_model, settings):
    _, workspace, token = _setup(django_user_model, settings)
    workspace.archived_at = timezone.now()
    workspace.save(update_fields=["archived_at"])
    with pytest.raises(services.WorkspaceInvitationError, match="Invitation is invalid"):
        services.stage_workspace_invitation_token(token)


def test_login_handoff_without_fresh_provider_evidence_fails_closed(django_user_model, settings):
    invitee, workspace, token = _setup(django_user_model, settings)
    request = _staged_request(invitee, token)

    consume_staged_workspace_invitation(object(), request, invitee)

    assert not WorkspaceMembership.objects.filter(workspace=workspace).exists()
    assert request.session[INVITATION_OUTCOME_SESSION_KEY] == {
        "status": "failed",
        "code": "invitation_invalid",
    }
