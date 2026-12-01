"""Operator-only, read-only Django admin served by the policy admin site (#3040)."""

from __future__ import annotations

import logging
from datetime import timedelta
from uuid import uuid4

import pytest
from django.contrib.admin import site as default_admin_site
from django.contrib.contenttypes.models import ContentType
from django.test import Client
from django.utils import timezone

from shared.authorization import AuthorizationDecision, DecisionKind
from tests.workspaces.test_account_policy_admin import Provider

pytestmark = pytest.mark.django_db

SITE_ACTION = "installation.inspect_operations"
OVERRIDE_SECRET = "Synthetic-override-secret-1"
SOLUTION_SECRET = "Synthetic-solution-secret-2"
CLAIM_SECRET = uuid4()


class ActionProvider(Provider):
    """Allow only the named actions, so admission depends on the exact action."""

    def __init__(self, actions: frozenset[str] | None = None, *, fail: bool = False):
        super().__init__()
        self.actions = actions
        self.fail = fail

    def check(self, request):
        if self.fail:
            raise RuntimeError("synthetic evaluator outage")
        self.requests.append(request)
        permitted = self.actions is None or request.action in self.actions
        kind = DecisionKind.ALLOWED if permitted else DecisionKind.DENIED
        return AuthorizationDecision(kind, "policy_allowed" if permitted else "policy_denied")


def _use(monkeypatch, provider: Provider) -> Provider:
    monkeypatch.setattr("shared.authorization.port._provider_factory", lambda: provider)
    return provider


@pytest.fixture
def operator_client(django_user_model):
    user = django_user_model.objects.create_user(username="operator@example.com", email="operator@example.com")
    client = Client()
    client.force_login(user, backend="config.auth.PlatformModelBackend")
    return client


@pytest.fixture
def ctf_records(django_user_model):
    from ctf.enums import ScheduledTaskType
    from ctf.models import CTFChallenge, CTFEvent, CTFScheduledTask, CTFTeam
    from tests.ctf.conftest import individual_event_scope

    owner = django_user_model.objects.create_user(username="event-owner@example.com", email="event-owner@example.com")
    event = CTFEvent.objects.create(
        name="Synthetic Event",
        description="Synthetic event for admin inspection",
        created_by=owner,
        **individual_event_scope(owner),
        event_start=timezone.now() + timedelta(days=1),
        event_end=timezone.now() + timedelta(days=1, hours=4),
        scenario_id="basic",
        participant_password_override=OVERRIDE_SECRET,
    )
    challenge = CTFChallenge.objects.create(
        event=event,
        name="Synthetic Challenge",
        description="Synthetic challenge description",
        category="web",
        points=100,
        solution=SOLUTION_SECRET,
    )
    team = CTFTeam.objects.create(event=event, name="Synthetic Team")
    task = CTFScheduledTask.objects.create(
        event=event, task_type=ScheduledTaskType.EVENT_START.value, scheduled_for=timezone.now()
    )
    CTFScheduledTask.objects.filter(pk=task.pk).update(claim_token=CLAIM_SECRET)
    return {"event": event, "challenge": challenge, "team": team, "task": task}


def _changelist(model) -> str:
    return f"/admin/{model._meta.app_label}/{model._meta.model_name}/"


def _change(obj) -> str:
    return f"{_changelist(type(obj))}{obj.pk}/change/"


def test_operator_opens_the_index_and_every_registered_list(monkeypatch, operator_client):
    from config.policy_admin_site import policy_admin_site

    _use(monkeypatch, ActionProvider())

    index = operator_client.get("/admin/")
    assert index.status_code == 200
    assert b"recent-actions-module" not in index.content
    for model in policy_admin_site._registry:
        assert operator_client.get(_changelist(model)).status_code == 200, model


def test_operational_engine_and_ctf_records_are_registered():
    from config.policy_admin_site import policy_admin_site

    registered = {f"{model._meta.app_label}.{model.__name__}" for model in policy_admin_site._registry}
    assert {
        "engine.Range",
        "engine.SubnetAllocation",
        "engine.CapacityDeclaration",
        "engine.CapacityAssessment",
        "engine.CapacityReservation",
        "engine.CapacityDraw",
        "ctf.CTFEvent",
        "ctf.CTFChallenge",
        "ctf.CTFBracket",
        "ctf.CTFTeam",
        "ctf.CTFScheduledTask",
    } <= registered
    assert "management.ActivityLog" not in registered


def test_default_admin_site_has_no_registrations():
    assert default_admin_site._registry == {}


def test_operator_detail_views_hide_secret_values(monkeypatch, operator_client, ctf_records):
    _use(monkeypatch, ActionProvider())

    for obj in ctf_records.values():
        for path in (_changelist(type(obj)), _change(obj)):
            response = operator_client.get(path)
            assert response.status_code == 200, path
            for secret in (OVERRIDE_SECRET, SOLUTION_SECRET, str(CLAIM_SECRET), ctf_records["team"].invite_code):
                assert secret.encode() not in response.content, (path, secret)


def test_hidden_field_lookups_are_rejected(monkeypatch, operator_client, ctf_records):
    _use(monkeypatch, ActionProvider())

    response = operator_client.get(_changelist(type(ctf_records["challenge"])), {"solution__startswith": "Synthetic"})

    assert response.status_code == 400


@pytest.mark.parametrize(
    "actions",
    [frozenset(), frozenset({"installation.manage_lease_policy", "installation.manage_principals"})],
    ids=["no-actions", "other-installation-actions"],
)
def test_signed_in_users_without_the_site_action_get_no_admin_page(monkeypatch, operator_client, actions):
    from engine.models import Range

    _use(monkeypatch, ActionProvider(actions))

    for path in ("/admin/", _changelist(Range), "/admin/management/userprofile/"):
        response = operator_client.get(path)
        assert response.status_code == 302, path
        assert response["Location"].startswith("/admin/login/"), path


