"""Scheduled range credential rotation: due selection, fencing, and receipts."""

from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.utils import timezone

from tests.cms.test_runtime_plugins import tenant
from tests.engine.services.test_disposable_workers import apparatus, create
from tests.engine.services.test_raes_range import _create_raes_range, make_compiled_plan

__all__ = ["apparatus", "tenant"]
pytestmark = pytest.mark.django_db


@pytest.fixture
def ready_ec2_range(settings, django_user_model):
    """A ready native EC2 RAES range on the incumbent workspace path."""
    from engine.models import Range
    from shared.range_instantiation_policy import InstantiationPurpose, evaluate_range_backend_admission

    settings.CLOUD_PROVIDER = "aws"
    settings.LOCAL_PROVISIONER = None
    settings.ENGINE_TASK_CLUSTER = ""
    settings.ENGINE_ECS_CLUSTER_ARN = ""
    user = django_user_model.objects.create_user(username="rotation@example.com", email="rotation@example.com")
    request_id = uuid4()
    _create_raes_range(
        request_id=request_id,
        user_id=user.id,
        compiled_plan=make_compiled_plan(),
        backend_admission=evaluate_range_backend_admission("ec2", InstantiationPurpose.LIVE_FIRE),
    )
    now = timezone.now()
    Range.objects.filter(request__request_id=request_id).update(status="ready", ready_at=now - timedelta(days=31))
    settings.ENGINE_TASK_CLUSTER = "synthetic-jobs"
    settings.ENGINE_TASK_DEFINITION = "example.test/provisioner@sha256:" + "1" * 64
    return SimpleNamespace(range=Range.objects.get(request__request_id=request_id), now=now)


def _queued(runtime):
    from engine.models import ProvisionerLaunchIntent, RangeCredentialRotation

    row = RangeCredentialRotation.objects.get(range=runtime)
    return row, ProvisionerLaunchIntent.objects.get(operation_id=row.provisioner_operation_id)


def test_a_due_range_queues_one_rotation_with_its_raes_projection(ready_ec2_range):
    from engine.launch_commands import command_from_payload, validate_provisioner_command
    from engine.models import OperationInput
    from engine.services._range_credential_queue import queue_due_range_credential_rotations
    from shared.range_credentials import parse_rotation_input

    assert queue_due_range_credential_rotations(now=ready_ec2_range.now) == 1
    row, intent = _queued(ready_ec2_range.range)
    command = command_from_payload({**intent.payload, "operation_id": str(intent.operation_id)})
    assert command[:2] == ["range-credentials", "rotate"]
    assert validate_provisioner_command(command)["rotation_id"] == str(row.pk)
    stored = parse_rotation_input(OperationInput.objects.get(operation_id=intent.operation_id).envelope["payload"])
    assert stored.range_request_id == ready_ec2_range.range.request.request_id
    assert stored.raes_input["range_backend"] == "ec2"
    # A range without principal custody records no authority (incumbent path).
    assert intent.authority_kind == ""
    # An unfinished rotation is never queued twice.
    assert queue_due_range_credential_rotations(now=ready_ec2_range.now) == 0


def test_only_due_ready_ec2_ranges_rotate(ready_ec2_range):
    from engine.models import Range, RangeCredentialRotation
    from engine.services._range_credential_queue import queue_due_range_credential_rotations

    Range.objects.filter(pk=ready_ec2_range.range.pk).update(ready_at=ready_ec2_range.now - timedelta(days=29))
    assert queue_due_range_credential_rotations(now=ready_ec2_range.now) == 0
    Range.objects.filter(pk=ready_ec2_range.range.pk).update(
        ready_at=ready_ec2_range.now - timedelta(days=31), range_backend="gce"
    )
    assert queue_due_range_credential_rotations(now=ready_ec2_range.now) == 0
    Range.objects.filter(pk=ready_ec2_range.range.pk).update(range_backend="ec2", status="paused")
    assert queue_due_range_credential_rotations(now=ready_ec2_range.now) == 0
    assert not RangeCredentialRotation.objects.exists()


