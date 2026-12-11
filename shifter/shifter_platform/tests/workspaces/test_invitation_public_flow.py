"""Public fragment exchange and authenticated invitation handoff tests (#1942)."""

from __future__ import annotations

import json
import re
from datetime import timedelta
from urllib.parse import unquote

import pytest
from django.contrib.auth import SESSION_KEY, login
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.core.cache import caches
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from config.logging import ECSFormatter
from config.workspace_invitation_auth import attach_fresh_verified_identity
from management import services as identities
from shared.audit import AuditAction, AuditEntityType
from shared.models import AuditLog
from shared.verified_identity import VerifiedIdentity
from shared.workspace_invitation_handoff import (
    INVITATION_OUTCOME_SESSION_KEY,
    POST_LOGIN_CONTINUATION_SESSION_KEY,
    STAGED_INVITATION_SESSION_KEY,
)
from tests.workspaces.policy_support import Provider, policy_actor
from workspaces import services
from workspaces.models import Workspace, WorkspaceInvitation, WorkspaceMembership
from workspaces.roles import WorkspaceRole
from workspaces.services._invitations import _token

pytestmark = pytest.mark.django_db
_TOKEN_RE = re.compile(r"#token=([^\s<\"']+)")


@pytest.fixture
def issued_invitation(django_user_model, settings, recorded_workspace_email, django_capture_on_commit_callbacks):
    """Deliver a real signed invitation within the test's rollback isolation."""
    settings.SITE_URL = "https://shifter.example.test"
    actor = policy_actor("service", actions=frozenset({"workspace.manage_invitations"}))
    invitee = django_user_model.objects.create_user(
        username="public-flow-invitee@example.com",
        email="public-flow-invitee@example.com",
    )
    principal = identities.principal_for_user(invitee)
    identities.bind_principal_provider_identity(principal, "https://issuer.example.test", "public-flow-subject")
    account = services.create_account(kind="team", name="Public Flow Lab")
    workspace = Workspace.objects.get(organization__account_id=account.id)
    with django_capture_on_commit_callbacks(execute=True):
        services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, invitee.email)
    message = recorded_workspace_email.get(timeout=2)
    match = _TOKEN_RE.search(message.body)
    assert match
    return invitee, workspace, unquote(match.group(1))


def _request_with_session():
    request = RequestFactory().get(reverse("workspace_invitation_accept"))
    SessionMiddleware(lambda value: value).process_request(request)
    request.session.save()
    request.user = AnonymousUser()
    return request


@pytest.mark.parametrize("prior_outcome", [False, True])
def test_landing_serves_external_exchange_script_with_private_headers(prior_outcome):
    client = Client()
    if prior_outcome:
        session = client.session
        session[INVITATION_OUTCOME_SESSION_KEY] = {"status": "accepted"}
        session.save()
        assert client.head(reverse("workspace_invitation_accept")).status_code == 200
        assert client.session[INVITATION_OUTCOME_SESSION_KEY] == {"status": "accepted"}
    response = client.get(reverse("workspace_invitation_accept"))

    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert b"workspace_invitation_accept.js" in response.content
    assert (b'data-has-outcome="true"' in response.content) is prior_outcome


def test_stage_requires_csrf_and_stores_no_raw_token(issued_invitation):
    caches["launch_rate_limit"].clear()
    _invitee, _workspace, token = issued_invitation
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


def test_staging_throttles_with_the_shared_admission_cache(monkeypatch):
    def consume(cache, key, window):
        assert cache is caches["launch_rate_limit"]
        assert key.startswith("workspace-invitation-stage:")
        assert window == 3600
        return 13

    monkeypatch.setattr("workspaces.public_views.consume_fixed_window", consume)
    response = Client().post(reverse("workspace_invitation_stage"), {}, content_type="application/json")
    assert response.status_code == 429
    assert response["Retry-After"] == "3600"


def test_authenticated_landing_forces_fresh_login_while_preserving_staged_claim(issued_invitation, settings):
    settings.AUTH_PROVIDER = "oidc"
    invitee, _workspace, token = issued_invitation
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


def test_authenticated_login_does_not_preserve_a_malformed_staged_claim(django_user_model, settings):
    settings.AUTH_PROVIDER = "oidc"
    user = django_user_model.objects.create_user(username="invalid-staged-invitation")
    client = Client()
    client.force_login(user)
    session = client.session
    session[STAGED_INVITATION_SESSION_KEY] = {"invitation_uuid": "invalid", "generation": "invalid"}
    session.save()

    response = client.get(reverse("platform_login"))

    assert response.status_code == 302
    assert response.url == reverse("dashboard_router")
    assert client.session[SESSION_KEY] == str(user.pk)


