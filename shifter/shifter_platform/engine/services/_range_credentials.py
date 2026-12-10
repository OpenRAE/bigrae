"""Scheduled rotation of per-range access credentials through ``range-credentials rotate``.

The launcher loop queues one rotation for each ready native EC2 range whose
credentials are older than :data:`shared.range_credentials.ROTATION_INTERVAL`.
The provisioner rotates the credentials over its pinned management channel and
returns a count. A rotation never changes the range's lifecycle state, and a
failed rotation is queued again on a later pass.
"""

from __future__ import annotations

import logging
from datetime import datetime
from hashlib import sha256
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from shared.operation_envelope import build_operation_envelope
from shared.range_credentials import (
    OPERATIONS,
    RESOURCE,
    ROTATION_INTERVAL,
    RangeCredentialRotationInput,
    parse_rotation_receipt,
)

if TYPE_CHECKING:
    from engine.models import OperationResultInbox, ProvisionerLaunchIntent, Range, RangeCredentialRotation

logger = logging.getLogger(__name__)

_UNAVAILABLE = "Range credential rotation unavailable"
_OPERATION = "rotate"
#: The only native backend whose provisioner rotates range credentials.
_BACKEND = "ec2"


def validate_rotation_command(command: list[str]) -> dict[str, Any]:
    """Parse only the canonical ``range-credentials rotate`` command."""
    if (
        len(command) != 6
        or command[0] != RESOURCE
        or command[1] not in OPERATIONS
        or command[2] != "--request-id"
        or command[4] != "--rotation-id"
    ):
        raise ValueError(_UNAVAILABLE)
    return {
        "version": 1,
        "resource": RESOURCE,
        "operation": command[1],
        "request_id": str(UUID(command[3])),
        "rotation_id": str(UUID(command[5])),
    }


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
    from engine.models import (
        OperationResultDisposition,
        OperationResultInbox,
        ProvisionerLaunchIntent,
        ProvisionerLaunchStatus,
    )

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
    from engine.models import Range
    from shared.raes.runtime_target import is_raes_provisioning_plan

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
    from engine.models import Range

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


def queue_range_credential_rotation(range_id: int, *, now: datetime | None = None) -> bool:
    """Lock the range, recheck that it is due, and queue one rotation."""
    from engine.models import Range, RangeCredentialRotation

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
    from engine.ecs._workload import provisioner_workload
    from engine.launch_intents import command_from_payload
    from engine.models import OperationInput, ProvisionerLaunchIntent
    from engine.operation_inputs import _raes_input_payload

    from ._launch.authority import authority_envelope_fields
    from ._launch.maintenance_authority import prepare_maintenance_authority

    if runtime.request is None:
        raise ValueError(_UNAVAILABLE)
    authority = prepare_maintenance_authority(runtime)
    operation_id, intent_id = uuid4(), uuid4()
    payload = _payload(row)
    workload = provisioner_workload(
        command_from_payload({**payload, "operation_id": str(operation_id)}), str(intent_id)
    )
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


def _audit(runtime: Range, row: RangeCredentialRotation, context: str) -> None:
    """Record one server-owned rotation event against the range."""
    from shared.audit import AuditAction, AuditActorType, AuditEntityType, AuditEvent, audit_log

    audit_log(
        AuditEvent(
            entity_type=AuditEntityType.RANGE,
            entity_id=runtime.pk,
            entity_ref=str(runtime.cms_range_uuid or ""),
            action=AuditAction.UPDATE,
            actor_type=AuditActorType.SYSTEM,
            actor_id=None,
            new_state={"rotation_uuid": str(row.pk), "operation_uuid": str(row.provisioner_operation_id)},
            context=context,
            request_id=str(row.generation),
        ),
        strict=True,
    )


