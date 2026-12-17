"""Tests for shared WebSocket notification infrastructure."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from io import StringIO
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.core.management import call_command
from django.utils import timezone

from shared.channels.groups import notification_user_topic_group
from shared.models import WebSocketNotification


@pytest.fixture(autouse=True)
def clear_notification_registry():
    """Isolate notification registrations and restore the startup registrations."""
    from shared.notifications import _registry

    startup_registrations = dict(_registry)
    _registry.clear()
    yield
    _registry.clear()
    _registry.update(startup_registrations)


@pytest.fixture
def session_user(user, live_session_credential):
    """The shared user with a live session credential for the notification channel."""
    user.notification_credential = live_session_credential(user)
    return user


@pytest.fixture
def enabled_notifications(settings):
    """Enable the shared notification subsystem (off by default since #941)."""
    settings.WEBSOCKET_NOTIFICATIONS_ENABLED = True


def _register_experiment_type() -> None:
    from shared.notifications import register_notification_type

    register_notification_type(
        name="experiment.run_status",
        topic_prefix="experiment:",
        can_subscribe=lambda _user, _topic: True,
        payload_handler=lambda payload: {
            "run_id": payload["run_id"],
            "status": payload["status"],
        },
    )


def test_register_notification_type_validates_contract() -> None:
    """Registry entries validate names, topics, and callables."""
    from shared.notifications import register_notification_type

    registration = register_notification_type(
        name="experiment.status",
        topic_prefix="experiment:",
        can_subscribe=lambda _user, _topic: True,
    )

    assert registration.payload_handler({"status": "running"}) == {"status": "running"}
    assert (
        register_notification_type(
            name="experiment.status",
            topic_prefix="experiment:",
            can_subscribe=lambda _user, _topic: False,
        )
        is registration
    )
    with pytest.raises(ValueError):
        register_notification_type(
            name="Experiment",
            topic_prefix="experiment:",
            can_subscribe=lambda _user, _topic: True,
        )
    with pytest.raises(ValueError):
        register_notification_type(
            name="experiment.status",
            topic_prefix="not valid",
            can_subscribe=lambda _user, _topic: True,
        )
    with pytest.raises(TypeError):
        register_notification_type(name="experiment.status", topic_prefix="experiment:", can_subscribe=True)
    with pytest.raises(TypeError):
        register_notification_type(
            name="experiment.status",
            topic_prefix="experiment:",
            can_subscribe=lambda _user, _topic: True,
            payload_handler=True,
            replace=True,
        )


def test_authorize_subscription_handles_invalid_and_failing_authorizers(caplog, session_user) -> None:
    """Authorization failures deny access without breaking the socket path."""
    from shared.notifications import authorize_subscription, register_notification_type

    authenticated = session_user.notification_credential
    unauthenticated = MagicMock(is_authenticated=False, id=8)

    def failing_authorizer(_user, _topic):
        raise RuntimeError("boom")

    register_notification_type(
        name="experiment.status",
        topic_prefix="experiment:",
        can_subscribe=failing_authorizer,
    )

    assert authorize_subscription(unauthenticated, "experiment:100") is False
    assert authorize_subscription(authenticated, "not valid") is False
    assert authorize_subscription(authenticated, "experiment:100") is False
    assert "notification authorizer failed" in caplog.text


def test_service_contact_cannot_become_a_browser_notification_identity(session_user):
    from management.services import set_service_contact
    from shared.notifications import authorize_subscription, notification_user_id
    from tests.workspaces.test_account_policy_admin import _actor

    service = _actor("service", actions=frozenset({"event.read"}))
    set_service_contact(service.principal, session_user)
    _register_experiment_type()
    assert authorize_subscription(service, "experiment:100") is False
    assert notification_user_id(service, session_user) is None


def test_publish_notification_validates_registration_and_event_id(session_user, enabled_notifications) -> None:
    """Publish rejects unknown contracts and accepts string event ids."""
    from shared.notifications import publish_notification

    with pytest.raises(ValueError, match="unknown notification type"):
        publish_notification(
            "experiment.status",
            topic="experiment:100",
            payload={},
            recipient_ids=[session_user.id],
        )

    _register_experiment_type()
    with pytest.raises(ValueError, match="not valid for notification type"):
        publish_notification(
            "experiment.run_status",
            topic="range:100",
            payload={"run_id": 7, "status": "running"},
            recipient_ids=[session_user.id],
        )

    # No subscribers on the in-memory channel layer, so the real fan-out is a
    # harmless no-op; we only assert on persistence and idempotency here.
    [notification] = publish_notification(
        "experiment.run_status",
        topic="experiment:100",
        payload={"run_id": 7, "status": "running"},
        recipient_ids=[session_user.id, session_user.id],
        event_id="12345678-1234-5678-1234-567812345678",
    )

    assert str(notification.event_id) == "12345678-1234-5678-1234-567812345678"
    assert WebSocketNotification.objects.count() == 1


@pytest.mark.django_db
def test_publish_notification_generates_event_id_when_not_supplied(session_user, enabled_notifications):
    """Publish generates an idempotency key when the source event has no id."""
    from shared.notifications import publish_notification

    _register_experiment_type()

    [notification] = publish_notification(
        "experiment.run_status",
        topic="experiment:100",
        payload={"run_id": 7, "status": "running"},
        recipient_ids=[session_user.id],
    )

    assert isinstance(notification.event_id, UUID)


@pytest.mark.django_db
def test_publish_notification_persists_and_fans_out(session_user, enabled_notifications):
    """Publishing stores a per-recipient row and sends to the user/topic group.

    Uses the real (in-process ``InMemoryChannelLayer``) channels backend rather
    than mocking ``get_channel_layer`` / ``async_to_sync``: a real channel is
    subscribed to the user/topic group, and the dispatched event is received
    back off the layer.
    """
    from shared.notifications import publish_notification

    _register_experiment_type()
    event_id = uuid4()

    # Subscribe a real channel to the destination group so the fan-out is observable.
    channel_layer = get_channel_layer()
    channel_name = async_to_sync(channel_layer.new_channel)()
    group_name = notification_user_topic_group(session_user.id, "experiment:100")
    async_to_sync(channel_layer.group_add)(group_name, channel_name)

    notifications = publish_notification(
        "experiment.run_status",
        topic="experiment:100",
        payload={"run_id": 7, "status": "running", "unsafe": "drop"},
        recipient_ids=[session_user.id],
        event_id=event_id,
    )

    assert [notification.recipient_id for notification in notifications] == [session_user.id]
    stored = WebSocketNotification.objects.get()
    assert stored.notification_type == "experiment.run_status"
    assert stored.topic == "experiment:100"
    assert stored.event_id == event_id
    # payload_handler projects to only run_id/status, dropping "unsafe".
    assert stored.payload == {"run_id": 7, "status": "running"}

    event = async_to_sync(channel_layer.receive)(channel_name)
    assert event["type"] == "notification.dispatch"
    assert event["notification_id"] == stored.id


@pytest.mark.django_db
def test_publish_notification_is_idempotent_per_recipient_topic_type_and_event(session_user, enabled_notifications):
    """Duplicate source events do not enqueue duplicate missed notifications."""
    from shared.notifications import publish_notification

    _register_experiment_type()
    event_id = UUID("12345678-1234-5678-1234-567812345678")

    first = publish_notification(
        "experiment.run_status",
        topic="experiment:100",
        payload={"run_id": 7, "status": "running"},
        recipient_ids=[session_user.id],
        event_id=event_id,
    )
    second = publish_notification(
        "experiment.run_status",
        topic="experiment:100",
        payload={"run_id": 7, "status": "running"},
        recipient_ids=[session_user.id],
        event_id=event_id,
    )

    assert first[0].id == second[0].id
    assert WebSocketNotification.objects.count() == 1
    assert str(WebSocketNotification.objects.get()) == f"experiment.run_status:experiment:100:{session_user.id}"


@pytest.mark.django_db
def test_publish_notification_disabled_creates_no_rows_and_no_fanout(session_user, settings):
    """When the subsystem is disabled (default since #941), publishing is a full no-op.

    Disabled mode must stop cost before persistence and fan-out: no
    ``WebSocketNotification`` rows are written and a real channel subscribed to
    the destination group receives nothing.
    """
    from shared.notifications import publish_notification

    settings.WEBSOCKET_NOTIFICATIONS_ENABLED = False
    _register_experiment_type()

    # Subscribe a real channel to the destination group so any fan-out would be observable.
    channel_layer = get_channel_layer()
    channel_name = async_to_sync(channel_layer.new_channel)()
    group_name = notification_user_topic_group(session_user.id, "experiment:100")
    async_to_sync(channel_layer.group_add)(group_name, channel_name)

    result = publish_notification(
        "experiment.run_status",
        topic="experiment:100",
        payload={"run_id": 7, "status": "running"},
        recipient_ids=[session_user.id, session_user.id],
        event_id="12345678-1234-5678-1234-567812345678",
    )

    assert result == []
    assert WebSocketNotification.objects.count() == 0

    async def _assert_no_message_delivered() -> None:
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(channel_layer.receive(channel_name), timeout=0.2)

    async_to_sync(_assert_no_message_delivered)()


# The ``_get_or_create_notification`` IntegrityError race fallback is omitted: the
# unique constraint exactly matches the get_or_create lookup, so the fallback can
# only be reached via a genuine multi-connection TOCTOU race or by mocking the
# first-party manager to raise — neither is a real-boundary behavior test under
# the boundary-mock policy (#957 / ADR-019).


@pytest.mark.django_db
def test_pending_notifications_exclude_delivered_and_expired(session_user, settings):
    """Replay queries only return undelivered, unexpired rows for the topic."""
    from shared.notifications import pending_notifications_for

    settings.WEBSOCKET_NOTIFICATION_MAX_REPLAY = 10
    now = timezone.now()
    WebSocketNotification.objects.create(
        recipient=session_user,
        notification_type="experiment.run_status",
        topic="experiment:100",
        payload={"status": "running"},
        expires_at=now + timedelta(days=1),
    )
    WebSocketNotification.objects.create(
        recipient=session_user,
        notification_type="experiment.run_status",
        topic="experiment:100",
        payload={"status": "delivered"},
        delivered_at=now,
        expires_at=now + timedelta(days=1),
    )
    WebSocketNotification.objects.create(
        recipient=session_user,
        notification_type="experiment.run_status",
        topic="experiment:100",
        payload={"status": "expired"},
        expires_at=now - timedelta(seconds=1),
    )

    pending = pending_notifications_for(session_user.id, "experiment:100")

    assert [notification.payload for notification in pending] == [{"status": "running"}]


@pytest.mark.django_db
def test_prune_notifications_management_command_removes_expired_rows(session_user):
    """The operational cleanup command deletes expired notification rows."""
    now = timezone.now()
    expired = WebSocketNotification.objects.create(
        recipient=session_user,
        notification_type="experiment.run_status",
        topic="experiment:100",
        payload={"status": "expired"},
        expires_at=now - timedelta(seconds=1),
    )
    active = WebSocketNotification.objects.create(
        recipient=session_user,
        notification_type="experiment.run_status",
        topic="experiment:100",
        payload={"status": "active"},
        expires_at=now + timedelta(days=1),
    )

    out = StringIO()
    call_command("prune_notifications", stdout=out)

    assert not WebSocketNotification.objects.filter(pk=expired.pk).exists()
    assert WebSocketNotification.objects.filter(pk=active.pk).exists()
    assert "Deleted 1 expired WebSocket notification" in out.getvalue()
