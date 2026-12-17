"""Range status event handler — updates RangeInstance and fires CTF bridge."""

from __future__ import annotations

import logging
from typing import cast
from uuid import UUID

from django.db import OperationalError, transaction

from cms.handlers.ctf_bridge import notify_ctf_range_status
from cms.models import RangeInstance
from engine.services import (
    is_cleanup_verified_absent,
    verified_range_status_projection,
    verify_retained_range_status,
)
from shared.enums import ResourceStatus
from shared.log_sanitize import safe_log_value
from shared.messages.envelope import parse_sns_message
from shared.messages.events import EVENT_TYPE_STATUS_UPDATED
from shared.messages.payloads import RangeStatusUpdatedPayload
from workspaces.services import release_workspace_concurrent_range, resource_scope_from_ids

logger = logging.getLogger(__name__)

#: Terminal range states that free a workspace concurrent-range quota reservation.
#: DESTROYING and CMS soft delete do NOT release: provider resources may still be
#: live until convergence (ADR-046-R10).
_QUOTA_RELEASING_STATUSES = frozenset({ResourceStatus.DESTROYED.value, ResourceStatus.FAILED.value})


def _cleanup_verified_for(instance: RangeInstance, new_status: str) -> bool:
    """True when scoped provider inventory/readback confirms the range's cleanup (ADR-063-R4/R5).

    Only a terminal ``DESTROYED`` transition can carry verified cleanup, and only
    when durable evidence records every owned resource absent. CTF receivers gate
    capacity/linkage release on this so a logical terminal status never releases a
    reusable slot while unresolved provider resources may still exist.
    """
    if new_status != ResourceStatus.DESTROYED.value:
        return False

    request = getattr(instance, "request", None)
    request_id = getattr(request, "request_id", None)
    if request_id is None:
        return False
    return is_cleanup_verified_absent(request_id)


def _release_concurrent_range_quota(instance: RangeInstance) -> None:
    """Idempotently release the instance's concurrent-range reservation, if any.

    A no-op for ranges with no workspace binding, no CMS request, or no matching
    open reservation (legacy or non-workspace ranges), so redelivery of a terminal
    status event and the ``reconcile_range_events`` backstop converge on exactly
    one release.
    """

    workspace_id = getattr(instance, "workspace_id", None)
    request = getattr(instance, "request", None)
    correlation_key = getattr(request, "request_id", None)
    if workspace_id is None or correlation_key is None:
        return
    release_workspace_concurrent_range(workspace_id, correlation_key)


def apply_range_status(
    instance: RangeInstance,
    new_status: str,
    *,
    extra_update_fields: list[str] | None = None,
) -> bool:
    """Update a RangeInstance's status and fire downstream CTF bridge.

    If the status already matches, persist extra projection fields without
    notifying CTF and return ``False``. The caller is responsible for
    validating ``new_status`` and enforcing any forward-only ordering before
    calling this function.

    The status write and the CMS quota release are committed as a single atomic
    unit. If either raises (for example a transient DB failure), the status
    update rolls back with it, so a redelivered event is not seen as an
    already-converged no-op — the worker retry re-runs the whole unit. The CTF
    bridge persists a pending delivery in that unit. CTF receivers run only after
    the outermost commit, in their own transaction, and hold no lock on this
    projection. A receiver failure retains ordered retry through the existing
    reconciler, including terminal statuses.

    Args:
        instance: The RangeInstance to update.
        new_status: Target status value (must already be validated).
        extra_update_fields: Additional model fields whose values have been
            set on ``instance`` and should be persisted in the same save
            call (e.g. ``["range_id"]`` when the event backfills the id).

    Returns:
        ``True`` if the status was changed and bridges were fired;
        ``False`` when the instance was already at ``new_status`` (no-op).
    """
    previous_status = instance.status

    save_fields = ["status"] + (extra_update_fields or [])
    try:
        with transaction.atomic():
            current = RangeInstance.all_objects.select_for_update().get(pk=instance.pk)
            if current.status == new_status:
                if extra_update_fields:
                    instance.save(update_fields=extra_update_fields)
                instance.status = current.status
                return False
            previous_status = current.status
            # A scope move locks this same projection before moving quota. Use
            # its persisted binding, including when the caller loaded before it.
            instance.workspace_id = current.workspace_id
            instance.request_id = current.request_id
            instance.status = new_status
            instance.save(update_fields=save_fields)
            cleanup_failed = (
                previous_status == ResourceStatus.DESTROYING.value and new_status == ResourceStatus.FAILED.value
            )
            if new_status in _QUOTA_RELEASING_STATUSES and not cleanup_failed:
                # Release inside the same atomic unit as the status write so a
                # redelivered terminal event re-runs the whole convergent step.
                _release_concurrent_range_quota(instance)
            notify_ctf_range_status(
                instance.pk,
                new_status,
                previous_status,
                cleanup_verified=_cleanup_verified_for(instance, new_status),
            )
    except Exception:
        # Transient DB failure on the save or the quota release. The atomic
        # block has rolled the status write back; restore the in-memory value so
        # the object matches the committed DB state, then propagate so the
        # worker retry (or DLQ) re-runs the whole unit. The SQS worker and the
        # reconciler log the propagated traceback.
        logger.info(
            "Failed to apply RangeInstance status pk=%s status=%s — rolled back",
            instance.pk,
            new_status,
        )
        instance.status = previous_status
        raise

    return True


