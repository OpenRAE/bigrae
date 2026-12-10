"""Range pause / resume lifecycle operations."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from uuid import UUID

# Re-exported (see ``__all__``): historical import path for callers and tests
# that reference status predicates at ``engine.services._lifecycle`` (#685).
# The implementation lives in the dependency-neutral ``engine._range_state`` so
# the model compatibility wrappers on ``engine.models.Range`` can consume the
# same pure functions without importing a private ``engine.services`` submodule
# (that would make the model depend upward on the service layer, which already
# depends on the model).
from engine._range_state import is_range_terminal, is_range_usable
from shared.credentials import CredentialContext
from shared.enums import ResourceStatus
from shared.raes.runtime_target import is_raes_provisioning_plan

if TYPE_CHECKING:
    from contextlib import AbstractContextManager as ContextManager


__all__ = [
    "is_range_terminal",
    "is_range_usable",
    "pause_legacy_range",
    "pause_range",
    "resume_legacy_range",
    "resume_range",
]

logger = logging.getLogger(__name__)


def _atomic() -> ContextManager[None]:
    """Late-bound ``engine.services.transaction.atomic()`` so tests can patch the package-level name."""
    from engine import services as _es

    return _es.transaction.atomic()


class _LifecycleLaunchUnavailable(Exception):
    """The launcher did not reserve an intent for the transition."""


def _run_range_lifecycle_op(
    request_id: UUID,
    op_name: str,
    *,
    idempotent_statuses: tuple[str, ...],
    required_status: str,
    target_status: str,
    defer_dispatch: bool = False,
) -> str | None:
    """Return the resulting status, or None when Engine declines the operation."""
    from engine.ecs import start_range_operation
    from engine.models import Range
    from shared.cloud.exceptions import CloudTaskError

    logger.debug("%s_range: request_id=%s", op_name, request_id)

    try:
        with _atomic():
            range_obj = Range.objects.select_for_update().filter(request__request_id=request_id).first()
            if range_obj is None:
                logger.warning("%s_range: no range for request_id=%s", op_name, request_id)
                return None
            if range_obj.owner_principal_uuid is not None:
                raise PermissionError("Range operation authority unavailable")
            if is_raes_provisioning_plan(range_obj.range_config):
                # The legacy power worker cannot consume native member inventory.
                return None

            decision = _classify_lifecycle_decision(
                range_obj.status,
                request_id=request_id,
                op_name=op_name,
                idempotent_statuses=idempotent_statuses,
                required_status=required_status,
            )
            if decision is not None:
                return range_obj.status if decision else None

            range_obj.status = target_status
            range_obj.save(update_fields=["status", "updated_at"])
            # This reserves a durable intent. Provider calls occur after commit.
            if not defer_dispatch:
                try:
                    launch_ref = start_range_operation(request_id, op_name)
                except CloudTaskError:
                    logger.exception("%s_range: cannot enqueue operation request_id=%s", op_name, request_id)
                    raise _LifecycleLaunchUnavailable from None
                if not launch_ref:
                    raise _LifecycleLaunchUnavailable
    except _LifecycleLaunchUnavailable:
        logger.warning("%s_range: no launch intent for request_id=%s", op_name, request_id)
        return None
    return target_status


def _classify_lifecycle_decision(
    status: str,
    *,
    request_id: UUID,
    op_name: str,
    idempotent_statuses: tuple[str, ...],
    required_status: str,
) -> bool | None:
    """Return True / False to short-circuit, or None to proceed with the transition."""
    if status in idempotent_statuses:
        logger.info("%s_range: already %s/%sing request_id=%s", op_name, op_name, op_name, request_id)
        return True
    if status != required_status:
        logger.warning(
            "%s_range: cannot %s range in status=%s request_id=%s",
            op_name,
            op_name,
            status,
            request_id,
        )
        return False
    return None


def pause_range(request_id: UUID, *, credential: CredentialContext | None = None) -> bool:
    """Pause all instances in a range. Idempotent."""
    if credential is not None:
        from ._principal.lifecycle import commit_prepared_range_lifecycle, prepare_range_lifecycle

        return commit_prepared_range_lifecycle(prepare_range_lifecycle(credential, request_id, "pause"))
    return pause_legacy_range(request_id) is not None


def pause_legacy_range(request_id: UUID) -> str | None:
    """Queue legacy pause or return the status of an existing pause."""
    return _run_range_lifecycle_op(
        request_id,
        "pause",
        idempotent_statuses=(ResourceStatus.PAUSED.value, ResourceStatus.PAUSING.value),
        required_status=ResourceStatus.READY.value,
        target_status=ResourceStatus.PAUSING.value,
    )


def resume_range(
    request_id: UUID, *, defer_dispatch: bool = False, credential: CredentialContext | None = None
) -> bool:
    """Resume all instances in a range. Idempotent."""
    if credential is not None:
        from ._principal.lifecycle import commit_prepared_range_lifecycle, prepare_range_lifecycle

        if defer_dispatch:
            raise ValueError("Principal lifecycle requires an atomic launch intent")
        return commit_prepared_range_lifecycle(prepare_range_lifecycle(credential, request_id, "resume"))
    return resume_legacy_range(request_id, defer_dispatch=defer_dispatch) is not None


def resume_legacy_range(request_id: UUID, *, defer_dispatch: bool = False) -> str | None:
    """Queue legacy resume or return the status of an existing resume."""
    return _run_range_lifecycle_op(
        request_id,
        "resume",
        idempotent_statuses=(ResourceStatus.READY.value, ResourceStatus.RESUMING.value),
        required_status=ResourceStatus.PAUSED.value,
        target_status=ResourceStatus.RESUMING.value,
        defer_dispatch=defer_dispatch,
    )


def dispatch_prepared_range_resume(request_id: UUID) -> bool:
    """Enqueue the existing resume operation after the owner refreshes model authority."""
    from engine.ecs import start_range_operation

    return bool(start_range_operation(request_id, "resume"))
