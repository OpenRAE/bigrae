"""Behavior tests for CMS event handlers.

The CMS handlers consume range/ngfw events published by the Engine
and update real CMS rows: ``process_range_event`` updates ``RangeInstance`` and
fires the ``range_status_changed`` signal (the CTF decoupling bridge);
``process_event`` routes by event-type prefix. These tests drive the handlers
against real ``RangeInstance``/``Request``/``Instance``/``App`` rows and assert
the persisted effect (and the real signal firing), instead of patching
``RangeInstance``, the sub-handlers, or the bridge functions.
"""

import json
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from cms.handlers import parse_sns_message, process_event, process_range_event
from cms.models import App, AppType, Instance, InstanceType, RangeInstance, Request
from cms.signals import range_status_changed
from engine.models import Range as EngineRange
from engine.models import RangeEventOutbox
from engine.models import Request as EngineRequest
from engine.services._operation_apply.effects import _enqueue_range_status_event
from shared.enums import RequestType, ResourceStatus

# Opaque #1325 workspace scope binding (ADR-046-R3). These suites do not
# exercise tenancy; a fixed scalar stands in for the value the CMS launch
# facade resolves in production.
_WORKSPACE_ID = 1

pytestmark = pytest.mark.django_db

User = get_user_model()


@pytest.fixture
def user(db):
    return User.objects.create_user(username="cms-handlers@example.com", email="cms-handlers@example.com")


def _sns(payload: dict) -> dict:
    """Wrap an event payload in the SNS envelope the worker delivers."""
    return {"Message": json.dumps(payload)}


def _range_event(*, new_status, user_id, range_id=None, request_id=None, **extra) -> dict:
    payload = {"event_type": "range.status.updated", "new_status": new_status, "user_id": user_id, **extra}
    if range_id is not None:
        payload["range_id"] = range_id
    if request_id is not None:
        payload["request_id"] = str(request_id)
    return _sns(payload)


def _range_instance(
    user, *, range_id=None, request=None, status=ResourceStatus.PENDING.value, scenario_id="basic", range_source=None
):
    kwargs = {
        "workspace_id": _WORKSPACE_ID,
        "user_id": user.id,
        "range_id": range_id,
        "request": request,
        "status": status,
        "scenario_id": scenario_id,
    }
    if range_source is not None:
        kwargs["range_source"] = range_source
    return RangeInstance.objects.create(**kwargs)


def _request(user) -> Request:
    return Request.objects.create(
        workspace_id=_WORKSPACE_ID, request_id=uuid4(), request_type=RequestType.RANGE.value, user=user
    )


def _recorded_range_event(user, instance, status):
    request = EngineRequest.objects.create(
        request_id=instance.request.request_id, request_type=RequestType.RANGE.value, user=user
    )
    fields = {"pk": instance.range_id} if instance.range_id is not None else {}
    runtime = EngineRange.objects.create(
        request=request, user=user, workspace_id=instance.workspace_id, status=status, **fields
    )
    _enqueue_range_status_event(runtime, status, "")
    return _sns(RangeEventOutbox.objects.get(payload__range_id=runtime.pk).payload), runtime


@pytest.fixture
def ctf_signal():
    """Record ``range_status_changed`` deliveries (the real CTF bridge signal)."""
    received: list[dict] = []

    def receiver(sender, **kwargs):
        received.append(kwargs)

    range_status_changed.connect(receiver, weak=False)
    try:
        yield received
    finally:
        range_status_changed.disconnect(receiver)


# -----------------------------------------------------------------------------
# Dispatcher routing (process_event)
# -----------------------------------------------------------------------------