def test_revoked_policy_takes_effect_on_the_next_request(monkeypatch, operator_client):
    provider = _use(monkeypatch, ActionProvider(frozenset({SITE_ACTION})))
    assert operator_client.get("/admin/").status_code == 200

    provider.actions = frozenset()

    assert operator_client.get("/admin/").status_code == 302


def test_evaluator_failure_denies_the_site(monkeypatch, operator_client, caplog):
    _use(monkeypatch, ActionProvider(fail=True))

    with caplog.at_level(logging.ERROR):
        response = operator_client.get("/admin/")

    assert response.status_code == 302
    assert "synthetic evaluator outage" not in response.content.decode()


def test_site_admission_checks_the_site_action_on_the_installation(monkeypatch, operator_client):
    provider = _use(monkeypatch, ActionProvider(frozenset({SITE_ACTION})))

    assert operator_client.get("/admin/").status_code == 200

    site_check = provider.requests[0]
    assert site_check.action == SITE_ACTION
    assert site_check.target.type == "installation"
    assert site_check.principal.kind == "human"


def test_operator_cannot_write_through_the_admin(monkeypatch, operator_client, ctf_records):
    from ctf.models import CTFEvent

    _use(monkeypatch, ActionProvider())
    event = ctf_records["event"]

    assert operator_client.get(f"{_changelist(CTFEvent)}add/").status_code == 403
    assert operator_client.post(_change(event), {"name": "Changed"}).status_code == 403
    assert operator_client.post(f"{_changelist(CTFEvent)}{event.pk}/delete/", {"post": "yes"}).status_code == 403
    event.refresh_from_db()
    assert event.name == "Synthetic Event"


def test_stock_admin_routes_that_bypass_inspection_are_closed(monkeypatch, operator_client, ctf_records):
    _use(monkeypatch, ActionProvider())
    event = ctf_records["event"]
    content_type = ContentType.objects.get_for_model(event)

    assert operator_client.get("/admin/password_change/").status_code == 403
    assert operator_client.get("/admin/password_change/done/").status_code == 403
    assert operator_client.get("/admin/autocomplete/").status_code == 404
    assert operator_client.get(f"/admin/r/{content_type.pk}/{event.pk}/").status_code == 404
    assert operator_client.get(f"{_change(event)[: -len('change/')]}history/").status_code == 403


def test_only_a_human_session_credential_opens_the_site(monkeypatch, django_user_model):
    from django.contrib.auth.models import AnonymousUser
    from django.test import RequestFactory

    from management.models import Principal
    from shared.admin_policy import PolicyAdminSite
    from shared.authorization import ACTION_CATALOG, CredentialCeiling, TargetRef
    from shared.credentials import CredentialContext
    from shared.identity_scope import PrincipalRef

    _use(monkeypatch, ActionProvider())
    human = Principal.objects.get(user=django_user_model.objects.create_user(username="kind-gate@example.com"))
    service = Principal.objects.create(uuid=uuid4(), kind="service", name="Synthetic service")
    every_action = CredentialCeiling(frozenset(action.code for action in ACTION_CATALOG))
    event_uuid = uuid4()
    session = CredentialContext(PrincipalRef(human.uuid, "human"), "session", uuid4(), every_action, frozenset())
    temporary = CredentialContext(
        PrincipalRef(human.uuid, "human"),
        "temporary",
        uuid4(),
        CredentialCeiling(frozenset({"event.read"}), TargetRef("event", event_uuid)),
        frozenset(),
        event_uuid,
    )
    bearer = CredentialContext(PrincipalRef(service.uuid, "service"), "service", uuid4(), every_action, frozenset())

    def admitted(credential: CredentialContext) -> bool:
        request = RequestFactory().get("/admin/")
        request.user = AnonymousUser()
        request.credential_context = credential
        return PolicyAdminSite().has_permission(request)

    # The same live principals resolve, so only the credential kind can deny them.
    assert admitted(session)
    assert not admitted(temporary)
    assert not admitted(bearer)


def test_an_audit_read_grant_alone_does_not_open_the_site(monkeypatch, operator_client):
    from engine.models import Range

    _use(monkeypatch, ActionProvider(frozenset({"installation.read_audit"})))

    for path in ("/admin/", _changelist(Range)):
        assert operator_client.get(path).status_code == 302, path


def test_the_site_action_is_administrator_only_in_the_catalog():
    from shared.authorization import action_definition

    definition = action_definition(SITE_ACTION)
    assert definition.target_type == "installation"
    assert definition.requires_administrator
    assert not definition.delegable


def test_each_request_decides_the_site_action_once(monkeypatch, operator_client):
    provider = _use(monkeypatch, ActionProvider(frozenset({SITE_ACTION})))

    assert operator_client.get("/admin/").status_code == 200
    assert operator_client.get("/admin/").status_code == 200

    assert [request.action for request in provider.requests].count(SITE_ACTION) == 2


@pytest.mark.parametrize(
    ("actions", "expected"),
    [(frozenset({SITE_ACTION}), True), (frozenset({"installation.read_audit"}), False)],
)
def test_bootstrap_reports_the_site_action(monkeypatch, operator_client, actions, expected):
    _use(monkeypatch, ActionProvider(actions))

    permissions = operator_client.get("/api/v1/bootstrap/").json()["permissions"]

    assert permissions["can_inspect_operations"] is expected
