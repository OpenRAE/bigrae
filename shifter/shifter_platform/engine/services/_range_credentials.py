"""Validate and apply native range credential rotation operations."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils import timezone

from engine.models import (
    OperationInput,
    OperationResultDisposition,
    OperationResultInbox,
    ProvisionerLaunchIntent,
    Range,
    RangeCredentialRotation,
)
from engine.services._launch_authority.authority import assert_input_authority_binding
from engine.services._launch_authority.maintenance import assert_maintenance_authority
from shared.audit import AuditAction, AuditActorType, AuditEntityType, AuditEvent, audit_log
from shared.range_credentials import OPERATIONS, parse_rotation_receipt

_UNAVAILABLE = "Range credential rotation unavailable"


def _audit(runtime: Range, row: RangeCredentialRotation, context: str) -> None:
    """Record one server-owned rotation event against the range."""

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

    receipt = parse_rotation_receipt(payload)
    if receipt.rotation_id != row.pk:
        return OperationResultDisposition.REJECTED_OWNERSHIP, "receipt names another rotation"
    row.rotated_at = timezone.now()
    row.operation_failed = False
    row.save(update_fields=["rotated_at", "operation_failed", "updated_at"])
    _audit(row.range, row, "range_credentials_rotated")
    return OperationResultDisposition.APPLIED, f"range credentials rotated ({receipt.rotated})"