class TestProcessEventRouting:
    def test_routes_range_events_to_range_handler(self, user):
        ri = _range_instance(user, range_id=1, request=_request(user))
        event, _ = _recorded_range_event(user, ri, ResourceStatus.PROVISIONING.value)
        process_event(event)
        ri.refresh_from_db()
        assert ri.status == ResourceStatus.PROVISIONING.value

    def test_routes_ngfw_events_to_ngfw_handler(self, user):
        instance, app = _make_instance_and_app(user)
        message = _sns(
            {
                "event_type": "ngfw.event",
                "instance_id": str(instance.id),
                "app_id": str(app.id),
                "status": ResourceStatus.READY.value,
            }
        )
        process_event(message)
        instance.refresh_from_db()
        app.refresh_from_db()
        assert instance.status == ResourceStatus.READY.value
        assert app.status == ResourceStatus.READY.value

    def test_ignores_unknown_event_types(self, user):
        ri = _range_instance(user, range_id=2)
        process_event(_sns({"event_type": "unknown.event", "range_id": 2, "user_id": user.id}))
        ri.refresh_from_db()
        assert ri.status == ResourceStatus.PENDING.value

    def test_handles_missing_event_type(self, user):
        ri = _range_instance(user, range_id=3)
        process_event(_sns({"range_id": 3, "user_id": user.id}))  # must not raise
        ri.refresh_from_db()
        assert ri.status == ResourceStatus.PENDING.value


# -----------------------------------------------------------------------------
# SNS envelope parsing (parse_sns_message) — pure helper, no boundaries
# -----------------------------------------------------------------------------


class TestParseSnsMessage:
    def test_unwraps_sns_envelope(self):
        result = parse_sns_message(_sns({"event_type": "range.status.updated", "range_id": 1, "user_id": 42}))
        assert result["event_type"] == "range.status.updated"
        assert result["range_id"] == 1
        assert result["user_id"] == 42

    def test_parses_string_input(self):
        raw = json.dumps(_sns({"event_type": "range.status.updated", "range_id": 1}))
        result = parse_sns_message(raw)
        assert result["event_type"] == "range.status.updated"
        assert result["range_id"] == 1

    def test_handles_non_wrapped_message(self):
        direct = {"event_type": "range.status.updated", "range_id": 1, "user_id": 42}
        result = parse_sns_message(direct)
        assert result["event_type"] == "range.status.updated"
        assert result["range_id"] == 1


# -----------------------------------------------------------------------------
# process_range_event — status updates
# -----------------------------------------------------------------------------


class TestProcessRangeEventStatusUpdates:
    def test_updates_range_instance_status(self, user, ctf_signal, django_capture_on_commit_callbacks):
        ri = _range_instance(user, range_id=1, request=_request(user))
        event, _ = _recorded_range_event(user, ri, ResourceStatus.PROVISIONING.value)
        with django_capture_on_commit_callbacks(execute=True):
            process_range_event(event)
            process_range_event(event)
        ri.refresh_from_db()
        assert ri.status == ResourceStatus.PROVISIONING.value
        assert len(ctf_signal) == 1
        assert ctf_signal[0]["range_instance_id"] == ri.pk
        assert ctf_signal[0]["new_status"] == ResourceStatus.PROVISIONING.value
        assert ctf_signal[0]["previous_status"] == ResourceStatus.PENDING.value

    def test_delayed_observation_cannot_restore_an_old_status(self, user, ctf_signal):
        ri = _range_instance(user, range_id=2, request=_request(user), status=ResourceStatus.DESTROYING.value)
        event, runtime = _recorded_range_event(user, ri, ResourceStatus.READY.value)
        runtime.status = ResourceStatus.DESTROYING.value
        runtime.save(update_fields=["status"])

        process_range_event(event)

        ri.refresh_from_db()
        assert ri.status == ResourceStatus.DESTROYING.value
        assert ctf_signal == []

    def test_unrecorded_notification_cannot_change_status(self, user):
        ri = _range_instance(user, range_id=3, request=_request(user))
        event = _range_event(
            range_id=ri.range_id,
            request_id=ri.request.request_id,
            new_status=ResourceStatus.READY.value,
            user_id=user.id,
            event_id=str(uuid4()),
        )
        process_range_event(event)
        ri.refresh_from_db()
        assert ri.status == ResourceStatus.PENDING.value