def validate_rotation_operation(payload: dict[str, Any], operation_id: UUID | str | None) -> RangeCredentialRotation:
    """Fence the rotation generation, current operation, immutable input, and range state."""
    from engine.models import OperationInput, ProvisionerLaunchIntent, Range, RangeCredentialRotation

    from ._launch.authority import assert_input_authority_binding

    row = RangeCredentialRotation.objects.select_related("range__request").get(pk=UUID(str(payload["rotation_id"])))
    if str(row.generation) != payload["request_id"] or payload["operation"] not in OPERATIONS:
        raise ValueError(_UNAVAILABLE)
    if row.range.status != Range.Status.READY:
        raise ValueError("Range credential rotation requires a ready range")
    if operation_id is not None:
        if row.provisioner_operation_id != UUID(str(operation_id)) or row.provisioner_operation != payload["operation"]:
            raise ValueError("Range credential rotation operation changed")
        intent = ProvisionerLaunchIntent.objects.get(operation_id=operation_id)
        stored = OperationInput.objects.get(operation_id=operation_id)
        if intent.payload != payload or stored.envelope["payload"]["rotation_id"] != str(row.pk):
            raise ValueError("Range credential rotation input changed")
        assert_input_authority_binding(stored, intent)
    return row


def authorize_rotation_operation(payload: dict[str, Any], operation_id: UUID | str | None) -> None:
    """Recheck the recorded maintenance authority against unchanged range custody."""
    from engine.models import ProvisionerLaunchIntent

    from ._launch.maintenance_authority import assert_maintenance_authority

    try:
        row = validate_rotation_operation(payload, operation_id)
        if operation_id is not None:
            assert_maintenance_authority(ProvisionerLaunchIntent.objects.get(operation_id=operation_id), row.range)
    except Exception:  # noqa: BLE001  # fail-closed authority check; every failure is one bounded denial
        raise PermissionError(_UNAVAILABLE) from None


def enqueue_interrupted_rotation(_origin: ProvisionerLaunchIntent) -> bool:
    """An interrupted rotation needs no follow-up; the next pass queues it again."""
    return True


def fail_rotation_dispatch(payload: dict[str, Any], operation_id: UUID | str) -> bool:
    """Exhausted dispatch fails only the rotation operation that still owns its generation."""
    from engine.models import RangeCredentialRotation

    rotation_id = payload.get("rotation_id")
    if rotation_id is None:
        return False
    row = (
        RangeCredentialRotation.objects.select_for_update()
        .filter(pk=rotation_id, provisioner_operation_id=operation_id)
        .first()
    )
    if row is None:
        return False
    row.operation_failed = True
    row.save(update_fields=["operation_failed", "updated_at"])
    return True


def apply_rotation_result(result: OperationResultInbox, payload: dict[str, Any]) -> tuple[str, str]:
    """Apply the closed receipt of the exact current rotation."""
    from engine.models import OperationResultDisposition, RangeCredentialRotation

    row = (
        RangeCredentialRotation.objects.select_for_update()
        .select_related("range")
        .filter(provisioner_operation_id=result.operation_id)
        .first()
    )
    if row is None or str(row.generation) != str(result.request_id):
        return OperationResultDisposition.REJECTED_STALE, "range credential rotation is no longer current"
    if result.result_kind == "TERMINAL_FAILURE":
        row.operation_failed = True
        row.save(update_fields=["operation_failed", "updated_at"])
        _audit(row.range, row, "range_credentials_rotation_failed")
        return OperationResultDisposition.APPLIED, "range credential rotation failed"
    return _record_receipt(row, payload)


def _record_receipt(row: RangeCredentialRotation, payload: dict[str, Any]) -> tuple[str, str]:
    """Record a completed rotation from a receipt that names this rotation."""
    from engine.models import OperationResultDisposition

    receipt = parse_rotation_receipt(payload)
    if receipt.rotation_id != row.pk:
        return OperationResultDisposition.REJECTED_OWNERSHIP, "receipt names another rotation"
    row.rotated_at = timezone.now()
    row.operation_failed = False
    row.save(update_fields=["rotated_at", "operation_failed", "updated_at"])
    _audit(row.range, row, "range_credentials_rotated")
    return OperationResultDisposition.APPLIED, f"range credentials rotated ({receipt.rotated})"