def test_dispatch_authorization_requires_the_current_operation_and_a_ready_range(ready_ec2_range):
    from engine.models import Range
    from engine.services._range_credential_queue import queue_due_range_credential_rotations
    from engine.services._range_credentials import authorize_rotation_operation

    queue_due_range_credential_rotations(now=ready_ec2_range.now)
    _row, intent = _queued(ready_ec2_range.range)
    authorize_rotation_operation(intent.payload, intent.operation_id)
    with pytest.raises(PermissionError):
        authorize_rotation_operation(intent.payload, uuid4())
    Range.objects.filter(pk=ready_ec2_range.range.pk).update(status="destroying")
    with pytest.raises(PermissionError):
        authorize_rotation_operation(intent.payload, intent.operation_id)


def _deliver(row, intent, step, kind, payload):
    """Append one provisioner result through the real inbox and apply it."""
    from engine.models import OperationResultInbox
    from engine.services import apply_pending_operation_results
    from shared.operation_envelope import build_operation_envelope, canonical_payload_digest

    envelope = build_operation_envelope(
        operation_id=intent.operation_id,
        request_id=row.generation,
        resource="range-credentials",
        operation="rotate",
        payload=payload,
    )
    result = OperationResultInbox.objects.create(
        operation_id=intent.operation_id,
        request_id=row.generation,
        resource="range-credentials",
        operation="rotate",
        contract_version=envelope["contract_version"],
        result_kind=kind,
        result_step=step,
        result_identity=str(uuid4()),
        payload_digest=canonical_payload_digest(payload),
        envelope=envelope,
    )
    assert apply_pending_operation_results() == 1
    result.refresh_from_db()
    return result


def test_receipts_apply_only_to_the_current_rotation_and_failure_queues_again(ready_ec2_range):
    from engine.services._range_credential_queue import queue_due_range_credential_rotations
    from engine.services._range_credentials import apply_rotation_result

    queue_due_range_credential_rotations(now=ready_ec2_range.now)
    row, intent = _queued(ready_ec2_range.range)
    stale = SimpleNamespace(operation_id=uuid4(), request_id=row.generation, result_kind="TERMINAL_SUCCESS")
    assert apply_rotation_result(stale, {"rotation_id": str(row.pk), "rotated": 5})[0] == "REJECTED_STALE"

    failure = {"reason_code": "cloud_operation_failed", "diagnostic": "Range credential rotation failed"}
    assert _deliver(row, intent, "range_credentials_failed", "TERMINAL_FAILURE", failure).disposition == "APPLIED"
    row.refresh_from_db()
    assert row.operation_failed and row.rotated_at is None
    # A failed rotation leaves the credentials due, so a later pass queues it again.
    assert queue_due_range_credential_rotations(now=ready_ec2_range.now) == 1
    row, intent = _queued(ready_ec2_range.range)
    receipt = {"rotation_id": str(row.pk), "rotated": 5}
    assert _deliver(row, intent, "range_credentials_rotated", "TERMINAL_SUCCESS", receipt).disposition == "APPLIED"
    row.refresh_from_db()
    assert row.rotated_at is not None and not row.operation_failed
    assert queue_due_range_credential_rotations(now=ready_ec2_range.now + timedelta(days=1)) == 0
    assert queue_due_range_credential_rotations(now=row.rotated_at + timedelta(days=30)) == 1


