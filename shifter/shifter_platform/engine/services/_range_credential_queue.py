"""Schedule per-range access credential rotations on the provisioner."""

from __future__ import annotations

import logging
from datetime import datetime
from hashlib import sha256
from uuid import UUID, uuid4

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from engine.ecs._workload import provisioner_workload_from_payload
from engine.models import (
    OperationInput,
    OperationResultDisposition,
    OperationResultInbox,
    ProvisionerLaunchIntent,
    ProvisionerLaunchStatus,
    Range,
    RangeCredentialRotation,
)
from engine.services._launch.operation_inputs import _raes_input_payload
from engine.services._launch_authority.authority import authority_envelope_fields
from engine.services._launch_authority.maintenance import prepare_maintenance_authority
from engine.services._range_credentials import _audit
from shared.operation_envelope import build_operation_envelope
from shared.raes.runtime_target import is_raes_provisioning_plan
from shared.range_credentials import RESOURCE, ROTATION_INTERVAL, RangeCredentialRotationInput

logger = logging.getLogger("engine.services._range_credentials")
_UNAVAILABLE = "Range credential rotation unavailable"
_OPERATION = "rotate"
_BACKEND = "ec2"


def _payload(row: RangeCredentialRotation) -> dict[str, object]:
    """Return the canonical launch payload of one rotation."""
    return {
        "version": 1,
        "resource": RESOURCE,
        "operation": _OPERATION,
        "request_id": str(row.generation),
        "rotation_id": str(row.pk),
    }


def _operation_finished(operation_id: UUID) -> bool:
    """An operation ends with an applied terminal result or exhausted dispatch."""

    intent = ProvisionerLaunchIntent.objects.filter(operation_id=operation_id).first()
    if intent is None or intent.status == ProvisionerLaunchStatus.DLQ:
        return True
    return OperationResultInbox.objects.filter(
        operation_id=operation_id,
        disposition=OperationResultDisposition.APPLIED,
        result_kind__in=("TERMINAL_SUCCESS", "TERMINAL_FAILURE"),
    ).exists()


def _eligible(runtime: Range) -> bool:
    """Only a ready native EC2 RAES range on an AWS deployment rotates."""

    return (
        str(getattr(settings, "CLOUD_PROVIDER", "")).lower() == "aws"
        and runtime.status == Range.Status.READY
        and runtime.range_backend == _BACKEND
        and runtime.request is not None
        and is_raes_provisioning_plan(runtime.range_config)
    )


def _due(runtime: Range, row: RangeCredentialRotation | None, now: datetime) -> bool:
    """Credentials are due once their last rotation, or the range's readiness, is old enough."""
    if (
        row is not None
        and row.provisioner_operation_id is not None
        and not _operation_finished(row.provisioner_operation_id)
    ):
        return False
    since = (row.rotated_at if row is not None else None) or runtime.ready_at
    return since is not None and now - since >= ROTATION_INTERVAL


def queue_due_range_credential_rotations(*, limit: int = 3, now: datetime | None = None) -> int:
    """Queue at most ``limit`` due rotations; one range's refusal never stops the pass."""

    current = now or timezone.now()
    queued = 0
    candidates = (
        Range.objects.filter(
            status=Range.Status.READY, range_backend=_BACKEND, ready_at__lte=current - ROTATION_INTERVAL
        )
        .select_related("request", "credential_rotation")
        .order_by("ready_at")
    )
    for runtime in candidates.iterator():
        if queued >= max(limit, 0):
            break
        row = getattr(runtime, "credential_rotation", None)
        if not _eligible(runtime) or not _due(runtime, row, current):
            continue
        try:
            if queue_range_credential_rotation(runtime.pk, now=current):
                queued += 1
        except Exception as exc:  # noqa: BLE001  # one refused range must not stop the launcher loop
            logger.warning(
                "Range credential rotation not queued range_id=%s exc_type=%s", runtime.pk, type(exc).__name__
            )
    return queued


def has_legacy_non_raes_aws_ranges() -> bool:
    """Return True if any active AWS range does not use native EC2 RAES rotation."""
    if str(getattr(settings, "CLOUD_PROVIDER", "")).lower() != "aws":
        return False
    active = Range.objects.filter(
        status__in=(Range.Status.PENDING, Range.Status.PROVISIONING, Range.Status.READY)
    ).only("range_backend", "range_config")
    return any(
        runtime.range_backend != _BACKEND or not is_raes_provisioning_plan(runtime.range_config)
        for runtime in active.iterator()
    )


def _rotation_in_flight(row: RangeCredentialRotation | None) -> bool:
    """Return True if a range rotation row has an unfinished provisioner operation."""
    return (
        row is not None
        and row.provisioner_operation_id is not None
        and not _operation_finished(row.provisioner_operation_id)
    )


def _should_queue_immediate_rotation(
    runtime: Range,
    row: RangeCredentialRotation | None,
    since: datetime | None,
) -> bool:
    """Return True if a locked ready range should receive an immediate rotation."""
    if not _eligible(runtime) or _rotation_in_flight(row):
        return False
    return not (since is not None and row is not None and row.rotated_at is not None and row.rotated_at >= since)


