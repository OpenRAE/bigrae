"""Shared CMS range pause/resume lifecycle helper.

``pause_range`` and ``resume_range`` (each with a ``_by_request_id`` variant)
were near-identical copies that differed only in operation-specific facts. This
module parameterizes those facts on an ``_LifecycleOp`` spec so the validation,
ownership masking, CMS status transition + revert-on-engine-rejection, and audit
logging live in one place. It mirrors the engine-side parameterized pattern in
``engine.services._lifecycle``.

The thin ``_range_pause`` / ``_range_resume`` modules keep the public function
names (so ``cms.services`` re-exports are unchanged) and delegate here.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from uuid import UUID

from cms.exceptions import CMSError
from cms.models import RangeInstance
from shared.audit import (
    AuditActorType,
    AuditEntityType,
    AuditEvent,
    audit_log,
)
from shared.constants import USER_CANNOT_BE_NONE
from shared.credentials import CredentialContext
from workspaces.services import WorkspaceOperation

from ._common import _validate_caller_user
from ._range_lifecycle_ops import _assert_lifecycle_supported, _LifecycleOp
from ._range_workspace import authorize_range_workspace
from ._scoped_range_lifecycle import run_scoped_range_lifecycle

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)


def _attempt_transition(
    instance: RangeInstance,
    op: _LifecycleOp,
    *,
    request_id: UUID,
    audit_entity_id: int,
    user: User,
    label: str,
    engine_false_detail: str,
) -> None:
    """Set CMS status, dispatch to the engine, revert on rejection, then audit."""
    # Fail closed before any status change/dispatch when the mix is unsupported.
    _assert_lifecycle_supported(instance, op)

    instance.status = op.target_status
    instance.save(update_fields=["status"])

    if not op.engine_call(request_id):
        instance.status = op.revert_status
        instance.save(update_fields=["status"])
        logger.warning("%s: engine returned False for %s", label, engine_false_detail)
        raise CMSError(op.failure_message)

    audit_log(
        AuditEvent(
            entity_type=AuditEntityType.RANGE,
            entity_id=audit_entity_id,
            action=op.audit_action,
            actor_type=AuditActorType.USER,
            actor_id=user.id,
            new_state={"status": op.target_status},
            request_id=str(request_id),
        )
    )


def run_by_instance_pk(user: User | CredentialContext, range_instance_pk: int, op: _LifecycleOp) -> None:
    """Run a pause/resume operation against a range by its ``RangeInstance`` PK.

    The PK is the identifier callers hold: ``find_range_instance_id_by_request``
    and ``get_range_status_by_id`` are both PK-keyed, so lifecycle lookups must
    use the PK too — not the legacy, nullable ``RangeInstance.range_id`` field
    (the engine Range id), which is unset for new Request-based ranges and would
    otherwise miss or resolve the wrong range (issue #1139).

    Fetches the RangeInstance, verifies ownership, updates CMS status, then
    delegates to the engine facade. Status is reverted and a ``CMSError`` raised
    when the engine rejects the transition.
    """
    label = op.name
    if isinstance(user, CredentialContext):
        return run_scoped_range_lifecycle(user, op.verb, instance_pk=range_instance_pk)
    _validate_caller_user(user, label)

    if range_instance_pk is None:
        logger.error("%s called with None range_instance_pk for user_id=%s", label, user.id)
        raise TypeError("range_instance_pk cannot be None")

    if not isinstance(range_instance_pk, int):
        logger.error(
            "%s called with invalid range_instance_pk type: %s",
            label,
            type(range_instance_pk).__name__,
        )
        msg = f"range_instance_pk must be an int, got {type(range_instance_pk).__name__}"
        raise TypeError(msg)

    if range_instance_pk < 0:
        logger.error(
            "%s called with negative range_instance_pk=%s for user_id=%s",
            label,
            range_instance_pk,
            user.id,
        )
        raise ValueError("range_instance_pk must be non-negative")

    logger.debug("%s called for user_id=%s, range_instance_pk=%s", label, user.id, range_instance_pk)

    try:
        instance = RangeInstance.objects.get(pk=range_instance_pk)
    except RangeInstance.DoesNotExist:
        logger.warning(
            "%s: range not found for user_id=%s, range_instance_pk=%s",
            label,
            user.id,
            range_instance_pk,
        )
        raise CMSError(f"Range {range_instance_pk} not found") from None

    if instance.user_id != user.id:
        logger.warning(
            "%s: access denied - range_instance_pk=%s owned by user_id=%s, requested by user_id=%s",
            label,
            range_instance_pk,
            instance.user_id,
            user.id,
        )
        raise CMSError(f"Range {range_instance_pk} not found")
    authorize_range_workspace(user, instance.workspace_id, WorkspaceOperation.MANAGE_RANGE)

    try:
        request_id = instance.request.request_id if instance.request else None
        if request_id is None:
            logger.error(
                "%s: no request_id for range_instance_pk=%s, cannot %s",
                label,
                range_instance_pk,
                op.verb,
            )
            raise CMSError("Range has no associated request")

        _attempt_transition(
            instance,
            op,
            request_id=request_id,
            audit_entity_id=range_instance_pk,
            user=user,
            label=label,
            engine_false_detail=f"range_instance_pk={range_instance_pk}",
        )

        logger.info("%s completed: range_instance_pk=%s user_id=%s", label, range_instance_pk, user.id)
    except (TypeError, ValueError, CMSError):
        raise
    except Exception:
        logger.exception("Error in %s: user_id=%s range_instance_pk=%s", label, user.id, range_instance_pk)
        raise


def run_by_request_id(user: User | CredentialContext, request_id: str, op: _LifecycleOp) -> None:
    """Run a pause/resume operation against a range identified by ``request_id``.

    Fetches the owned RangeInstance by request_id, then delegates to the engine
    facade. Status is reverted and a ``CMSError`` raised when the engine rejects
    the transition.
    """
    label = f"{op.name}_by_request_id"

    if isinstance(user, CredentialContext):
        return run_scoped_range_lifecycle(user, op.verb, request_id=request_id)

    if user is None:
        logger.error("%s called with None user", label)
        raise TypeError(USER_CANNOT_BE_NONE)

    if not hasattr(user, "id"):
        logger.error("%s called with invalid user type: %s", label, type(user).__name__)
        msg = f"user must be a User instance, got {type(user).__name__}"
        raise TypeError(msg)

    if not request_id:
        logger.error("%s called with empty request_id", label)
        raise CMSError("request_id is required")

    logger.debug("%s called: user_id=%s request_id=%s", label, user.id, request_id)

    instance = RangeInstance.objects.filter(
        request__request_id=request_id,
        user_id=user.id,
    ).first()

    if not instance:
        logger.warning("%s: not found: request_id=%s user_id=%s", label, request_id, user.id)
        raise CMSError("Range not found")
    authorize_range_workspace(user, instance.workspace_id, WorkspaceOperation.MANAGE_RANGE)

    if instance.request is None:
        raise CMSError("Range has no associated request")

    try:
        _attempt_transition(
            instance,
            op,
            request_id=instance.request.request_id,
            audit_entity_id=instance.range_id or 0,
            user=user,
            label=label,
            engine_false_detail=f"request_id={request_id}",
        )

        logger.info("%s completed: request_id=%s user_id=%s", label, request_id, user.id)
    except (TypeError, ValueError, CMSError):
        raise
    except Exception:
        logger.exception("Error in %s: user_id=%s request_id=%s", label, user.id, request_id)
        raise