@pytest.mark.postgres
def test_maintenance_authority_follows_the_range_admission_and_unchanged_custody(apparatus):
    from engine.models import DisposableWorker, ProvisionerLaunchIntent, Range
    from engine.services._launch_authority.maintenance import (
        assert_maintenance_authority,
        prepare_maintenance_authority,
    )

    worker = DisposableWorker.objects.get(pk=create(apparatus).worker_id)
    runtime = Range.objects.select_related("request").get(pk=worker.range_id)
    fields = prepare_maintenance_authority(runtime)
    assert fields["authority_kind"] == "maintenance"
    assert fields["initiating_principal_uuid"] == apparatus.credential.principal.uuid
    payload = {"version": 1, "resource": "range-credentials", "operation": "rotate", "request_id": str(uuid4())}
    assert_maintenance_authority(ProvisionerLaunchIntent(payload=payload, **fields), runtime)
    with pytest.raises(ValueError, match="Maintenance"):
        assert_maintenance_authority(
            ProvisionerLaunchIntent(payload=payload, **{**fields, "authority_binding_digest": "sha256:" + "0" * 64}),
            runtime,
        )
    with pytest.raises(ValueError, match="Maintenance"):
        assert_maintenance_authority(
            ProvisionerLaunchIntent(payload={**payload, "resource": "raes-range"}, **fields), runtime
        )
    # A custody change (here, a different owner) invalidates the recorded authority.
    runtime.owner_principal_uuid = uuid4()
    with pytest.raises(ValueError, match="Maintenance"):
        assert_maintenance_authority(ProvisionerLaunchIntent(payload=payload, **fields), runtime)


def test_has_legacy_non_raes_aws_ranges_detects_non_ec2_and_skips_non_aws(ready_ec2_range, settings):
    """Non-AWS returns False; active EC2 RAES returns False; active non-EC2 AWS returns True."""
    from engine.models import Range
    from engine.services._range_credential_queue import has_legacy_non_raes_aws_ranges

    assert has_legacy_non_raes_aws_ranges() is False
    Range.objects.filter(pk=ready_ec2_range.range.pk).update(range_backend="gce")
    assert has_legacy_non_raes_aws_ranges() is True
    settings.CLOUD_PROVIDER = "gcp"
    assert has_legacy_non_raes_aws_ranges() is False


def test_immediate_queue_and_status_track_ready_range_lifecycle(ready_ec2_range, settings):
    """Immediate rotation queues eligible ranges once, tracks pending/failed/succeeded, and respects limit."""
    from engine.models import RangeCredentialRotation
    from engine.services._range_credential_queue import (
        queue_ready_range_credential_rotations,
        range_credential_rotations_status,
    )

    since = ready_ec2_range.now
    assert range_credential_rotations_status(since) == "pending"
    assert queue_ready_range_credential_rotations(limit=0, since=since) == 0
    assert queue_ready_range_credential_rotations(since=since) == 1
    assert queue_ready_range_credential_rotations(since=since) == 0
    assert range_credential_rotations_status(since) == "pending"

    row, intent = _queued(ready_ec2_range.range)
    failure = {"reason_code": "cloud_operation_failed", "diagnostic": "Range credential rotation failed"}
    assert _deliver(row, intent, "range_credentials_failed", "TERMINAL_FAILURE", failure).disposition == "APPLIED"
    assert range_credential_rotations_status(since) == "failed"

    assert queue_ready_range_credential_rotations(since=since) == 1
    row, intent = _queued(ready_ec2_range.range)
    receipt = {"rotation_id": str(row.pk), "rotated": 5}
    assert _deliver(row, intent, "range_credentials_rotated", "TERMINAL_SUCCESS", receipt).disposition == "APPLIED"
    row = RangeCredentialRotation.objects.get(pk=row.pk)
    assert row.rotated_at is not None
    assert queue_ready_range_credential_rotations(since=row.rotated_at) == 0
    assert range_credential_rotations_status(row.rotated_at) == "succeeded"
    assert range_credential_rotations_status(row.rotated_at + timedelta(seconds=1)) == "pending"

    settings.CLOUD_PROVIDER = "gcp"
    assert range_credential_rotations_status(row.rotated_at + timedelta(days=1)) == "succeeded"