def queue_ready_range_credential_rotations(*, limit: int | None = None, since: datetime | None = None) -> int:
    """Queue immediate live DC/guest credential rotation for ready native EC2 RAES ranges.

    Skips the 30-day interval check while still refusing ranges with an in-flight
    rotation operation or already rotated at/after ``since`` (making retries
    idempotent). When ``limit`` is ``None``, queues every eligible ready range
    exhaustively. Used when ``dc-domain-password`` rotates (#3032).
    """
    queued = 0
    candidates = (
        Range.objects.filter(status=Range.Status.READY, range_backend=_BACKEND)
        .select_related("request", "credential_rotation")
        .order_by("ready_at")
    )
    for runtime in candidates.iterator():
        if limit is not None and queued >= max(limit, 0):
            break
        with transaction.atomic():
            locked = Range.objects.select_for_update(of=("self",)).select_related("request").get(pk=runtime.pk)
            row = RangeCredentialRotation.objects.select_for_update().filter(range=locked).first()
            if not _should_queue_immediate_rotation(locked, row, since):
                continue
            if row is None:
                row = RangeCredentialRotation.objects.create(range=locked)
            _queue(row, locked)
            queued += 1
    return queued


def _classify_range_rotation(runtime: Range, since: datetime) -> str:
    """Classify one ready range's rotation status relative to ``since``."""
    if not _eligible(runtime):
        return "skip"
    row = getattr(runtime, "credential_rotation", None)
    if row is None or _rotation_in_flight(row):
        return "pending"
    if row.operation_failed:
        status = "failed"
    elif row.rotated_at is None or row.rotated_at < since:
        status = "pending"
    else:
        status = "succeeded"
    return status


def range_credential_rotations_status(since: datetime) -> str:
    """Return aggregate completion status for range rotations queued since ``since``.

    Returns ``"pending"`` if any eligible ready range has an active/unapplied
    rotation or has not rotated since ``since``, ``"failed"`` if any recorded
    rotation failed, or ``"succeeded"`` once every ready native EC2 RAES range
    has completed rotation at or after ``since``.
    """
    if str(getattr(settings, "CLOUD_PROVIDER", "")).lower() != "aws":
        return "succeeded"
    statuses = {
        _classify_range_rotation(runtime, since)
        for runtime in Range.objects.filter(status=Range.Status.READY, range_backend=_BACKEND)
        .select_related("request", "credential_rotation")
        .iterator()
    }
    if "failed" in statuses:
        return "failed"
    return "pending" if "pending" in statuses else "succeeded"


def queue_range_credential_rotation(range_id: int, *, now: datetime | None = None) -> bool:
    """Lock the range, recheck that it is due, and queue one rotation."""

    current = now or timezone.now()
    with transaction.atomic():
        runtime = Range.objects.select_for_update(of=("self",)).select_related("request").get(pk=range_id)
        row = RangeCredentialRotation.objects.select_for_update().filter(range=runtime).first()
        if not _eligible(runtime) or not _due(runtime, row, current):
            return False
        if row is None:
            row = RangeCredentialRotation.objects.create(range=runtime)
        _queue(row, runtime)
        return True


def _queue(row: RangeCredentialRotation, runtime: Range) -> None:
    """Commit the launch intent, immutable input, and audit together."""

    if runtime.request is None:
        raise ValueError(_UNAVAILABLE)
    authority = prepare_maintenance_authority(runtime)
    operation_id, intent_id = uuid4(), uuid4()
    payload = _payload(row)
    workload = provisioner_workload_from_payload(payload, operation_id, intent_id)
    intent = ProvisionerLaunchIntent.objects.create(
        operation_id=operation_id,
        intent_id=intent_id,
        idempotency_key=sha256(f"{RESOURCE}:{row.pk}:{operation_id}".encode()).hexdigest(),
        payload=payload,
        task_ref=f"{workload['namespace']}/{workload['job_name']}",
        next_attempt_at=timezone.now(),
        executing_workload=workload,
        **authority,
    )
    value = RangeCredentialRotationInput(
        rotation_id=row.pk,
        generation=row.generation,
        range_request_id=runtime.request.request_id,
        raes_input=_raes_input_payload(runtime, runtime.request),
    )
    envelope = build_operation_envelope(
        operation_id=operation_id,
        request_id=row.generation,
        resource=RESOURCE,
        operation=_OPERATION,
        payload=value.model_dump(mode="json"),
        **authority_envelope_fields(intent),
    )
    OperationInput.objects.create(
        operation_id=operation_id,
        request_id=row.generation,
        resource=RESOURCE,
        operation=_OPERATION,
        contract_version=envelope["contract_version"],
        envelope=envelope,
    )
    row.provisioner_operation_id = operation_id
    row.provisioner_operation = _OPERATION
    row.operation_failed = False
    row.save(update_fields=["provisioner_operation_id", "provisioner_operation", "operation_failed", "updated_at"])
    _audit(runtime, row, "range_credentials_rotation_queued")
