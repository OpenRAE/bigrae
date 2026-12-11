"""Opaque preparation IDs do not confer input, result or admission authority."""

from contextlib import contextmanager
from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.utils import timezone

from engine.models import PreparationAttempt, PreparationOperation
from engine.services import cancel_artifact_preparation, read_preparation_worker_input, record_preparation_worker_result
from engine.services._preparation.worker import attempt_token
from shared.exceptions import ValidationError
from tests.engine.services._preparation_fixtures import request_artifact_preparation
from tests.engine.services.test_preparation_controller import runtime
from tests.engine.services.test_preparation_operations import administrator, grant, installed, operator, package_input

pytestmark = pytest.mark.django_db
__all__ = ["administrator", "grant", "installed", "operator", "runtime"]


@pytest.fixture
def attempt(operator, installed):
    operation = request_artifact_preparation(operator, installed.id, package_input())
    return PreparationAttempt.objects.get(operation_id=operation.id)


def result_for(attempt):
    return {
        "protocol": "shifter.artifact-preparation/v1",
        "attempt_id": str(attempt.id),
        "operation_id": str(attempt.operation_id),
        "input_digest": attempt.input_digest,
        "phase": attempt.phase,
        "status": "failed",
        "failure_code": "input-verification-failed",
        "evidence": {},
    }


def test_correct_attempt_can_read_only_its_immutable_input(attempt):
    envelope = read_preparation_worker_input(attempt.operation_id, attempt_token(attempt))
    assert envelope["input_digest"] == attempt.input_digest
    assert envelope["input"] == attempt.input
    assert envelope["input"]["package"]["package_digest"] == package_input()["package_digest"]
    with pytest.raises(ValidationError):
        read_preparation_worker_input(uuid4(), attempt_token(attempt))
    with pytest.raises(ValidationError):
        read_preparation_worker_input(attempt.operation_id, str(attempt.id))


def test_expired_attempt_cannot_read_or_submit(attempt, monkeypatch):
    future = attempt.expires_at + timedelta(seconds=1)
    monkeypatch.setattr(timezone, "now", lambda: future)
    token = attempt_token(attempt)
    with pytest.raises(ValidationError):
        read_preparation_worker_input(attempt.operation_id, token)
    with pytest.raises(ValidationError):
        record_preparation_worker_result(attempt.operation_id, token, result_for(attempt))
    assert PreparationAttempt.objects.get(pk=attempt.id).result is None


def test_cancellation_revokes_new_work_but_preserves_authenticated_receipt(attempt, operator):
    token = attempt_token(attempt)
    cancel_artifact_preparation(operator, attempt.operation_id)
    with pytest.raises(ValidationError):
        read_preparation_worker_input(attempt.operation_id, token)
    assert record_preparation_worker_result(attempt.operation_id, token, result_for(attempt)) == "received"
    assert PreparationAttempt.objects.get(pk=attempt.id).result == result_for(attempt)
    assert PreparationOperation.objects.get(pk=attempt.operation_id).state == "cancelled"


def test_result_is_an_inbox_receipt_and_does_not_admit_inventory(attempt):
    token = attempt_token(attempt)
    result = result_for(attempt)
    assert record_preparation_worker_result(attempt.operation_id, token, result) == "received"
    assert record_preparation_worker_result(attempt.operation_id, token, result) == "received"
    row = PreparationAttempt.objects.get(pk=attempt.id)
    assert row.result == result
    assert PreparationOperation.objects.get(pk=attempt.operation_id).state == "queued"


def test_conflicting_result_cannot_replace_first_receipt(attempt):
    token = attempt_token(attempt)
    original = result_for(attempt)
    record_preparation_worker_result(attempt.operation_id, token, original)
    conflict = result_for(attempt)
    conflict["failure_code"] = "execution-failed"
    with pytest.raises(ValidationError):
        record_preparation_worker_result(attempt.operation_id, token, conflict)
    assert PreparationAttempt.objects.get(pk=attempt.id).result == original


@pytest.mark.parametrize("field,value", [("phase", "verify-output"), ("input_digest", "sha256:" + "f" * 64)])
def test_worker_cannot_change_its_role_or_immutable_input(attempt, field, value):
    result = result_for(attempt)
    result[field] = value
    with pytest.raises(ValidationError):
        record_preparation_worker_result(attempt.operation_id, attempt_token(attempt), result)
    assert PreparationAttempt.objects.get(pk=attempt.id).result is None


def test_worker_cannot_inject_arbitrary_error_payload(attempt):
    result = result_for(attempt)
    result["failure_code"] = "private registry credential: do not emit"
    with pytest.raises(ValidationError):
        record_preparation_worker_result(attempt.operation_id, attempt_token(attempt), result)
    assert PreparationAttempt.objects.get(pk=attempt.id).result is None


