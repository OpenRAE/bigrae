"""Webhook delivery obeys the CTF pinned-destination egress boundary."""

import hashlib
import hmac
from uuid import uuid4

import pytest


def test_product_signature_matches_legacy_signature(monkeypatch):
    from ctf.services import webhook

    captured = []
    monkeypatch.setattr(webhook, "_delivery_is_current", lambda *_args: True)
    monkeypatch.setattr(webhook, "_record_delivery", lambda *_args: None)
    monkeypatch.setattr(webhook, "_post_pinned", lambda _url, _body, headers: captured.append(headers) or 204)
    webhook._deliver_with_retries(uuid4(), "https://hooks.example.test/hook", "test-key", b"{}")
    expected = "sha256=" + hmac.new(b"test-key", b"{}", hashlib.sha256).hexdigest()
    assert captured[0]["X-BigRAE-Signature"] == captured[0]["X-Shifter-Signature"] == expected


def test_webhook_loopback_destination_never_reaches_transport(monkeypatch):
    from ctf.services import webhook

    statuses = []
    monkeypatch.setattr(webhook.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(webhook, "_delivery_is_current", lambda *_args: True)
    monkeypatch.setattr(webhook, "_record_delivery", lambda _pk, status: statuses.append(status))
    monkeypatch.setattr("requests.post", lambda *_args, **_kwargs: pytest.fail("unsafe outbound request"))

    webhook._deliver_with_retries(uuid4(), "https://127.0.0.1/hook", "", b"{}")

    assert statuses == ["failed:blocked_destination"]


def test_webhook_uses_validated_pinned_ip_and_never_follows_redirect(monkeypatch):
    from ctf.services import webhook
    from ctf.validators import _ssrf

    statuses = []
    connections = []

    class FakeConnection:
        def request(self, method, path, *, body, headers):
            assert method == "POST"
            assert path == "/hook?phase=one"
            assert body == b"{}"
            assert headers["Content-Type"] == "application/json"

        def getresponse(self):
            return type("Response", (), {"status": 302})()

        def close(self):
            pass

    def build_connection(**kwargs):
        connections.append(kwargs)
        return FakeConnection()

    monkeypatch.setattr(_ssrf, "_resolve_and_validate", lambda hostname, port: ["8.8.8.8"])
    monkeypatch.setattr(_ssrf, "_build_https_connection", build_connection)
    monkeypatch.setattr(webhook.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(webhook, "_delivery_is_current", lambda *_args: True)
    monkeypatch.setattr(webhook, "_record_delivery", lambda _pk, status: statuses.append(status))
    monkeypatch.setattr("requests.post", lambda *_args, **_kwargs: pytest.fail("unvalidated outbound request"))

    webhook._deliver_with_retries(uuid4(), "https://hooks.example.test/hook?phase=one", "", b"{}")

    assert len(connections) == 3
    assert all(item["hostname"] == "hooks.example.test" and item["pinned_ip"] == "8.8.8.8" for item in connections)
    assert statuses == ["failed:302"]


@pytest.mark.django_db
def test_webhook_creation_rejects_private_destination(ctf_event):
    from ctf.exceptions import CTFValidationError
    from ctf.models import CTFWebhook
    from ctf.services.webhook import create_event_webhook

    with pytest.raises(CTFValidationError):
        create_event_webhook(
            ctf_event,
            url="https://127.0.0.1/hook",
            secret="",
            subscribed_events=["flag_solve"],
            actor_id=ctf_event.created_by_id,
        )
    assert not CTFWebhook.objects.filter(event=ctf_event).exists()


@pytest.mark.django_db
def test_non_ascii_secret_is_compared_in_constant_time_without_error(ctf_event):
    from ctf.models import CTFWebhook
    from ctf.services import webhook

    hook = CTFWebhook.objects.create(
        event=ctf_event,
        url="https://hooks.example.test/hook",
        secret="synthétique-clé",
        subscribed_events=["flag_solve"],
    )

    assert webhook._delivery_is_current(hook.pk, hook.url, "synthétique-clé", "flag_solve") is True
    assert webhook._delivery_is_current(hook.pk, hook.url, "synthétique-autre", "flag_solve") is False


@pytest.mark.django_db
def test_unexpected_delivery_error_is_recorded_on_the_webhook(ctf_event):
    from ctf.models import CTFWebhook
    from ctf.services import webhook

    hook = CTFWebhook.objects.create(event=ctf_event, url="https://hooks.example.test/hook", subscribed_events=[])
    # A stored host with a DNS label longer than 63 characters makes socket.getaddrinfo
    # raise UnicodeError (IDNA encoding). That error is not a transport error.
    unusable_url = f"https://{'a' * 64}.example.test/hook"
    CTFWebhook.objects.filter(pk=hook.pk).update(url=unusable_url)

    webhook._deliver_with_retries(hook.pk, unusable_url, "", b"{}")

    hook.refresh_from_db()
    assert hook.last_status == "failed"


@pytest.mark.django_db
def test_revoked_or_changed_webhook_cancels_queued_delivery(ctf_event, monkeypatch):
    from ctf.models import CTFWebhook
    from ctf.services import webhook

    hook = CTFWebhook.objects.create(
        event=ctf_event,
        url="https://hooks.example.test/one",
        secret="synthetic-key",
        subscribed_events=["flag_solve"],
    )
    monkeypatch.setattr(webhook, "_post_pinned", lambda *_args: pytest.fail("revoked send reached transport"))
    monkeypatch.setattr(webhook.time, "sleep", lambda _seconds: None)

    hook.active = False
    hook.save(update_fields=["active"])
    webhook._deliver_with_retries(hook.pk, hook.url, hook.secret, b"{}", "flag_solve")
    hook.refresh_from_db()
    assert hook.last_status == "failed:revoked"

    hook.active = True
    hook.url = "https://hooks.example.test/two"
    hook.save(update_fields=["active", "url"])
    webhook._deliver_with_retries(hook.pk, "https://hooks.example.test/one", hook.secret, b"{}", "flag_solve")
    hook.refresh_from_db()
    assert hook.last_status == "failed:revoked"

    hook.subscribed_events = ["event_state_change"]
    hook.save(update_fields=["subscribed_events"])
    webhook._deliver_with_retries(hook.pk, hook.url, hook.secret, b"{}", "flag_solve")
    hook.refresh_from_db()
    assert hook.last_status == "failed:revoked"


class _RecordingExecutor:
    """Record webhook deliveries handed to the delivery thread pool."""

    def __init__(self) -> None:
        self.submitted: list[tuple] = []

    def submit(self, fn, *args):
        self.submitted.append(args)


class _OuterRollback(Exception):
    """Abort the transaction that surrounds an organizer approval."""


@pytest.fixture
def registration_webhook(ctf_event, monkeypatch):
    from ctf.models import CTFPublicRegistrationRequest, CTFWebhook
    from ctf.services import webhook

    hook = CTFWebhook.objects.create(
        event=ctf_event,
        url="https://hooks.example.test/registered",
        secret="synthetic-key",
        subscribed_events=["participant_registered"],
    )
    executor = _RecordingExecutor()
    monkeypatch.setattr(webhook, "_executor", executor)
    request_row = CTFPublicRegistrationRequest.objects.create(
        event=ctf_event, name="ada-lovelace", email="ada@example.com"
    )
    return hook, executor, request_row


@pytest.mark.django_db
def test_rolled_back_registration_approval_queues_no_webhook_delivery(
    registration_webhook, ctf_event, organizer_user, django_capture_on_commit_callbacks
):
    from django.db import transaction

    from ctf.models import CTFParticipant
    from ctf.services.public_registration import approve_public_registration_request

    _hook, executor, request_row = registration_webhook

    with (
        django_capture_on_commit_callbacks(execute=True),
        pytest.raises(_OuterRollback),
        transaction.atomic(),
    ):
        approve_public_registration_request(request_row.pk, actor_id=organizer_user.pk)
        raise _OuterRollback

    assert not CTFParticipant.objects.filter(event=ctf_event, email="ada@example.com").exists()
    assert executor.submitted == []


@pytest.mark.django_db
def test_committed_registration_approval_queues_webhook_delivery_after_commit(
    registration_webhook, organizer_user, django_capture_on_commit_callbacks
):
    from ctf.services.public_registration import approve_public_registration_request

    hook, executor, request_row = registration_webhook

    with django_capture_on_commit_callbacks(execute=True):
        approve_public_registration_request(request_row.pk, actor_id=organizer_user.pk)
        assert executor.submitted == []

    assert [args[:3] for args in executor.submitted] == [(hook.pk, hook.url, hook.secret)]
    assert executor.submitted[0][4] == "participant_registered"


@pytest.mark.django_db
def test_queue_failure_after_commit_does_not_fail_the_committed_action(
    registration_webhook, organizer_user, django_capture_on_commit_callbacks, monkeypatch
):
    from django.db import transaction

    from ctf.models import CTFParticipant
    from ctf.services import webhook
    from ctf.services.public_registration import approve_public_registration_request

    _hook, executor, request_row = registration_webhook
    later = []

    def refuse(*_args):
        raise RuntimeError("synthetic executor shutdown")

    monkeypatch.setattr(executor, "submit", refuse)
    with django_capture_on_commit_callbacks(execute=True):
        approve_public_registration_request(request_row.pk, actor_id=organizer_user.pk)
        transaction.on_commit(lambda: later.append("ran"))

    assert CTFParticipant.objects.filter(email="ada@example.com").exists()
    assert later == ["ran"]
    assert webhook._executor is executor


@pytest.mark.postgres
@pytest.mark.django_db
def test_failed_subscription_lookup_does_not_abort_the_approval_transaction(
    registration_webhook, organizer_user, django_capture_on_commit_callbacks, monkeypatch
):
    from django.db import connection

    from ctf.models import CTFParticipant, CTFPublicRegistrationRequest, CTFWebhook
    from ctf.services.public_registration import approve_public_registration_request

    _hook, executor, request_row = registration_webhook

    def failing_lookup(*_args, **_kwargs):
        # A statement error aborts the open PostgreSQL transaction unless a savepoint contains it.
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 / 0")

    monkeypatch.setattr(CTFWebhook.objects, "filter", failing_lookup)
    with django_capture_on_commit_callbacks(execute=True):
        approve_public_registration_request(request_row.pk, actor_id=organizer_user.pk)

    assert CTFParticipant.objects.filter(email="ada@example.com").exists()
    assert CTFPublicRegistrationRequest.objects.get(pk=request_row.pk).disposition == "approved"
    assert executor.submitted == []
