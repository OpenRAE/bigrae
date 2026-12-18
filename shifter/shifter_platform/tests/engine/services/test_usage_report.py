"""Per-owner usage totals over a selected period (#325).

The report authorizes ``installation.read_usage`` on every call, clips each
interval to the period in SQL, and keeps unknown quantities apart from zero.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model

from engine.models import UsageInterval
from engine.services import UsagePeriodError, UsageReadDenied, usage_report
from management.models import Principal
from shared.authorization import (
    AuthorizationDecision,
    AuthorizationProviderError,
    CredentialCeiling,
    DecisionKind,
    TargetRef,
)
from shared.credentials import CredentialContext
from shared.identity_scope import PrincipalRef

pytestmark = pytest.mark.django_db


def credential_context(kind: str = "session") -> CredentialContext:
    user = get_user_model().objects.create_user(username=f"usage-{uuid4()}")
    principal = Principal.objects.get(user=user)
    event = uuid4() if kind == "temporary" else None
    # A temporary participant credential is confined to its own event.
    ceiling = (
        CredentialCeiling(frozenset({"event.read"}), TargetRef("event", event))
        if event
        else CredentialCeiling(frozenset({"installation.read_usage"}))
    )
    return CredentialContext(PrincipalRef(principal.uuid, "human"), kind, uuid4(), ceiling, frozenset(), event)


T0 = datetime(2026, 11, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)


class _Provider:
    def __init__(self, allowed: bool = True, error: Exception | None = None):
        self.allowed = allowed
        self.error = error
        self.requests = []

    def check(self, request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        if self.allowed:
            return AuthorizationDecision(DecisionKind.ALLOWED, "policy_allowed")
        return AuthorizationDecision(DecisionKind.DENIED, "policy_denied")


def _interval(owner, meter, quantity, start, end=None, user_id=None):
    return UsageInterval.objects.create(
        meter=meter,
        resource_uuid=uuid4(),
        quantity=quantity,
        owner_principal_uuid=owner,
        user_id=user_id,
        started_at=start,
        ended_at=end,
    )


def _report(provider=None, *, start=T0, end=T0 + 24 * HOUR, now=T0 + 48 * HOUR, actor=None):
    return usage_report(actor or credential_context(), provider or _Provider(), start=start, end=end, now=now)


class TestTotals:
    def test_intervals_are_clipped_to_the_period_and_multiplied_by_quantity(self):
        owner = uuid4()
        _interval(owner, "compute", 3, T0 - 2 * HOUR, T0 + 2 * HOUR)  # 2h inside
        _interval(owner, "storage", 50, T0 + 23 * HOUR, T0 + 30 * HOUR)  # 1h inside
        _interval(owner, "ngfw", 1, T0 + HOUR, T0 + 4 * HOUR)  # 3h inside

        [row] = _report().rows

        assert row.owner_principal_uuid == owner
        assert row.compute_instance_seconds == 3 * 2 * 3600
        assert row.storage_gb_seconds == 50 * 3600
        assert row.ngfw_seconds == 3 * 3600

    def test_open_intervals_end_at_the_report_cutoff(self):
        owner = uuid4()
        _interval(owner, "compute", 2, T0 + HOUR)

        report = _report(now=T0 + 5 * HOUR)

        assert report.cutoff == T0 + 5 * HOUR
        assert report.rows[0].compute_instance_seconds == 2 * 4 * 3600

    def test_unknown_quantities_are_reported_apart_from_zero(self):
        owner = uuid4()
        _interval(owner, "compute", None, T0, T0 + HOUR)
        _interval(owner, "storage", None, T0, T0 + 2 * HOUR)

        [row] = _report().rows

        assert (row.compute_instance_seconds, row.compute_unknown_seconds) == (0, 3600)
        assert (row.storage_gb_seconds, row.storage_unknown_seconds) == (0, 2 * 3600)

    def test_adjacent_intervals_are_not_double_counted(self):
        owner = uuid4()
        _interval(owner, "compute", 1, T0, T0 + HOUR)
        _interval(owner, "compute", 1, T0 + HOUR, T0 + 2 * HOUR)

        assert _report().rows[0].compute_instance_seconds == 2 * 3600

    def test_usage_outside_the_period_is_excluded(self):
        _interval(uuid4(), "compute", 1, T0 - 2 * HOUR, T0)
        _interval(uuid4(), "compute", 1, T0 + 24 * HOUR, T0 + 25 * HOUR)

        assert _report().rows == ()

    def test_rows_are_grouped_by_owner(self):
        first, second = uuid4(), uuid4()
        _interval(first, "compute", 1, T0, T0 + HOUR)
        _interval(second, "compute", 1, T0, T0 + 2 * HOUR)
        _interval(None, "compute", 1, T0, T0 + HOUR, user_id=42)

        rows = {(row.owner_principal_uuid, row.user_id): row.compute_instance_seconds for row in _report().rows}

        assert rows == {(first, None): 3600, (second, None): 7200, (None, 42): 3600}

    def test_the_report_states_when_metering_started(self):
        report = _report()

        assert report.metering_started_at is not None
        assert report.metering_started_at.tzinfo is not None


class TestPeriod:
    @pytest.mark.parametrize(
        ("start", "end"),
        [
            (T0, T0),
            (T0 + HOUR, T0),
            (T0, T0 + timedelta(days=367)),
            (T0.replace(tzinfo=None), T0 + HOUR),
        ],
    )
    def test_invalid_periods_are_refused(self, start, end):
        with pytest.raises(UsagePeriodError):
            _report(start=start, end=end)

    def test_a_future_period_end_is_cut_off_at_now(self):
        report = _report(start=T0, end=T0 + 24 * HOUR, now=T0 + 2 * HOUR)

        assert report.cutoff == T0 + 2 * HOUR
        assert report.end == T0 + 24 * HOUR


class TestAuthorization:
    def test_the_installation_read_usage_action_is_checked(self):
        provider = _Provider()
        _report(provider)

        [request] = provider.requests
        assert request.action == "installation.read_usage"
        assert request.target == TargetRef("installation")

    def test_a_denied_principal_reads_nothing(self):
        _interval(uuid4(), "compute", 1, T0, T0 + HOUR)
        with pytest.raises(UsageReadDenied):
            _report(_Provider(allowed=False))

    def test_an_authorization_outage_denies(self):
        with pytest.raises(UsageReadDenied):
            _report(_Provider(error=AuthorizationProviderError("down")))

    def test_a_temporary_credential_is_denied_before_policy(self):
        provider = _Provider()
        with pytest.raises(UsageReadDenied):
            _report(provider, actor=credential_context(kind="temporary"))
        assert provider.requests == []