def test_revoked_requester_cannot_continue_private_execution(attempt, operator):
    from management.models import PrincipalSession

    PrincipalSession.objects.filter(credential_uuid=operator.credential_uuid).delete()
    with pytest.raises(ValidationError):
        read_preparation_worker_input(attempt.operation_id, attempt_token(attempt))
    assert (
        record_preparation_worker_result(attempt.operation_id, attempt_token(attempt), result_for(attempt))
        == "received"
    )
    assert PreparationOperation.objects.get(pk=attempt.operation_id).state == "queued"


def test_mutated_grant_cannot_extend_existing_worker_authority(attempt, grant):
    grant.configuration["max_duration_seconds"] = 7200
    grant.save()
    with pytest.raises(ValidationError):
        read_preparation_worker_input(attempt.operation_id, attempt_token(attempt))


def test_cleanup_survives_revocation_but_cannot_change_its_pinned_cloud_scope(attempt, grant, operator):
    from engine.services._preparation.operations import new_preparation_attempt

    cancel_artifact_preparation(operator, attempt.operation_id)
    row = PreparationOperation.objects.get(pk=attempt.operation_id)
    cleanup = new_preparation_attempt(row, "cleanup", evidence={"attempts": [str(attempt.id)]})
    grant.active = False
    grant.save(update_fields=["active"])
    from management.models import PrincipalSession

    PrincipalSession.objects.filter(credential_uuid=operator.credential_uuid).delete()
    token = attempt_token(cleanup)
    assert read_preparation_worker_input(row.id, token)["input"]["grant"]["project_id"] == "test-project"
    changed = cleanup.input
    changed["grant"]["project_id"] = "foreign-project"
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError), transaction.atomic():
        PreparationAttempt.objects.filter(pk=cleanup.id).update(input=changed)
    assert read_preparation_worker_input(row.id, token)["input"]["grant"]["project_id"] == "test-project"


@contextmanager
def _privileged_workload_write():
    """Simulate a database owner who bypasses the attempt workload guard."""
    from django.db import connection

    guard = import_module("engine.migrations.0099_preparation_workload_guards")

    def execute(statement):
        with connection.cursor() as cursor:
            cursor.execute(statement)

    editor = SimpleNamespace(connection=connection, execute=execute)
    guard.remove_guard(None, editor)
    try:
        yield
    finally:
        guard.install_guard(None, editor)


def _rebind_workload(attempt):
    """Replace the pinned native worker identity on the persisted attempt."""
    with _privileged_workload_write():
        PreparationAttempt.objects.filter(pk=attempt.id).update(
            executing_workload={**attempt.executing_workload, "service_account_name": "foreign-worker"}
        )


def test_rebound_executing_workload_cannot_read_input_or_record_a_result(attempt):
    token = attempt_token(attempt)
    assert read_preparation_worker_input(attempt.operation_id, token)["attempt_id"] == str(attempt.id)
    _rebind_workload(attempt)
    with pytest.raises(ValidationError):
        read_preparation_worker_input(attempt.operation_id, token)
    with pytest.raises(ValidationError):
        record_preparation_worker_result(attempt.operation_id, token, result_for(attempt))
    assert PreparationAttempt.objects.get(pk=attempt.id).result_digest == ""


def test_rebound_executing_workload_is_never_dispatched(attempt, runtime):
    controller, task, _observer = runtime
    _rebind_workload(attempt)
    controller.reconcile_preparation(attempt.operation_id)
    assert task.dispatched == []
    row = PreparationOperation.objects.get(pk=attempt.operation_id)
    assert (row.state, row.failure_code) == ("failed", "authorization-revoked")
    assert PreparationAttempt.objects.get(pk=attempt.id).dispatched_at is None


@pytest.mark.parametrize("initiator_revoked", [False, True], ids=["live-initiator", "revoked-initiator"])
def test_retry_reauthorizes_the_original_initiator(attempt, operator, initiator_revoked):
    from django.contrib.auth.models import Permission, User

    from engine.services import retry_artifact_preparation
    from management.models import PrincipalSession
    from tests.engine.services._preparation_fixtures import native_credential

    retrier = User.objects.create_user(username="second-preparation-operator")
    retrier.user_permissions.add(Permission.objects.get(codename="prepare_artifacts"))
    retrier = native_credential(retrier)
    cancel_artifact_preparation(operator, attempt.operation_id)
    PreparationOperation.objects.filter(pk=attempt.operation_id).update(cleanup_pending=False)
    if not initiator_revoked:
        assert retry_artifact_preparation(retrier, attempt.operation_id).state == "queued"
        return
    PrincipalSession.objects.filter(credential_uuid=operator.credential_uuid).delete()
    with pytest.raises(ValidationError):
        retry_artifact_preparation(retrier, attempt.operation_id)
    row = PreparationOperation.objects.get(pk=attempt.operation_id)
    assert (row.state, row.current_attempt_id) == ("cancelled", None)
    assert PreparationAttempt.objects.filter(operation=row).count() == 1
