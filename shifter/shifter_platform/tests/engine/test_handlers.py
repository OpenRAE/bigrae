"""Behavior tests for the Engine SNS notification handlers."""

import json
import logging

import pytest
from django.contrib.auth import get_user_model

from engine.handlers import process_event, process_range_event
from engine.models import Range
from shared.audit import AuditEntityType
from shared.enums import ResourceStatus
from shared.models import AuditLog

# Opaque #1325 workspace scope binding (ADR-046-R3). These suites do not
# exercise tenancy; a fixed scalar stands in for the value the CMS launch
# facade resolves in production.
_WORKSPACE_ID = 1

pytestmark = pytest.mark.django_db

User = get_user_model()


@pytest.fixture
def user(db):
    return User.objects.create_user(username="engine-handlers@example.com", email="engine-handlers@example.com")


def _sns(payload):
    return {"Message": json.dumps(payload)}


def _status_event(range_obj, *, new_status, **extra):
    return _sns(
        {
            "event_type": "range.status.updated",
            "range_id": range_obj.id,
            "user_id": range_obj.user_id,
            "new_status": new_status,
            **extra,
        }
    )


class TestProcessEventRouting:
    def test_status_notification_cannot_change_retained_range(self, user):
        range_obj = Range.objects.create(workspace_id=_WORKSPACE_ID, user=user, status=Range.Status.PENDING)
        process_event(_status_event(range_obj, new_status=ResourceStatus.PROVISIONING.value))
        range_obj.refresh_from_db()
        assert range_obj.status == ResourceStatus.PENDING.value

    def test_ignores_unknown_event_type(self, user):
        range_obj = Range.objects.create(workspace_id=_WORKSPACE_ID, user=user, status=Range.Status.PENDING)
        process_event(_sns({"event_type": "range.unknown", "range_id": range_obj.id, "user_id": user.id}))
        range_obj.refresh_from_db()
        assert range_obj.status == Range.Status.PENDING


class TestParseSnsMessage:
    def test_unwraps_sns_envelope(self):
        from engine.handlers import parse_sns_message

        result = parse_sns_message(_sns({"event_type": "range.status.updated", "range_id": 1}))
        assert result["event_type"] == "range.status.updated"
        assert result["range_id"] == 1

    def test_parses_string_input(self):
        from engine.handlers import parse_sns_message

        result = parse_sns_message(json.dumps(_sns({"event_type": "range.status.updated"})))
        assert result["event_type"] == "range.status.updated"

    def test_handles_non_wrapped_message(self):
        from engine.handlers import parse_sns_message

        assert parse_sns_message({"event_type": "range.status.updated"})["event_type"] == "range.status.updated"


class TestHandleProvisioned:
    """range.provisioned is an audit-trail log only; the provisioner writes the
    instance/subnet state directly, so the handler makes no DB change."""

    def test_logs_but_does_not_modify_range(self, user, caplog):
        range_obj = Range.objects.create(
            workspace_id=_WORKSPACE_ID, user=user, status=Range.Status.PROVISIONING, provisioned_instances=None
        )
        request_id = "req-abc"
        with caplog.at_level(logging.INFO, logger="engine"):
            process_range_event(
                _sns(
                    {
                        "event_type": "range.provisioned",
                        "range_id": range_obj.id,
                        "user_id": user.id,
                        "request_id": request_id,
                    }
                )
            )
        assert request_id in caplog.text
        range_obj.refresh_from_db()
        # No DB mutation: status and provisioned_instances are untouched.
        assert range_obj.status == Range.Status.PROVISIONING
        assert range_obj.provisioned_instances is None

    def test_handles_event_without_range_in_db(self, user, caplog):
        # No matching range_id: handler is a log-only no-op, no exception.
        before = AuditLog.objects.count()
        with caplog.at_level(logging.INFO, logger="engine"):
            process_range_event(_sns({"event_type": "range.provisioned", "range_id": 999999, "user_id": user.id}))
        assert "999999" in caplog.text
        assert AuditLog.objects.count() == before


class TestProcessNgfwEvent:
    """The engine NGFW handler is notification/audit-only: it records one
    AuditLog row for the NGFW lifecycle event.

    An NGFW is identified by UUIDs (app_id / instance_id), while
    AuditLog.entity_id is an integer. The application UUID is therefore the
    opaque audit target and the integer field retains its neutral sentinel.
    """

    def _ngfw_event(self, **extra):
        return _sns(
            {
                "event_type": "ngfw.event",
                "event_id": "evt-ngfw-1",
                "request_id": "req-ngfw-1",
                "instance_id": "11111111-1111-1111-1111-111111111111",
                "app_id": "22222222-2222-2222-2222-222222222222",
                "status": ResourceStatus.READY.value,
                **extra,
            }
        )

    def test_records_audit_row_with_uuid_identifiers(self, user):
        from engine.handlers import process_ngfw_event

        before = AuditLog.objects.count()
        process_ngfw_event(self._ngfw_event())
        assert AuditLog.objects.count() == before + 1

        row = AuditLog.objects.filter(entity_type=AuditEntityType.NGFW).latest("timestamp")
        # entity_id is an int column; the UUID app_id must NOT be jammed into it.
        assert row.entity_id == 0
        assert row.entity_ref == "22222222-2222-2222-2222-222222222222"
        # The UUID identifiers are preserved in the audit state instead.
        assert row.new_state["app_id"] == "22222222-2222-2222-2222-222222222222"
        assert row.new_state["instance_id"] == "11111111-1111-1111-1111-111111111111"
        assert row.new_state["status"] == ResourceStatus.READY.value

    def test_ignores_non_ngfw_event_type(self, user):
        from engine.handlers import process_ngfw_event

        before = AuditLog.objects.count()
        process_ngfw_event(_sns({"event_type": "range.status.updated", "range_id": 1, "user_id": user.id}))
        assert AuditLog.objects.count() == before