class TestProcessRangeEventInvalidInputs:
    def test_ignores_non_status_events(self, user, ctf_signal):
        ri = _range_instance(user, range_id=4, status=ResourceStatus.PENDING.value)
        process_range_event(_sns({"event_type": "range.provisioned", "range_id": 4, "user_id": user.id}))
        ri.refresh_from_db()
        assert ri.status == ResourceStatus.PENDING.value
        assert ctf_signal == []

    def test_handles_missing_range_instance(self, user, ctf_signal):
        """No matching RangeInstance: nothing changes and the bridge does not fire."""
        process_range_event(_range_event(range_id=999, new_status=ResourceStatus.READY.value, user_id=user.id))
        assert ctf_signal == []

    def test_handles_user_id_mismatch(self, user, ctf_signal):
        ri = _range_instance(user, range_id=5, status=ResourceStatus.PENDING.value)
        process_range_event(_range_event(range_id=5, new_status=ResourceStatus.READY.value, user_id=999))
        ri.refresh_from_db()
        assert ri.status == ResourceStatus.PENDING.value
        assert ctf_signal == []

    def test_rejects_invalid_status_value(self, user, ctf_signal):
        ri = _range_instance(user, range_id=50, status=ResourceStatus.PENDING.value)
        process_range_event(_range_event(range_id=50, new_status="bogus_status", user_id=user.id))
        ri.refresh_from_db()
        assert ri.status == ResourceStatus.PENDING.value
        assert ctf_signal == []

    def test_handles_missing_new_status(self, user, ctf_signal):
        """An event carrying no new_status is logged and dropped (range_events.py:164-165)."""
        ri = _range_instance(user, range_id=6, status=ResourceStatus.PENDING.value)
        process_range_event(_sns({"event_type": "range.status.updated", "range_id": 6, "user_id": user.id}))
        ri.refresh_from_db()
        assert ri.status == ResourceStatus.PENDING.value
        assert ctf_signal == []


# -----------------------------------------------------------------------------
# process_range_event — request_id correlation
# -----------------------------------------------------------------------------


class TestProcessRangeEventRequestLookup:
    def test_lookup_by_request_id_when_range_id_is_none(self, user):
        ri = _range_instance(user, request=_request(user))
        event, runtime = _recorded_range_event(user, ri, ResourceStatus.FAILED.value)
        process_range_event(event)
        ri.refresh_from_db()
        assert ri.status == ResourceStatus.FAILED.value
        assert ri.range_id == runtime.pk

    def test_conflicting_projection_binding_rejects_even_a_recorded_event(self, user):
        ri = _range_instance(user, range_id=10, request=_request(user))
        event, _ = _recorded_range_event(user, ri, ResourceStatus.PROVISIONING.value)
        ri.range_id = 99
        ri.save(update_fields=["range_id"])
        process_range_event(event)
        ri.refresh_from_db()
        assert ri.status == ResourceStatus.PENDING.value
        assert ri.range_id == 99

    def test_failed_cleanup_event_updates_soft_deleted_request_range(self, user):
        ri = _range_instance(user, request=_request(user), status=ResourceStatus.DESTROYING.value)
        ri.deleted_at = timezone.now()
        ri.save(update_fields=["deleted_at"])

        event, _ = _recorded_range_event(user, ri, ResourceStatus.FAILED.value)
        process_range_event(event)

        ri.refresh_from_db()
        assert ri.status == ResourceStatus.FAILED.value
        assert ri.deleted_at is not None

    def test_destroyed_event_updates_soft_deleted_request_range(self, user):
        ri = _range_instance(user, range_id=14, request=_request(user), status=ResourceStatus.DESTROYING.value)
        ri.deleted_at = timezone.now()
        ri.save(update_fields=["deleted_at"])
        assert not RangeInstance.objects.filter(pk=ri.pk).exists()

        event, _ = _recorded_range_event(user, ri, ResourceStatus.DESTROYED.value)
        process_range_event(event)

        ri.refresh_from_db()
        assert ri.status == ResourceStatus.DESTROYED.value
        assert ri.deleted_at is not None


def _make_instance_and_app(user, *, status=ResourceStatus.PROVISIONING.value):
    req = _request(user)
    instance_type = InstanceType.objects.create(
        name="Handler Test Instance Type",
        slug=f"handler-it-{uuid4().hex[:8]}",
        spec_slug="credential.scm",
    )
    app_type = AppType.objects.create(
        name="Handler Test App Type",
        slug=f"handler-at-{uuid4().hex[:8]}",
        spec_slug="credential.scm",
    )
    instance = Instance.objects.create(request=req, name="ngfw-instance", instance_type=instance_type, status=status)
    app = App.objects.create(name="ngfw-app", app_type=app_type, instance=instance, status=status)
    return instance, app
