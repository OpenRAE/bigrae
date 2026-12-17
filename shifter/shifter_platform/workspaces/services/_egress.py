"""Workspace network egress policy service (PLAT-238, #1945).

The policy administration command authorizes the caller and then calls
``_set_egress_policy_unchecked``. This module shares the lifecycle locking,
audit, projection, and classified errors.
"""

from __future__ import annotations

import logging
from uuid import UUID

from django.db import transaction

from shared.audit import AuditAction
from workspaces.models import WORKSPACE_EGRESS_POLICY_VALUES, Workspace

from ._lifecycle import WorkspaceAuditContext, WorkspaceProjection, _error, _projection, _write_audit

logger = logging.getLogger(__name__)


def _validate_egress_policy(egress_policy: object) -> str:
    """Validate an egress-policy selection against the workspace-selectable subset.

    The workspace may only carry the contextual subset of the canonical
    ``installation.range_egress.RangeEgressMode`` vocabulary (``status-quo`` /
    ``none``); ``deny-all`` and ``allowlist`` are deployment-baseline-only and are
    never a workspace selection (ADR-017-R5). The service owns this invariant for
    every caller of the facade, not only the HTTP boundary.
    """
    if not isinstance(egress_policy, str):
        raise _error("egress_policy_invalid", "Egress policy must be a string")
    cleaned = egress_policy.strip()
    if cleaned not in WORKSPACE_EGRESS_POLICY_VALUES:
        raise _error(
            "egress_policy_invalid",
            "Egress policy must be one of: " + ", ".join(sorted(WORKSPACE_EGRESS_POLICY_VALUES)),
        )
    return cleaned


def _apply_egress_policy(
    workspace: Workspace, mode: str, audit: WorkspaceAuditContext, actor_id: int | None
) -> WorkspaceProjection:
    """Apply one already-authorized policy change to a locked workspace."""
    if workspace.egress_policy == mode:
        return _projection(workspace)
    previous = workspace.egress_policy
    workspace.egress_policy = mode
    workspace.save(update_fields=["egress_policy", "updated_at"])
    _write_audit(
        workspace,
        AuditAction.UPDATE,
        audit,
        previous_state={"workspace_id": workspace.pk, "egress_policy": previous},
        new_state={"workspace_id": workspace.pk, "egress_policy": mode},
    )
    logger.info(
        "workspace egress policy set workspace_id=%s actor_id=%s mode=%s",
        workspace.pk,
        actor_id,
        mode,
    )
    return _projection(workspace)


def _set_egress_policy_unchecked(
    workspace_uuid: UUID,
    egress_policy: str,
    *,
    audit: WorkspaceAuditContext,
) -> WorkspaceProjection:
    """Persist an externally authorized change, rechecking target lifecycle under lock."""
    mode = _validate_egress_policy(egress_policy)
    with transaction.atomic():
        workspace = (
            Workspace.objects.select_related("organization").select_for_update().filter(uuid=workspace_uuid).first()
        )
        if workspace is None or workspace.archived_at is not None:
            raise _error("workspace_not_found", "Workspace not found")
        return _apply_egress_policy(workspace, mode, audit, audit.actor_id)


def workspace_egress_policy(workspace_id: int) -> str:
    """Return the stored egress selector for a trusted internal workspace id (PLAT-238).

    The CMS launch-admission seam already holds the trusted internal
    ``workspace_id`` (produced only by this service, never an HTTP caller), so this
    read takes the integer directly rather than re-resolving a public UUID. It
    returns the raw workspace selection (``status-quo`` / ``none``); combining it
    with the deployment baseline into the *effective* mode is the launch seam's
    concern (ADR-017-R5). A missing workspace is a fail-closed error rather than a
    silent compatibility default, so a dangling scope never quietly disables the
    zero-egress posture.
    """
    workspace = Workspace.objects.filter(pk=workspace_id).values_list("egress_policy", flat=True).first()
    if workspace is None:
        raise _error("workspace_not_found", "Workspace not found for egress-policy resolution")
    return str(workspace)
