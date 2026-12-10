"""Cleanup for retained ranges without principal authority."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from django.utils import timezone

from cms.exceptions import CMSError
from cms.models import RangeInstance
from engine.services import destroy_range_by_request as engine_destroy_range_by_request
from shared.audit import (
    AuditAction,
    AuditActorType,
    AuditEntityType,
    AuditEvent,
    audit_log,
)
from shared.enums import ResourceStatus

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)


def _dispatch_compatibility_cleanup(
    *,
    instance: RangeInstance,
    request_id: UUID,
    user: User | None,
    audit_entity_id: int,
    audit_actor_type: AuditActorType = AuditActorType.USER,
    audit_context: str | None = None,
) -> None:
    """Clean up a validation or expired range and restore CMS on Engine rejection."""
    target_status = ResourceStatus.DESTROYING.value
    previous_status = instance.status
    previous_deleted_at = instance.deleted_at
    status_changed = previous_status != target_status or previous_deleted_at is None

    if status_changed:
        instance.status = target_status
        instance.deleted_at = timezone.now()
        instance.save(update_fields=["status", "deleted_at"])

    try:
        accepted = engine_destroy_range_by_request(request_id)
    except Exception:
        _restore_range_instance_status(instance, previous_status, previous_deleted_at)
        raise

    if not accepted:
        _restore_range_instance_status(instance, previous_status, previous_deleted_at)
        logger.warning("Engine rejected compatibility cleanup request_id=%s", request_id)
        raise CMSError("Range cannot be destroyed in current state")

    if status_changed:
        audit_log(
            AuditEvent(
                entity_type=AuditEntityType.RANGE,
                entity_id=audit_entity_id,
                action=AuditAction.DEPROVISION,
                actor_type=audit_actor_type,
                actor_id=user.id if user is not None and audit_actor_type == AuditActorType.USER else None,
                previous_state={
                    "status": previous_status,
                    "scenario": instance.scenario_id,
                },
                new_state={"status": target_status},
                request_id=str(request_id),
                context=audit_context or "",
            )
        )


def _restore_range_instance_status(
    instance: RangeInstance,
    previous_status: str,
    previous_deleted_at: datetime | None,
) -> None:
    """Restore CMS status/deleted_at after engine cleanup dispatch rejects."""
    instance.status = previous_status
    instance.deleted_at = previous_deleted_at
    instance.save(update_fields=["status", "deleted_at"])