def test_dashboard_consumes_login_signal_continuation_once(issued_invitation):
    invitee, _workspace, token = issued_invitation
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
    assert client.head(reverse("dashboard_router")).url == reverse("workspace_invitation_accept")
    assert client.session[POST_LOGIN_CONTINUATION_SESSION_KEY] == reverse("workspace_invitation_accept")

    response = client.get(reverse("dashboard_router"))

    assert response.status_code == 302
    assert response.url == reverse("workspace_invitation_accept")
    assert POST_LOGIN_CONTINUATION_SESSION_KEY not in client.session


def _login(request, invitee):
    login(request, invitee, backend="django.contrib.auth.backends.ModelBackend")


def _attach_identity(request, invitee, *, subject="public-flow-subject"):
    attach_fresh_verified_identity(
        request,
        VerifiedIdentity("https://issuer.example.test", subject, invitee.email, True),
    )


def test_login_signal_accepts_through_startup_binding(issued_invitation, monkeypatch):
    invitee, workspace, token = issued_invitation
    claim = services.stage_workspace_invitation_token(token)
    request = _request_with_session()
    request.request_id = "invitation-login-audit"
    request.META["REMOTE_ADDR"] = "203.0.113.8"
    request.META["HTTP_USER_AGENT"] = "invitation-test-browser"
    request.user = invitee
    request.session[STAGED_INVITATION_SESSION_KEY] = {
        "invitation_uuid": str(claim.invitation_uuid),
        "generation": str(claim.generation),
    }
    provider = Provider(allowed_targets=frozenset({workspace.uuid}))
    monkeypatch.setattr("shared.authorization.port._provider_factory", lambda: provider)
    _attach_identity(request, invitee)

    _login(request, invitee)

    principal = identities.principal_for_user(invitee)
    membership = WorkspaceMembership.objects.get(workspace=workspace, principal_uuid=principal.uuid)
    assert membership.user_id is None and membership.role == ""
    assert len(provider.requests) == 1
    assert provider.requests[0].target.uuid == workspace.uuid
    assert request.session[INVITATION_OUTCOME_SESSION_KEY] == {
        "status": "accepted",
        "workspace_uuid": str(workspace.uuid),
    }
    assert request.session[POST_LOGIN_CONTINUATION_SESSION_KEY] == reverse("workspace_invitation_accept")
    assert STAGED_INVITATION_SESSION_KEY not in request.session

    replay_request = _request_with_session()
    replay_request.session[STAGED_INVITATION_SESSION_KEY] = {
        "invitation_uuid": str(claim.invitation_uuid),
        "generation": str(claim.generation),
    }
    _attach_identity(replay_request, invitee)
    _login(replay_request, invitee)

    _assert_failed_login(replay_request, invitee)
    assert list(WorkspaceMembership.objects.filter(workspace=workspace)) == [membership]
    invitation = WorkspaceInvitation.objects.get(public_id=claim.invitation_uuid)
    assert invitation.accepted_at is not None
    assert invitation.accepted_by_principal_uuid == principal.uuid
    records = AuditLog.objects.filter(request_id="invitation-login-audit")
    assert set(records.values_list("entity_type", "entity_id", "action")) == {
        (AuditEntityType.WORKSPACE, workspace.pk, AuditAction.CREATE),
        (AuditEntityType.WORKSPACE_INVITATION, invitation.pk, AuditAction.CLOSE),
    }
    assert set(records.values_list("actor_type", "actor_id", "actor_principal_uuid", "source_ip", "user_agent")) == {
        ("principal", None, principal.uuid, "203.0.113.8", "invitation-test-browser"),
    }


@pytest.mark.parametrize(
    ("subject", "inviter_allowed"),
    [
        pytest.param("unbound-subject", True, id="unbound-subject"),
        pytest.param("public-flow-subject", False, id="inviter-permission-denied"),
    ],
)
def test_login_signal_rejects_ineligible_policy_acceptance(issued_invitation, monkeypatch, subject, inviter_allowed):
    invitee, workspace, token = issued_invitation
    claim = services.stage_workspace_invitation_token(token)
    request = _request_with_session()
    request.session[STAGED_INVITATION_SESSION_KEY] = {
        "invitation_uuid": str(claim.invitation_uuid),
        "generation": str(claim.generation),
    }
    provider = Provider(allowed=inviter_allowed)
    monkeypatch.setattr("shared.authorization.port._provider_factory", lambda: provider)
    _attach_identity(request, invitee, subject=subject)

    _login(request, invitee)

    _assert_failed_login(request, invitee)
    invitation = WorkspaceInvitation.objects.get(public_id=claim.invitation_uuid)
    assert invitation.accepted_at is None
    assert invitation.accepted_by_principal_uuid is None
    assert not WorkspaceMembership.objects.filter(workspace=workspace).exists()


def test_login_handoff_without_fresh_provider_evidence_fails_closed(issued_invitation):
    invitee, workspace, token = issued_invitation
    claim = services.stage_workspace_invitation_token(token)
    request = _request_with_session()
    request.user = invitee
    request.session[STAGED_INVITATION_SESSION_KEY] = {
        "invitation_uuid": str(claim.invitation_uuid),
        "generation": str(claim.generation),
    }

    _login(request, invitee)

    assert not WorkspaceMembership.objects.filter(workspace=workspace).exists()
    assert request.session[INVITATION_OUTCOME_SESSION_KEY] == {
        "status": "failed",
        "code": "invitation_invalid",
    }


