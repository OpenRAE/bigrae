"""Unit tests for secret rotation service recovery, reconciliation, and overlap guards (#3032)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from django.contrib.auth import get_user_model

from cms.models.secret_rotation import SecretRotationPolicyState
from cms.services.secret_rotation import (
    _CONSUMER_ADOPTION_WINDOW,
    _CONSUMER_OVERLAP_TARGETS,
    SecretRotationAdminError,
    SecretRotationAuditContext,
    _reconcile_pending,
    reconcile_pending_secret_rotations,
    reconcile_secret_rotation_baseline,
    reset_secret_rotation_interval,
    trigger_immediate_rotation,
    update_secret_rotation_interval,
)
from shared.api.principals import human_session_credential
from shared.authorization import AuthorizationDecision, DecisionKind
from shared.cloud.secret_rotation import (
    RotationObservation,
    RotationOutcomeUncertainError,
    SecretRotationAdapterError,
)
from tests._credential_helpers import persisted_credential

pytestmark = pytest.mark.django_db

User = get_user_model()
_AUDIT = SecretRotationAuditContext(actor_type="user", actor_id=1, request_id="req-test")


@pytest.fixture
def admin_user():
    return User.objects.create_superuser(username="rot-admin", email="rot-admin@example.com", password="pw")


@pytest.fixture
def admin(admin_user):
    return persisted_credential(human_session_credential(admin_user))


@pytest.fixture(autouse=True)
def _rotation_administration_policy(monkeypatch, admin_user):
    """Allow the test superuser through the policy check."""
    principal_uuid = admin_user.identity_principal.uuid

    def check(request):
        allowed = request.principal.uuid == principal_uuid
        return AuthorizationDecision(
            DecisionKind.ALLOWED if allowed else DecisionKind.DENIED,
            "policy_allowed" if allowed else "policy_denied",
        )

    monkeypatch.setattr(
        "cms.services.secret_rotation.configured_authorization_provider",
        lambda: SimpleNamespace(check=check),
    )


def test_consumer_adoption_overlap_window_protects_startup_bound_secrets():
    assert "cognito" in _CONSUMER_OVERLAP_TARGETS
    assert "django" in _CONSUMER_OVERLAP_TARGETS
    assert timedelta(hours=24) == _CONSUMER_ADOPTION_WINDOW


def test_reconcile_pending_schedule_update_succeeds_when_provider_matches():
    row = SecretRotationPolicyState.objects.create(
        target="cognito",
        revision=1,
        last_rotation_status="pending",
        pending_operation="schedule_update",
        pending_interval="14",
    )
    adapter = MagicMock()
    adapter.observe.return_value = RotationObservation(
        target="cognito",
        rotation_enabled=True,
        interval_days=14,
        last_rotated_at=None,
    )
    _reconcile_pending(row, adapter)
    row.refresh_from_db()
    assert row.last_rotation_status == "succeeded"
    assert row.has_override is True
    assert row.interval_days == 14
    assert row.pending_operation == ""
    assert row.pending_interval == ""


def test_reconcile_pending_schedule_reconcile_clears_override_on_match():
    row = SecretRotationPolicyState.objects.create(
        target="database",
        revision=1,
        last_rotation_status="pending",
        pending_operation="schedule_reconcile",
        pending_interval="never",
    )
    adapter = MagicMock()
    adapter.observe.return_value = RotationObservation(
        target="database",
        rotation_enabled=False,
        interval_days=None,
        last_rotated_at=None,
    )
    _reconcile_pending(row, adapter)
    row.refresh_from_db()
    assert row.last_rotation_status == "succeeded"
    assert row.has_override is False
    assert row.interval_days is None
    assert row.pending_operation == ""
    assert row.pending_interval == ""


def test_reconcile_pending_schedule_reset_keeps_reserved_on_mismatch():
    row = SecretRotationPolicyState.objects.create(
        target="django",
        has_override=True,
        interval_days=14,
        revision=2,
        last_rotation_status="pending",
        pending_operation="schedule_reset",
        pending_interval="30",
    )
    adapter = MagicMock()
    adapter.observe.return_value = RotationObservation(
        target="django",
        rotation_enabled=True,
        interval_days=14,
        last_rotated_at=None,
    )
    _reconcile_pending(row, adapter)
    row.refresh_from_db()
    assert row.last_rotation_status == "pending"
    assert row.pending_operation == "schedule_reset"
    assert row.pending_interval == "30"


def test_reconcile_pending_rotation_records_delayed_version_then_promotes():
    row = SecretRotationPolicyState.objects.create(
        target="database",
        revision=1,
        last_rotation_status="pending",
        pending_operation="rotate_now",
        pending_interval="7",
        pending_version_id="",
    )
    adapter = MagicMock()
    adapter.observe.return_value = RotationObservation(
        target="database",
        rotation_enabled=True,
        interval_days=7,
        last_rotated_at=None,
        current_version_id="v1",
        pending_version_id="v2",
    )
    _reconcile_pending(row, adapter)
    row.refresh_from_db()
    assert row.last_rotation_status == "pending"
    assert row.pending_version_id == "v2"

    adapter.observe.return_value = RotationObservation(
        target="database",
        rotation_enabled=True,
        interval_days=7,
        last_rotated_at="2026-12-19T00:00:00+00:00",
        current_version_id="v2",
        pending_version_id="",
    )
    _reconcile_pending(row, adapter)
    row.refresh_from_db()
    assert row.last_rotation_status == "succeeded"
    assert row.pending_version_id == ""
    assert row.pending_operation == ""


def test_reconcile_baseline_updates_provider_when_no_override_exists(admin):
    adapter = MagicMock()
    adapter.observe.return_value = RotationObservation(
        target="cognito",
        rotation_enabled=True,
        interval_days=14,
        last_rotated_at=None,
    )
    adapter.update_schedule.return_value = RotationObservation(
        target="cognito",
        rotation_enabled=True,
        interval_days=30,
        last_rotated_at=None,
    )
    status = reconcile_secret_rotation_baseline(admin, "cognito", audit=_AUDIT, adapter=adapter)
    adapter.update_schedule.assert_called_once_with("cognito", 30)
    assert status.last_rotation_status == "succeeded"


def test_reconcile_baseline_preserves_runtime_ui_override(admin):
    SecretRotationPolicyState.objects.create(
        target="cognito",
        has_override=True,
        interval_days=60,
        last_rotation_status="idle",
    )
    adapter = MagicMock()
    status = reconcile_secret_rotation_baseline(admin, "cognito", audit=_AUDIT, adapter=adapter)
    adapter.observe.assert_not_called()
    adapter.update_schedule.assert_not_called()
    assert status.override == 60


def test_reset_keeps_pending_on_uncertain_outcome_and_clears_on_failure(admin):
    row = SecretRotationPolicyState.objects.create(
        target="django",
        has_override=True,
        interval_days=14,
        revision=1,
        last_rotation_status="succeeded",
    )
    adapter = MagicMock()
    adapter.update_schedule.side_effect = RotationOutcomeUncertainError()
    with pytest.raises(SecretRotationAdminError) as exc:
        reset_secret_rotation_interval(admin, "django", expected_revision=1, audit=_AUDIT, adapter=adapter)
    assert exc.value.kind is SecretRotationAdminError.Kind.ROTATION_PENDING
    row.refresh_from_db()
    assert row.last_rotation_status == "pending"
    assert row.pending_operation == "schedule_reset"
    assert row.last_rotation_error_code == "rotation_outcome_uncertain"

    row2 = SecretRotationPolicyState.objects.create(
        target="cognito",
        has_override=True,
        interval_days=14,
        revision=1,
        last_rotation_status="succeeded",
    )
    adapter2 = MagicMock()
    adapter2.update_schedule.side_effect = SecretRotationAdapterError("rotation_provider_error", "denied")
    with pytest.raises(SecretRotationAdminError) as exc2:
        reset_secret_rotation_interval(admin, "cognito", expected_revision=1, audit=_AUDIT, adapter=adapter2)
    assert exc2.value.kind is SecretRotationAdminError.Kind.PROVIDER_ERROR
    row2.refresh_from_db()
    assert row2.last_rotation_status == "failed"
    assert row2.pending_operation == ""
    assert row2.pending_interval == ""


def test_update_keeps_pending_on_uncertain_outcome(admin):
    adapter = MagicMock()
    adapter.update_schedule.side_effect = RotationOutcomeUncertainError()
    with pytest.raises(SecretRotationAdminError) as exc:
        update_secret_rotation_interval(admin, "database", 14, expected_revision=0, audit=_AUDIT, adapter=adapter)
    assert exc.value.kind is SecretRotationAdminError.Kind.ROTATION_PENDING
    row = SecretRotationPolicyState.objects.get(target="database")
    assert row.last_rotation_status == "pending"
    assert row.pending_operation == "schedule_update"
    assert row.last_rotation_error_code == "rotation_outcome_uncertain"


def test_trigger_immediate_rotation_fails_closed_when_observe_errors(admin):
    adapter = MagicMock()
    adapter.observe.side_effect = SecretRotationAdapterError("rotation_provider_error", "unavailable")
    with pytest.raises(SecretRotationAdminError) as exc:
        trigger_immediate_rotation(admin, "cognito", audit=_AUDIT, adapter=adapter)
    assert exc.value.kind is SecretRotationAdminError.Kind.PROVIDER_ERROR
    adapter.rotate_now.assert_not_called()


def test_trigger_immediate_rotation_persists_requested_and_previous_version_on_uncertain(admin):
    adapter = MagicMock()
    adapter.observe.return_value = RotationObservation(
        target="database",
        rotation_enabled=True,
        interval_days=7,
        last_rotated_at=None,
        current_version_id="v1",
    )
    adapter.rotate_now.side_effect = RotationOutcomeUncertainError(requested_version_id="v2")
    with pytest.raises(SecretRotationAdminError) as exc:
        trigger_immediate_rotation(admin, "database", audit=_AUDIT, adapter=adapter)
    assert exc.value.kind is SecretRotationAdminError.Kind.ROTATION_PENDING
    row = SecretRotationPolicyState.objects.get(target="database")
    assert row.previous_version_id == "v1"
    assert row.pending_version_id == "v2"


def test_reconcile_pending_completes_when_current_changes_from_previous_without_pending_id():
    row = SecretRotationPolicyState.objects.create(
        target="database",
        revision=1,
        last_rotation_status="pending",
        pending_operation="rotate_now",
        pending_interval="7",
        pending_version_id="",
        previous_version_id="v1",
    )
    adapter = MagicMock()
    adapter.observe.return_value = RotationObservation(
        target="database",
        rotation_enabled=True,
        interval_days=7,
        last_rotated_at="2026-12-20T00:00:00+00:00",
        current_version_id="v2",
        pending_version_id="",
    )
    _reconcile_pending(row, adapter)
    row.refresh_from_db()
    assert row.last_rotation_status == "succeeded"
    assert row.previous_version_id == ""
    assert row.pending_operation == ""


def test_reconcile_pending_under_never_requires_restore_before_succeeding(admin):
    row = SecretRotationPolicyState.objects.create(
        target="cognito",
        has_override=True,
        interval_days=None,
        revision=1,
        last_rotation_status="pending",
        pending_operation="rotate_now",
        pending_interval="never",
        pending_version_id="v2",
        previous_version_id="v1",
    )
    adapter = MagicMock()
    adapter.observe.return_value = RotationObservation(
        target="cognito",
        rotation_enabled=True,
        interval_days=30,
        last_rotated_at="2026-12-20T00:00:00+00:00",
        current_version_id="v2",
        pending_version_id="",
    )
    _reconcile_pending(row, adapter)
    row.refresh_from_db()
    assert row.last_rotation_status == "pending"
    assert row.pending_operation == "schedule_update"
    assert row.pending_interval == "never"
    assert row.last_rotation_error_code == "never_restore_pending"

    adapter.update_schedule.return_value = RotationObservation(
        target="cognito",
        rotation_enabled=False,
        interval_days=None,
        last_rotated_at="2026-12-20T00:00:00+00:00",
        current_version_id="v2",
    )
    status = reconcile_secret_rotation_baseline(admin, "cognito", audit=_AUDIT, adapter=adapter)
    adapter.update_schedule.assert_called_once_with("cognito", "never")
    assert status.last_rotation_status == "succeeded"
    assert status.override == "never"


def test_dc_rotation_refuses_legacy_non_raes_ranges_and_queues_raes_ranges(admin, monkeypatch):
    monkeypatch.setattr("cms.services.secret_rotation.has_legacy_non_raes_aws_ranges", lambda: True)
    adapter = MagicMock()
    with pytest.raises(SecretRotationAdminError) as exc:
        trigger_immediate_rotation(admin, "dc-domain-password", audit=_AUDIT, adapter=adapter)
    assert exc.value.kind is SecretRotationAdminError.Kind.PROVIDER_ERROR
    adapter.rotate_now.assert_not_called()

    monkeypatch.setattr("cms.services.secret_rotation.has_legacy_non_raes_aws_ranges", lambda: False)
    queued = MagicMock(return_value=1)
    monkeypatch.setattr("cms.services.secret_rotation.queue_ready_range_credential_rotations", queued)
    adapter.observe.return_value = RotationObservation(
        target="dc-domain-password",
        rotation_enabled=True,
        interval_days=30,
        last_rotated_at=None,
        current_version_id="v1",
    )
    adapter.rotate_now.return_value = RotationObservation(
        target="dc-domain-password",
        rotation_enabled=True,
        interval_days=30,
        last_rotated_at=None,
        current_version_id="v1",
        pending_version_id="v2",
        requested_version_id="v2",
    )
    trigger_immediate_rotation(admin, "dc-domain-password", audit=_AUDIT, adapter=adapter)
    queued.assert_called_once_with(limit=None)


def test_update_rejects_one_day_interval_for_startup_bound_secrets(admin):
    adapter = MagicMock()
    for target in ("cognito", "django"):
        with pytest.raises(SecretRotationAdminError) as exc:
            update_secret_rotation_interval(admin, target, 1, expected_revision=0, audit=_AUDIT, adapter=adapter)
        assert exc.value.kind is SecretRotationAdminError.Kind.INVALID_INTERVAL
    adapter.update_schedule.assert_not_called()


def test_background_reconciler_restores_never_automatically():
    SecretRotationPolicyState.objects.create(
        target="cognito",
        has_override=True,
        interval_days=None,
        revision=1,
        last_rotation_status="pending",
        pending_operation="schedule_update",
        pending_interval="never",
        last_rotation_error_code="never_restore_pending",
    )
    adapter = MagicMock()
    adapter.observe.return_value = RotationObservation(
        target="cognito",
        rotation_enabled=True,
        interval_days=30,
        last_rotated_at="2026-12-20T00:00:00+00:00",
        current_version_id="v2",
    )
    adapter.update_schedule.return_value = RotationObservation(
        target="cognito",
        rotation_enabled=False,
        interval_days=None,
        last_rotated_at="2026-12-20T00:00:00+00:00",
        current_version_id="v2",
    )
    actions = reconcile_pending_secret_rotations(adapter=adapter)
    assert actions >= 1
    adapter.update_schedule.assert_called_once_with("cognito", "never")
    row = SecretRotationPolicyState.objects.get(target="cognito")
    assert row.last_rotation_status == "succeeded"
    assert row.pending_operation == ""
    assert row.last_rotation_error_code == ""


def test_background_reconciler_propagates_scheduled_dc_rotation_and_tracks_adoption(monkeypatch):
    queued = MagicMock(return_value=2)
    monkeypatch.setattr("cms.services.secret_rotation.queue_ready_range_credential_rotations", queued)
    monkeypatch.setattr("cms.services.secret_rotation.range_credential_rotations_status", lambda _since: "pending")
    adapter = MagicMock()
    adapter.observe.return_value = RotationObservation(
        target="dc-domain-password",
        rotation_enabled=True,
        interval_days=30,
        last_rotated_at="2026-12-20T01:00:00+00:00",
        current_version_id="v2",
    )
    reconcile_pending_secret_rotations(adapter=adapter)
    queued.assert_called_once_with(limit=None)
    row = SecretRotationPolicyState.objects.get(target="dc-domain-password")
    assert row.last_rotation_status == "pending"
    assert row.pending_operation == "range_adoption"
    assert row.last_rotation_error_code == "range_adoption_pending"

    monkeypatch.setattr("cms.services.secret_rotation.range_credential_rotations_status", lambda _since: "succeeded")
    reconcile_pending_secret_rotations(adapter=adapter)
    row.refresh_from_db()
    assert row.last_rotation_status == "succeeded"
    assert row.pending_operation == ""
    assert row.last_rotation_error_code == ""


def test_uncertain_operation_expires_after_timeout_without_locking_target():
    from django.utils import timezone

    row = SecretRotationPolicyState.objects.create(
        target="cognito",
        revision=1,
        last_rotation_status="pending",
        pending_operation="schedule_update",
        pending_interval="14",
        last_rotation_error_code="rotation_outcome_uncertain",
    )
    SecretRotationPolicyState.objects.filter(pk=row.pk).update(updated_at=timezone.now() - timedelta(minutes=20))
    row.refresh_from_db()
    adapter = MagicMock()
    adapter.observe.return_value = RotationObservation(
        target="cognito",
        rotation_enabled=True,
        interval_days=30,
        last_rotated_at=None,
    )
    _reconcile_pending(row, adapter)
    row.refresh_from_db()
    assert row.last_rotation_status == "failed"
    assert row.last_rotation_error_code == "rotation_outcome_expired"
    assert row.pending_operation == ""
    assert row.pending_interval == ""


def test_background_reconciler_retries_dc_adoption_dispatch_and_finishes_after_never_restore(monkeypatch):
    from datetime import UTC, datetime

    SecretRotationPolicyState.objects.create(
        target="dc-domain-password",
        has_override=True,
        interval_days=None,
        revision=1,
        last_rotation_status="pending",
        pending_operation="schedule_update",
        pending_interval="never",
        last_rotated_at=datetime(2026, 12, 20, 1, 0, tzinfo=UTC),
        last_rotation_error_code="never_restore_pending",
    )
    queued = MagicMock(return_value=1)
    monkeypatch.setattr("cms.services.secret_rotation.queue_ready_range_credential_rotations", queued)
    monkeypatch.setattr("cms.services.secret_rotation.range_credential_rotations_status", lambda _since: "pending")
    adapter = MagicMock()
    adapter.observe.return_value = RotationObservation(
        target="dc-domain-password",
        rotation_enabled=True,
        interval_days=30,
        last_rotated_at="2026-12-20T01:00:00+00:00",
        current_version_id="v2",
    )
    adapter.update_schedule.return_value = RotationObservation(
        target="dc-domain-password",
        rotation_enabled=False,
        interval_days=None,
        last_rotated_at="2026-12-20T01:00:00+00:00",
        current_version_id="v2",
    )
    reconcile_pending_secret_rotations(adapter=adapter)
    row = SecretRotationPolicyState.objects.get(target="dc-domain-password")
    assert row.last_rotation_status == "pending"
    assert row.pending_operation == "range_adoption"
    assert row.last_rotation_error_code == "range_adoption_pending"

    reconcile_pending_secret_rotations(adapter=adapter)
    queued.assert_called_with(limit=None, since=datetime(2026, 12, 20, 1, 0, tzinfo=UTC))

    monkeypatch.setattr("cms.services.secret_rotation.range_credential_rotations_status", lambda _since: "succeeded")
    reconcile_pending_secret_rotations(adapter=adapter)
    row.refresh_from_db()
    assert row.last_rotation_status == "succeeded"
    assert row.pending_operation == ""


@pytest.mark.django_db
def test_reconcile_consumes_gcp_pubsub_notifications_and_retires_overlap_keys(monkeypatch):
    from datetime import timedelta

    from django.utils import timezone

    from shared.contracts.secret_rotation import TargetCapability

    acked: list[list[str]] = []
    retired: list[str] = []

    class FakeGcpAdapter:
        provider = "gcp"

        @staticmethod
        def targets():
            return ("django", "field-encryption", "redis")

        @staticmethod
        def capability_for(target):
            if target == "redis":
                return TargetCapability("unsupported", "Not supported")
            return TargetCapability("supported")

        @staticmethod
        def observe(target):
            return RotationObservation(
                target=target,
                rotation_enabled=True,
                interval_days=30,
                last_rotated_at="2026-12-20T01:00:00+00:00",
                current_version_id="v1",
            )

        @staticmethod
        def rotate_now(target, _interval):
            return RotationObservation(
                target=target,
                rotation_enabled=True,
                interval_days=30,
                last_rotated_at="2026-12-23T01:00:00+00:00",
                current_version_id="v2",
                requested_version_id="v2",
            )

        @staticmethod
        def pull_rotation_notifications():
            return [
                ("ack-1", "msg-1", "django"),
                ("ack-2", "msg-1", "django"),
                ("ack-3", "msg-3", "redis"),
                ("ack-4", "msg-4", None),
            ]

        @staticmethod
        def acknowledge_notifications(ack_ids):
            acked.append(list(ack_ids))

        @staticmethod
        def retire_superseded_keys(target):
            retired.append(target)
            return "v3"

    # Seed field-encryption as past the adoption window so overlap retirement runs.
    SecretRotationPolicyState.objects.create(
        target="field-encryption",
        has_override=False,
        revision=1,
        last_rotation_status="succeeded",
        last_rotated_at=timezone.now() - timedelta(days=2),
    )
    monkeypatch.setattr("cms.services.secret_rotation.rotate_encrypted_model_fields", lambda: None)
    monkeypatch.setattr("cms.services.secret_rotation.count_values_needing_rotation", lambda: 0)

    actions = reconcile_pending_secret_rotations(adapter=FakeGcpAdapter())
    assert actions >= 2
    assert acked == [["ack-1", "ack-2", "ack-3", "ack-4"]]
    assert "field-encryption" in retired
