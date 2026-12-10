"""Cleanup for retained ranges without principal authority."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from uuid import UUID

from django.db import transaction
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
    """Commit a validation or expired range cleanup and its durable intent together."""
    with transaction.atomic():
        current = RangeInstance.all_objects.select_for_update().get(pk=instance.pk)
        if (
            current.request_id != instance.request_id
            or current.user_id != instance.user_id
            or current.workspace_id != instance.workspace_id
            or current.owner_principal_uuid is not None
            or current.status == ResourceStatus.DESTROYED.value
            or not engine_destroy_range_by_request(request_id)
        ):
            logger.warning("Engine rejected compatibility cleanup request_id=%s", request_id)
            raise CMSError("Range cannot be destroyed in current state")
        if current.status == ResourceStatus.DESTROYING.value and current.deleted_at is not None:
            return

        previous_status = current.status
        current.status = ResourceStatus.DESTROYING.value
        current.deleted_at = current.deleted_at or timezone.now()
        current.save(update_fields=["status", "deleted_at"])
        audit_log(
            AuditEvent(
                entity_type=AuditEntityType.RANGE,
                entity_id=audit_entity_id,
                action=AuditAction.DEPROVISION,
                actor_type=audit_actor_type,
                actor_id=user.id if user is not None and audit_actor_type == AuditActorType.USER else None,
                previous_state={"status": previous_status, "scenario": current.scenario_id},
                new_state={"status": current.status},
                request_id=str(request_id),
                context=audit_context or "",
            )
        )
