"""Tests for CTF scheduler handlers (CTF-1004, CTF-1005)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

# Opaque #1325 workspace scope binding (ADR-046-R3). These suites do not
# exercise tenancy; a fixed scalar stands in for the value the CMS launch
# facade resolves in production.
_WORKSPACE_ID = 1


@pytest.fixture
def scheduled_task():
    """Mock CTFScheduledTask for event start/end."""
    task = MagicMock()
    task.event_id = uuid4()
    task.event = MagicMock()
    task.event.pk = task.event_id
    task.event.auto_cleanup = False
    task.metadata = {}
    return task


def _due_event_end_task(event):
    from django.utils import timezone

    from ctf.enums import ScheduledTaskStatus, ScheduledTaskType
    from ctf.models import CTFScheduledTask

    event.event_start = timezone.now() - timedelta(hours=2)
    event.event_end = timezone.now() - timedelta(minutes=1)
    event.save(update_fields=["event_start", "event_end", "updated_at"])
    return CTFScheduledTask.objects.create(
        event=event,
        task_type=ScheduledTaskType.EVENT_END.value,
        scheduled_for=event.event_end,
        status=ScheduledTaskStatus.PENDING.value,
    )


@pytest.mark.django_db
class TestHandleEventEnd:
    """Tests for _handle_event_end scheduler handler."""

    def test_ends_the_event_at_its_scheduled_end(self, ctf_event_active):
        """The automatic end path moves an active event to ended."""
        from ctf.enums import EventStatus
        from ctf.management.commands.run_ctf_scheduler import _handle_event_end

        _handle_event_end(_due_event_end_task(ctf_event_active))

        ctf_event_active.refresh_from_db()
        assert ctf_event_active.status == EventStatus.ENDED.value

    def test_no_end_effects_when_completion_is_refused(self, ctf_event_draft):
        """A refused end leaves the event unchanged and declares no end notice."""
        from ctf.enums import EventStatus
        from ctf.management.commands.run_ctf_scheduler import _handle_event_end
        from ctf.models import CommunicationCampaign

        _handle_event_end(_due_event_end_task(ctf_event_draft))

        ctf_event_draft.refresh_from_db()
        assert ctf_event_draft.status == EventStatus.DRAFT.value
        assert not CommunicationCampaign.objects.filter(target_events=ctf_event_draft).exists()

    def test_event_end_does_not_need_organizer_authority_for_cleanup(self, ctf_event_active):
        """A scheduler end has no credential, so auto-cleanup uses only the server-owned leases."""
        from ctf.enums import EventStatus
        from ctf.management.commands.run_ctf_scheduler import _handle_event_end

        ctf_event_active.auto_cleanup = True
        ctf_event_active.save(update_fields=["auto_cleanup", "updated_at"])

        _handle_event_end(_due_event_end_task(ctf_event_active))

        ctf_event_active.refresh_from_db()
        assert ctf_event_active.status == EventStatus.ENDED.value


@pytest.mark.django_db
def test_legacy_cleanup_task_routes_through_shared_lease_reconciler(scheduled_task, settings):
    from django.contrib.auth import get_user_model
    from django.utils import timezone

    from cms.models import RangeInstance
    from cms.models import Request as CMSRequest
    from ctf.management.commands.run_ctf_scheduler import _handle_cleanup_ranges
    from engine.models import ProvisionerLaunchIntent
    from engine.models import Range as EngineRange
    from engine.models import Request as EngineRequest
    from shared.enums import RangeSource, RequestType, ResourceStatus

    settings.ENGINE_TASK_CLUSTER = "test-namespace"
    settings.ENGINE_TASK_DEFINITION = "test-provisioner:latest"
    user = get_user_model().objects.create_user(username="legacy-lease-cleanup@example.com")
    request_id = uuid4()
    cms_request = CMSRequest.objects.create(
        workspace_id=_WORKSPACE_ID,
        request_id=request_id,
        request_type=RequestType.RANGE.value,
        user=user,
    )
    engine_request = EngineRequest.objects.create(
        request_id=request_id,
        request_type=RequestType.RANGE.value,
        user=user,
    )
    engine_range = EngineRange.objects.create(
        workspace_id=_WORKSPACE_ID,
        request=engine_request,
        user=user,
        status=ResourceStatus.READY.value,
    )
    now = timezone.now()
    instance = RangeInstance.objects.create(
        workspace_id=_WORKSPACE_ID,
        user_id=user.id,
        request=cms_request,
        status=ResourceStatus.READY.value,
        scenario_id="basic",
        range_source=RangeSource.CTF.value,
        expires_at=now - timedelta(minutes=1),
        maximum_expires_at=now,
    )

    _handle_cleanup_ranges(scheduled_task)

    instance = RangeInstance.all_objects.get(pk=instance.pk)
    engine_range.refresh_from_db()
    assert instance.status == ResourceStatus.DESTROYING.value
    assert instance.deleted_at is not None
    assert engine_range.status == ResourceStatus.DESTROYING.value
    assert ProvisionerLaunchIntent.objects.get().payload["operation"] == "destroy"


@pytest.mark.django_db
class TestHandleSendReminder:
    """Tests for _handle_send_reminder scheduler handler (CTF-1005)."""

    @pytest.mark.parametrize(("metadata", "hours_before"), [({"hours_before": 1}, 1), ({}, 24), (None, 24)])
    def test_stages_the_reminder_for_the_task_hours(self, ctf_event, settings, metadata, hours_before):
        """The reminder occurrence uses hours_before from the metadata, or 24 hours."""
        from ctf.management.commands.run_ctf_scheduler import _handle_send_reminder
        from ctf.models import CommunicationCampaign
        from ctf.services.notification._participant import send_reminder

        settings.EMAIL_DELIVERY_AVAILABLE = False
        task = MagicMock(event_id=ctf_event.pk, metadata=metadata)

        _handle_send_reminder(task)

        assert CommunicationCampaign.objects.count() == 1
        assert send_reminder(ctf_event.pk, hours_before=hours_before)["campaign_id"] == str(
            CommunicationCampaign.objects.get().pk
        )


@pytest.mark.django_db
class TestHandleSpinUpRanges:
    """_handle_spin_up_ranges converts the spin-up window, forwards the
    heartbeat to the throttled service, and returns its result so the
    dispatcher can detect interruption. With no unassigned participants the
    throttled loop is a no-op, which keeps this test free of CMS-boundary
    mocking."""

    def test_returns_throttled_result(self, ctf_event, organizer_credential):
        from django.utils import timezone

        from ctf.enums import ScheduledTaskType
        from ctf.management.commands.run_ctf_scheduler import _handle_spin_up_ranges
        from ctf.models import CTFScheduledTask
        from shared.operation_authority import credential_reference_fields

        task = CTFScheduledTask.objects.create(
            event=ctf_event,
            task_type=ScheduledTaskType.SPIN_UP_RANGES.value,
            scheduled_for=timezone.now(),
            **credential_reference_fields(organizer_credential),
        )

        result = _handle_spin_up_ranges(task, shutdown_check=lambda: False, heartbeat=MagicMock())

        assert result["interrupted"] is False
        assert result["total"] == 0


class TestExecuteTaskInterruption:
    """_execute_task settles a task through its claim fence (#2099).

    Completion, requeue, reschedule, and retry/fail are all applied through the
    claim-fenced model methods with the executor's fence token, so a task cancelled
    or reclaimed while its handler ran is never overwritten.
    """

    def _make_task(self):
        task = MagicMock()
        task.task_type = "spin_up_ranges"
        return task

    def test_requeues_on_interrupted_result(self, monkeypatch):
        from ctf.management.commands import run_ctf_scheduler as cmd

        task = self._make_task()
        token = uuid4()

        def handler(_task, shutdown_check=None, heartbeat=None):
            return {"interrupted": True}

        monkeypatch.setitem(cmd.TASK_HANDLERS, "spin_up_ranges", handler)
        cmd.Command()._execute_task(task, token)

        task.requeue_if_claimed.assert_called_once_with(token)
        task.complete_if_claimed.assert_not_called()

    def test_completes_on_normal_result(self, monkeypatch):
        from ctf.management.commands import run_ctf_scheduler as cmd

        task = self._make_task()
        token = uuid4()

        def handler(_task, shutdown_check=None, heartbeat=None):
            return {"interrupted": False}

        monkeypatch.setitem(cmd.TASK_HANDLERS, "spin_up_ranges", handler)
        cmd.Command()._execute_task(task, token)

        task.complete_if_claimed.assert_called_once_with(token)
        task.requeue_if_claimed.assert_not_called()

    def test_completes_on_none_result(self, monkeypatch):
        from ctf.management.commands import run_ctf_scheduler as cmd

        task = self._make_task()
        task.task_type = "event_start"
        token = uuid4()

        def handler(_task, shutdown_check=None, heartbeat=None):
            return None

        monkeypatch.setitem(cmd.TASK_HANDLERS, "event_start", handler)
        cmd.Command()._execute_task(task, token)

        task.complete_if_claimed.assert_called_once_with(token)

    def test_reschedules_when_result_is_not_yet_due(self, monkeypatch):
        from ctf.management.commands import run_ctf_scheduler as cmd

        task = self._make_task()
        token = uuid4()
        when = object()

        def handler(_task, shutdown_check=None, heartbeat=None):
            return {"reschedule_for": when}

        monkeypatch.setitem(cmd.TASK_HANDLERS, "spin_up_ranges", handler)
        cmd.Command()._execute_task(task, token)

        task.reschedule_to_if_claimed.assert_called_once_with(token, when)
        task.complete_if_claimed.assert_not_called()

    def test_retries_or_fails_on_exception(self, monkeypatch):
        """A crashing handler goes through the #526 retry path, fenced on the claim token."""
        from ctf.management.commands import run_ctf_scheduler as cmd

        task = self._make_task()
        token = uuid4()

        def handler(_task, shutdown_check=None, heartbeat=None):
            raise RuntimeError("boom")

        monkeypatch.setitem(cmd.TASK_HANDLERS, "spin_up_ranges", handler)
        cmd.Command()._execute_task(task, token)

        task.retry_or_fail_if_claimed.assert_called_once()
        task.complete_if_claimed.assert_not_called()
        task.requeue_if_claimed.assert_not_called()
