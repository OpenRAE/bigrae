"""Administer usage API: authorized per-user totals over a selected period (#325)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from rest_framework.test import APIRequestFactory, force_authenticate

from engine.models import UsageInterval
from management.models import Principal
from shared.audit import AuditAction
from shared.authorization import (
    AuthorizationDecision,
    AuthorizationProviderBindingError,
    CredentialCeiling,
    DecisionKind,
)
from shared.credentials import CredentialContext
from shared.identity_scope import PrincipalRef
from shared.models import AuditLog

pytestmark = pytest.mark.django_db

T0 = datetime(2026, 11, 1, tzinfo=UTC)
_PATH = "/api/v1/administer/usage/"


class _Provider:
    def __init__(self, decision=DecisionKind.ALLOWED):
        self.decision = decision
        self.requests = []

    def check(self, request):
        self.requests.append(request)
        reason = "policy_allowed" if self.decision == DecisionKind.ALLOWED else "policy_denied"
        return AuthorizationDecision(self.decision, reason)


def _actor(actions=frozenset({"installation.read_usage"})) -> CredentialContext:
    principal = Principal.objects.create(kind="service", name="Usage reader")
    return CredentialContext(
        PrincipalRef(principal.uuid, "service"), "service", uuid4(), CredentialCeiling(actions), frozenset()
    )


def _get(monkeypatch, query: dict, *, provider=None, actor=None):
    from config.api_usage import UsageReportView

    actor = actor or _actor()
    monkeypatch.setattr("config.api_usage.configured_authorization_provider", lambda: provider or _Provider())
    request = APIRequestFactory().get(_PATH, query)
    request.credential_context = actor
    force_authenticate(request, token=actor)
    return UsageReportView.as_view()(request)


def _query(start=T0, end=T0 + timedelta(days=1)) -> dict:
    return {"start": start.isoformat(), "end": end.isoformat()}


def test_an_authorized_reader_gets_per_user_totals(monkeypatch):
    owner = uuid4()
    UsageInterval.objects.create(
        meter="compute",
        resource_uuid=uuid4(),
        quantity=2,
        owner_principal_uuid=owner,
        user_id=9,
        started_at=T0,
        ended_at=T0 + timedelta(hours=3),
    )
    UsageInterval.objects.create(
        meter="storage",
        resource_uuid=uuid4(),
        quantity=None,
        owner_principal_uuid=owner,
        user_id=9,
        started_at=T0,
        ended_at=T0 + timedelta(hours=1),
    )

    response = _get(monkeypatch, _query())

    assert response.status_code == 200
    body = response.data
    assert body["start"] == "2026-11-01T00:00:00Z"
    assert body["cutoff"] == "2026-11-02T00:00:00Z"
    assert body["metering_started_at"] is not None
    assert body["count"] == 1
    [row] = body["results"]
    assert row == {
        "owner_principal_uuid": str(owner),
        "user_id": 9,
        "compute_instance_seconds": 2 * 3 * 3600,
        "compute_unknown_seconds": 0,
        "storage_gb_seconds": 0,
        "storage_unknown_seconds": 3600,
        "ngfw_seconds": 0,
    }


def test_results_are_paginated(monkeypatch):
    for _ in range(51):
        UsageInterval.objects.create(
            meter="ngfw",
            resource_uuid=uuid4(),
            quantity=1,
            owner_principal_uuid=uuid4(),
            started_at=T0,
            ended_at=T0 + timedelta(hours=1),
        )

    first = _get(monkeypatch, _query())
    second = _get(monkeypatch, {**_query(), "page": "2"})

    assert (first.data["count"], len(first.data["results"]), first.data["next"] is not None) == (51, 50, True)
    assert len(second.data["results"]) == 1


@pytest.mark.parametrize(
    "query",
    [
        {},
        {"start": T0.isoformat()},
        _query(start=T0, end=T0),
        _query(start=T0 + timedelta(hours=1), end=T0),
        _query(start=T0, end=T0 + timedelta(days=367)),
        {"start": "2026-11-01T00:00:00", "end": "2026-11-02T00:00:00"},
        {**_query(), "owner": "x"},
        {"start": [T0.isoformat(), (T0 + timedelta(hours=1)).isoformat()], "end": (T0 + timedelta(days=1)).isoformat()},
        {"start": "yesterday", "end": T0.isoformat()},
    ],
)
def test_invalid_queries_are_refused_with_the_shared_envelope(monkeypatch, query):
    response = _get(monkeypatch, query)

    assert response.status_code == 400
    assert set(response.data) == {"error"}


def test_a_customer_credential_is_denied_and_the_denial_is_audited(monkeypatch):
    actor = _actor(frozenset({"account.read"}))

    response = _get(monkeypatch, _query(), provider=_Provider(DecisionKind.DENIED), actor=actor)

    assert response.status_code == 403
    assert AuditLog.objects.filter(action=AuditAction.ACCESS_DENIED, actor_principal_uuid=actor.principal.uuid).exists()


def test_provider_unavailability_fails_closed_without_detail(monkeypatch):
    from config.api_usage import UsageReportView

    actor = _actor()

    def unavailable():
        raise AuthorizationProviderBindingError("private provider detail")

    monkeypatch.setattr("config.api_usage.configured_authorization_provider", unavailable)
    request = APIRequestFactory().get(_PATH, _query())
    request.credential_context = actor
    force_authenticate(request, token=actor)

    response = UsageReportView.as_view()(request)

    assert response.status_code == 503
    assert "private provider detail" not in str(response.data)


@pytest.mark.parametrize(
    ("actions", "expected"),
    [(("installation.read_usage",), True), (("installation.read_audit",), False)],
)
def test_bootstrap_navigation_hint_follows_the_read_usage_action(monkeypatch, actions, expected):
    from types import SimpleNamespace

    from config import api_bootstrap

    actor = _actor()
    context = SimpleNamespace(
        installation_actions=actions,
        organization_actions=(),
        individual_account=None,
        accounts=SimpleNamespace(count=0),
        has_descendant_scopes=False,
    )
    monkeypatch.setattr(api_bootstrap, "authenticated_credential", lambda _request: actor)
    monkeypatch.setattr(api_bootstrap, "configured_authorization_provider", lambda: _Provider())
    monkeypatch.setattr(api_bootstrap, "admin_principal_context", lambda *_args, **_kwargs: context)

    assert api_bootstrap._policy_permissions(object())["can_read_usage"] is expected
