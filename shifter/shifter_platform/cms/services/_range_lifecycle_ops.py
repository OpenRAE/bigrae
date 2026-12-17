"""Pause and resume operation facts and the shared capability check."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from cms.exceptions import CMSError
from cms.models import RangeInstance
from engine.services import get_range_pause_resume_capability as engine_get_range_pause_resume_capability
from shared.audit import AuditAction
from shared.enums import ResourceStatus

logger = logging.getLogger(__name__)


def _assert_lifecycle_supported(instance: RangeInstance, op: _LifecycleOp) -> None:
    """Refuse pause/resume before any mutation when the range mix is unsupported.

    Primary honesty gate (ADR-039, issue #614): a range whose realized asset mix
    cannot be losslessly paused/resumed is refused here, so the range stays in its
    current state instead of dispatching a doomed operation. The provisioner
    re-checks as defense in depth. Skipped when the range has no engine range id
    yet (nothing provisioned to classify); the engine/provisioner then guard.
    """
    range_id = instance.range_id
    if range_id is None:
        return

    capability = engine_get_range_pause_resume_capability(range_id)
    if not capability.supported:
        logger.warning("%s: refused unsupported range mix range_id=%s", op.name, range_id)
        raise CMSError(capability.reason)


@dataclass(frozen=True)
class _LifecycleOp:
    """Operation-specific facts that distinguish pause from resume."""

    name: str
    target_status: str
    audit_action: AuditAction


PAUSE_OP = _LifecycleOp(
    name="pause_range",
    target_status=ResourceStatus.PAUSING.value,
    audit_action=AuditAction.PAUSE,
)
RESUME_OP = _LifecycleOp(
    name="resume_range",
    target_status=ResourceStatus.RESUMING.value,
    audit_action=AuditAction.RESUME,
)