@pytest.mark.parametrize("field", ["invitation_uuid", "generation"])
@pytest.mark.parametrize("bad_value", [123, ["wrong-type"]])
def test_login_signal_ignores_malformed_session_uuid(django_user_model, field, bad_value):
    invitee = django_user_model.objects.create_user(username="malformed-claim", email="malformed@example.test")
    request = _request_with_session()
    request.session[STAGED_INVITATION_SESSION_KEY] = {
        "invitation_uuid": "6727eb8e-7f6d-4c54-95a8-af8e816b0994",
        "generation": "106227c5-9d6d-422f-8f72-25c802b903fe",
        field: bad_value,
    }
    _attach_identity(request, invitee)

    _login(request, invitee)

    _assert_failed_login(request, invitee)


def test_login_signal_rejects_null_staged_claim(django_user_model):
    invitee = django_user_model.objects.create_user(username="null-claim", email="null-claim@example.test")
    request = _request_with_session()
    request.session[STAGED_INVITATION_SESSION_KEY] = None
    _attach_identity(request, invitee)

    _login(request, invitee)

    _assert_failed_login(request, invitee)


def test_login_signal_without_staged_claim_has_no_invitation_outcome(django_user_model):
    user = django_user_model.objects.create_user(username="ordinary-login", email="ordinary@example.test")
    request = _request_with_session()
    _attach_identity(request, user)

    _login(request, user)

    assert request.session[SESSION_KEY] == str(user.pk)
    assert INVITATION_OUTCOME_SESSION_KEY not in request.session
    assert POST_LOGIN_CONTINUATION_SESSION_KEY not in request.session


@pytest.mark.parametrize("boundary", ["staging", "login"])
def test_legacy_token_and_previous_claim_are_ineligible(issued_invitation, monkeypatch, boundary):
    invitee, workspace, _ = issued_invitation
    legacy_workspace = Workspace.objects.create(organization=workspace.organization, name="Legacy workspace")
    legacy = WorkspaceInvitation.objects.create(
        workspace=legacy_workspace,
        email=invitee.email,
        role=WorkspaceRole.MEMBER,
        created_by=invitee,
        expires_at=timezone.now() + timedelta(days=1),
    )
    monkeypatch.setattr("shared.authorization.port._provider_factory", Provider)
    if boundary == "staging":
        with pytest.raises(services.WorkspaceInvitationError) as caught:
            services.stage_workspace_invitation_token(_token(legacy))
        assert caught.value.code == "invitation_invalid"
        return

    request = _request_with_session()
    request.session[STAGED_INVITATION_SESSION_KEY] = {
        "invitation_uuid": str(legacy.public_id),
        "generation": str(legacy.generation),
    }
    _attach_identity(request, invitee)
    _login(request, invitee)

    _assert_failed_login(request, invitee)
    legacy.refresh_from_db()
    assert legacy.accepted_at is None
    assert not WorkspaceMembership.objects.filter(workspace=legacy_workspace).exists()


def _assert_failed_login(request, invitee):
    assert request.session[SESSION_KEY] == str(invitee.pk)
    assert STAGED_INVITATION_SESSION_KEY not in request.session
    assert request.session.get(INVITATION_OUTCOME_SESSION_KEY) == {"status": "failed", "code": "invitation_invalid"}
    assert request.session[POST_LOGIN_CONTINUATION_SESSION_KEY] == reverse("workspace_invitation_accept")


def test_login_signal_logs_unexpected_provider_failure_without_details(issued_invitation, monkeypatch, caplog):
    invitee, workspace, token = issued_invitation
    claim = services.stage_workspace_invitation_token(token)
    request = _request_with_session()
    request.request_id = "failed-provider-request"
    request.session[STAGED_INVITATION_SESSION_KEY] = {
        "invitation_uuid": str(claim.invitation_uuid),
        "generation": str(claim.generation),
    }
    _attach_identity(request, invitee)

    sensitive_detail = "synthetic-provider-diagnostic"

    def unavailable_provider():
        raise RuntimeError(sensitive_detail)

    monkeypatch.setattr("shared.authorization.port._provider_factory", unavailable_provider)

    _login(request, invitee)

    _assert_failed_login(request, invitee)
    (record,) = [record for record in caplog.records if record.name == "config.workspace_invitation_auth"]
    formatted = ECSFormatter().format(record)
    entry = json.loads(formatted)
    assert entry["message"] == f"Workspace invitation acceptance failed request_id={request.request_id}"
    assert "error.stack_trace" not in entry
    assert sensitive_detail not in formatted
    assert token not in formatted
    assert invitee.email not in formatted
    assert not WorkspaceMembership.objects.filter(workspace=workspace).exists()
