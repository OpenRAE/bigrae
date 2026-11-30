"""Notification wave flows: scheduling fix, milestone emails, realtime bus (CTF-801..805)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from ctf.enums import NotificationStatus, NotificationType
from ctf.models import CTFNotification, CTFParticipant, CTFScheduledTask
from tests.ctf._api_flow_helpers import call_json

pytestmark = pytest.mark.django_db


def _register(event, name, user=None):
    return CTFParticipant.objects.create(
        event=event,
        user=user,
        email=f"{name}@test.com",
        name=name,
        status="active",
        registered_at=timezone.now(),
    )


class TestScheduledAnnouncements:
    def test_legacy_schedule_is_retired(self, ctf_event_active, authenticated_organizer_client):
        response = call_json(
            authenticated_organizer_client,
            "post",
            "api_notification_list",
            kwargs={"event_id": ctf_event_active.pk},
            body={"subject": "Notice", "body": "Content"},
        )
        assert response.status_code == 410
        assert not CTFScheduledTask.objects.filter(task_type="send_notification").exists()


class TestParticipantAnnouncementFeed:
    def test_feed_lists_sent_only(self, ctf_event_active, participant_user):
        from management.services import set_active_ctf_event

        _register(ctf_event_active, "feed-reader", user=participant_user)
        set_active_ctf_event(participant_user, ctf_event_active.pk)
        CTFNotification.objects.create(
            event=ctf_event_active,
            created_by=ctf_event_active.created_by,
            notification_type="announcement",
            subject="Visible",
            body="sent body",
            status="sent",
        )
        CTFNotification.objects.create(
            event=ctf_event_active,
            notification_type=NotificationType.ANNOUNCEMENT.value,
            subject="Hidden draft",
            body="draft body",
            status=NotificationStatus.DRAFT.value,
            created_by=ctf_event_active.created_by,
        )

        client = Client()
        client.force_login(participant_user)
        resp = call_json(client, "get", "api_me_announcements")
        assert resp.status_code == 200
        subjects = [a["subject"] for a in resp.json()["announcements"]]
        assert subjects == ["Visible"]


class TestMilestoneEmails:
    def test_event_results_are_staged_without_delivery_claim(self, ctf_event_active, settings):
        settings.EMAIL_DELIVERY_AVAILABLE = False
        from ctf.models import CommunicationCampaign, CommunicationIntent
        from ctf.services.notification.delivery_milestones import send_event_results

        result = send_event_results(ctf_event_active.pk)
        assert result["outcome"] == "channel_unavailable"
        assert CommunicationCampaign.objects.get().channels == ["email"]
        assert not CommunicationIntent.objects.exists()
        assert not CTFNotification.objects.exists()

    def test_complete_event_triggers_results(self, ctf_event_active, monkeypatch):
        from ctf.services.event._lifecycle import complete_event

        calls = []
        monkeypatch.setattr("ctf.services.event._lifecycle.send_event_results", lambda event_id: calls.append(event_id))
        ctf_event_active.event_end = timezone.now() - timedelta(minutes=1)
        ctf_event_active.save(update_fields=["event_end", "updated_at"])
        assert complete_event(ctf_event_active) is True
        assert calls == [ctf_event_active.pk]

    def test_range_ready_fires_once_per_transition(self, ctf_event_active, monkeypatch):
        from ctf.services.range.status import get_range_status

        participant = _register(ctf_event_active, "racer")
        participant.range_instance_id = 42
        participant.range_status = "provisioning"
        participant.save(update_fields=["range_instance_id", "range_status"])

        monkeypatch.setattr("ctf.bridges.cms_get_range_status", lambda _rid: "ready")
        monkeypatch.setattr("ctf.bridges.cms_has_openvpn_profile", lambda _u, _r: False)

        get_range_status(participant.pk)
        get_range_status(participant.pk)

        from ctf.models import CommunicationCampaign

        assert CommunicationCampaign.objects.filter(title="Your range is ready").count() == 1

    def test_event_results_release_email_work_when_email_is_available(self, ctf_event_active, mailoutbox):
        from ctf.models import CommunicationIntent, DeliveryAttempt
        from ctf.services.notification.delivery_milestones import send_event_results

        _register(ctf_event_active, "results")
        result = send_event_results(ctf_event_active.pk)

        assert result["outcome"] == "accepted"
        intent = CommunicationIntent.objects.get(pk=result["intent_id"])
        assert intent.delivery_state == "pending"
        assert DeliveryAttempt.objects.filter(intent=intent, channel="email").count() == 1
        assert mailoutbox == []  # admission only; the worker sends

    def test_participant_provision_failure_email(self, ctf_event_active, settings):
        settings.EMAIL_DELIVERY_AVAILABLE = False
        from ctf.services.notification.delivery_milestones import notify_participant_provision_failure

        participant = _register(ctf_event_active, "unlucky")
        assert notify_participant_provision_failure(participant.pk)["outcome"] == "channel_unavailable"
        assert not CTFNotification.objects.exists()


class TestRealtimeBus:
    def test_live_hint_creates_rows_only_for_named_recipients(self, ctf_event_active, participant_user, settings):
        from ctf.enums import LiveNotificationKind
        from ctf.services.notification.realtime import publish_live_hint
        from shared.models import WebSocketNotification

        settings.WEBSOCKET_NOTIFICATIONS_ENABLED = True
        _register(ctf_event_active, "watcher", user=participant_user)

        publish_live_hint(
            ctf_event_active, LiveNotificationKind.RANGE_READY, recipient_ids=[participant_user.pk], occurrence="1"
        )

        rows = WebSocketNotification.objects.filter(topic=f"ctf:event:{ctf_event_active.pk}")
        assert set(rows.values_list("recipient_id", flat=True)) == {participant_user.pk}
        assert all(row.payload == {"kind": "range_ready"} for row in rows)

    def test_live_hint_noops_when_disabled(self, ctf_event_active, participant_user, settings):
        from ctf.enums import LiveNotificationKind
        from ctf.services.notification.realtime import publish_live_hint
        from shared.models import WebSocketNotification

        settings.WEBSOCKET_NOTIFICATIONS_ENABLED = False
        publish_live_hint(
            ctf_event_active, LiveNotificationKind.RANGE_READY, recipient_ids=[participant_user.pk], occurrence="1"
        )
        assert not WebSocketNotification.objects.exists()

    def test_subscription_authorization(
        self,
        ctf_event_active,
        participant_user,
        organizer_user,
        django_user_model,
        live_session_credential,
        monkeypatch,
    ):
        from ctf.services.notification.realtime import _can_subscribe, event_topic
        from shared.authorization import AuthorizationDecision, DecisionKind, configured_authorization_provider

        _register(ctf_event_active, "member", user=participant_user)
        stranger = django_user_model.objects.create_user(username="s@test.com", email="s@test.com")
        topic = event_topic(ctf_event_active.pk)
        organizer_proof = live_session_credential(organizer_user)

        assert _can_subscribe(organizer_proof, topic) is True
        assert _can_subscribe(live_session_credential(participant_user), topic) is True
        assert _can_subscribe(live_session_credential(stranger), topic) is False

        # Keep the same live proof and owner; revoke only native read policy (#2617).
        provider = configured_authorization_provider()
        check = provider.check
        checked = []

        def deny_current_grant(request):
            if request.action == "event.read" and request.principal == organizer_proof.principal:
                checked.append(request)
                return AuthorizationDecision(DecisionKind.DENIED, "policy_denied")
            return check(request)

        monkeypatch.setattr(provider, "check", deny_current_grant)
        assert _can_subscribe(organizer_proof, topic) is False
        assert checked
        assert _can_subscribe(live_session_credential(participant_user), topic) is True
