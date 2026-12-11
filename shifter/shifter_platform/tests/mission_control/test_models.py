"""Behavior tests for Mission Control / catalog models.

Pure value-logic on a model (computed properties, ``__str__``) is exercised on
in-memory instances; anything that touches a manager/queryset is exercised
against the real database instead of mocking ``.objects``.
"""

from datetime import timedelta

import pytest
from django.db.models import DurationField, ExpressionWrapper, F
from django.utils import timezone

from cms.models import AgentConfig, OperatingSystem
from engine.models import Range
from management.models import ActivityLog, UserProfile

# Opaque #1325 workspace scope binding (ADR-046-R3). These suites do not
# exercise tenancy; a fixed scalar stands in for the value the CMS launch
# facade resolves in production.
_WORKSPACE_ID = 1

# ---------------------------------------------------------------------------
# OperatingSystem
# ---------------------------------------------------------------------------


class TestOperatingSystem:
    def test_str_returns_name(self):
        os = OperatingSystem(slug="test", name="Test OS", extensions=[".test"])
        assert str(os) == "Test OS"


# ---------------------------------------------------------------------------
# UserProfile
# ---------------------------------------------------------------------------


class TestUserProfile:
    @pytest.fixture
    def profile(self, db, django_user_model):
        user = django_user_model.objects.create_user(username="prof@example.com", email="prof@example.com")
        # A profile is auto-created for each user via signal.
        profile, _ = UserProfile.objects.get_or_create(user=user)
        return profile

    def test_str_includes_user_email(self, profile):
        assert "prof@example.com" in str(profile)

    def test_is_deleted_false_by_default(self, profile):
        assert profile.is_deleted is False

    def test_is_deleted_true_when_deleted_at_set(self, profile):
        profile.deleted_at = timezone.now()
        profile.save(update_fields=["deleted_at"])
        assert profile.is_deleted is True


# ---------------------------------------------------------------------------
# AgentConfig
# ---------------------------------------------------------------------------


class TestAgentConfig:
    @pytest.fixture
    def agent(self, db, make_agent, django_user_model):
        user = django_user_model.objects.create_user(
            username="agentowner2@example.com", email="agentowner2@example.com"
        )
        return make_agent(user, name="Test Agent")

    def test_str_returns_name_and_os(self, agent):
        assert str(agent) == "Test Agent (Windows)"

    def test_is_deleted_false_by_default(self, agent):
        assert agent.is_deleted is False

    def test_is_deleted_true_when_deleted_at_set(self, agent):
        agent.deleted_at = timezone.now()
        agent.save(update_fields=["deleted_at"])
        assert agent.is_deleted is True

    def test_legacy_user_lookup_excludes_principal_scoped_agents(self, db, make_agent, django_user_model):
        owner = django_user_model.objects.create_user(username="afu-owner@example.com", email="afu-owner@example.com")
        other = django_user_model.objects.create_user(username="afu-other@example.com", email="afu-other@example.com")
        make_agent(owner, name="Keep")
        deleted = make_agent(owner, name="Deleted")
        deleted.deleted_at = timezone.now()
        deleted.save(update_fields=["deleted_at"])
        make_agent(other, name="Other")

        result = list(AgentConfig.active_for_user(owner))
        assert result == []


# ---------------------------------------------------------------------------
# Range value-logic properties (pure, in-memory)
# ---------------------------------------------------------------------------


class TestRangeProperties:
    def test_str_with_scenario(self):
        range_obj = Range(workspace_id=_WORKSPACE_ID, id=42, range_config={"scenario_id": "ad_attack_lab"})
        assert "ad_attack_lab" in str(range_obj)
        assert "42" in str(range_obj)

    def test_str_without_range_config(self):
        assert "unknown" in str(Range(workspace_id=_WORKSPACE_ID, range_config=None))

    def test_gwlb_endpoint_id_defaults_to_empty(self):
        assert (
            Range(
                workspace_id=_WORKSPACE_ID,
            ).gwlb_endpoint_id
            == ""
        )


# ---------------------------------------------------------------------------
# Range standup-duration ORM annotation (real rows)
# ---------------------------------------------------------------------------


class TestRangeStandupAnnotation:
    def test_annotation_filters_slow_ranges(self, db, django_user_model):
        user = django_user_model.objects.create_user(username="standup@example.com", email="standup@example.com")
        now = timezone.now()
        fast = Range.objects.create(workspace_id=_WORKSPACE_ID, user=user, status=Range.Status.READY)
        Range.objects.filter(pk=fast.pk).update(created_at=now, ready_at=now + timedelta(minutes=1))
        slow = Range.objects.create(workspace_id=_WORKSPACE_ID, user=user, status=Range.Status.READY)
        Range.objects.filter(pk=slow.pk).update(created_at=now, ready_at=now + timedelta(minutes=10))

        slow_pks = set(
            Range.objects.annotate(
                computed_standup=ExpressionWrapper(F("ready_at") - F("created_at"), output_field=DurationField())
            )
            .filter(computed_standup__gt=timedelta(minutes=5))
            .values_list("pk", flat=True)
        )
        assert slow.pk in slow_pks
        assert fast.pk not in slow_pks


# ---------------------------------------------------------------------------
# ActivityLog
# ---------------------------------------------------------------------------


class TestActivityLog:
    def test_reads_stored_metadata(self, db, django_user_model):
        user = django_user_model.objects.create_user(username="act@example.com", email="act@example.com")
        log = ActivityLog.objects.create(action="test_action", user=user, metadata={"foo": "bar", "count": 42})
        log.refresh_from_db()
        assert log.action == "test_action"
        assert log.user == user
        assert log.metadata == {"foo": "bar", "count": 42}

    def test_reads_anonymous_entry(self, db):
        log = ActivityLog.objects.create(action="anonymous_action")
        log.refresh_from_db()
        assert log.user is None
        assert log.action == "anonymous_action"

    def test_str_with_user(self, db, django_user_model):
        user = django_user_model.objects.create_user(username="actstr@example.com", email="actstr@example.com")
        log = ActivityLog(action="test_action", user=user)
        assert "actstr@example.com" in str(log)
        assert "test_action" in str(log)

    def test_str_without_user(self):
        log = ActivityLog(action="test_action")
        assert "anonymous" in str(log)