def _validated_status(new_status: str | None, range_id: int | None) -> str | None:
    """Return ``new_status`` when present and a known ``ResourceStatus``, else None.

    Logs the reason (missing or invalid) before returning None so the caller can
    short-circuit without duplicating the diagnostics.
    """
    if new_status is None:
        logger.warning("Missing new_status in event")
        return None
    try:
        ResourceStatus(new_status)
    except ValueError:
        logger.warning("Invalid status value: %s (range_id=%s)", safe_log_value(new_status), safe_log_value(range_id))
        return None
    return new_status


def process_range_event(message: str | dict) -> None:
    """Mirror an Engine status only after verifying its committed outbox record."""
    event = parse_sns_message(message)
    if event.get("event_type") != EVENT_TYPE_STATUS_UPDATED:
        return
    payload = cast(RangeStatusUpdatedPayload, event)
    range_id = payload.get("range_id")
    new_status = _validated_status(payload.get("new_status"), range_id)
    request_ref = payload.get("request_id")
    if new_status is None or type(range_id) is not int or not isinstance(request_ref, str):
        return
    try:
        request_uuid = UUID(request_ref)
    except ValueError:
        return

    _apply_recorded_range_event(payload, request_uuid, range_id, new_status)


def _apply_recorded_range_event(
    payload: RangeStatusUpdatedPayload, request_uuid: UUID, range_id: int, new_status: str
) -> None:
    """Lock the CMS projection and apply a matching committed status observation."""
    rows = RangeInstance.objects.all()
    if new_status in _QUOTA_RELEASING_STATUSES:
        rows = RangeInstance.all_objects.all()
    with transaction.atomic():
        instance = (
            rows.select_for_update(of=("self",))
            .select_related("request")
            .filter(request__request_id=request_uuid)
            .first()
        )
        if instance is None:
            return
        if not _event_matches_instance(instance, payload, request_uuid, range_id):
            return
        extra_fields = None
        if instance.range_id is None:
            instance.range_id = range_id
            extra_fields = ["range_id"]
        apply_range_status(instance, new_status, extra_update_fields=extra_fields)


def _event_matches_instance(
    instance: RangeInstance, payload: RangeStatusUpdatedPayload, request_uuid: UUID, range_id: int
) -> bool:
    """Reject changed runtime bindings and events for a completed cleanup."""
    if instance.range_id is not None and instance.range_id != range_id:
        return False
    if instance.is_deleted and instance.status == ResourceStatus.DESTROYED.value:
        return False
    return _event_owns_instance(instance, payload, request_uuid)


def _event_owns_instance(instance: RangeInstance, event: RangeStatusUpdatedPayload, request_uuid: UUID) -> bool:
    """Verify principal custody or retained range ownership before changing CMS state."""
    if instance.owner_principal_uuid is not None:
        return _principal_event_owns_instance(instance, event)
    return instance.user_id is not None and verify_retained_range_status(
        event, request_uuid=request_uuid, user_id=instance.user_id, workspace_id=instance.workspace_id
    )


def _principal_event_owns_instance(instance: RangeInstance, event: RangeStatusUpdatedPayload) -> bool:
    """Verify an accepted native callback against the unchanged CMS range projection."""

    try:
        proof = verified_range_status_projection(event)
        scope = resource_scope_from_ids(
            kind=instance.scope_kind,
            account_id=instance.account_id,
            organization_id=instance.organization_id,
            workspace_id=instance.workspace_id,
        )
        return (
            proof is not None
            and instance.request is not None
            and (
                (proof.public_uuid, proof.owner_principal_uuid, proof.scope, proof.request_uuid)
                == (instance.uuid, instance.owner_principal_uuid, scope, instance.request.request_id)
                and (instance.range_id is None or proof.native_id == instance.range_id)
            )
        )
    except OperationalError:
        raise
    except Exception:
        # Fail closed: an ownership check that cannot complete rejects the event.
        logger.exception("Principal range callback ownership check failed: instance_pk=%s", instance.pk)
        return False
