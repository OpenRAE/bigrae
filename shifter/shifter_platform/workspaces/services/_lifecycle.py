"""Shared workspace lifecycle types and locked mutation helpers.

The policy lifecycle commands in ``_account_policy_lifecycle`` authorize the
caller, lock the workspace row, and call these helpers. Each helper performs
one change and writes one strict, request-attributed ``shared.audit`` event in
the same transaction, so an audit-write failure rolls the change back.
Personal compatibility workspaces are never renamed, archived, or restored.
Archive is a reversible ``archived_at`` marker only. It never deletes,
rehomes, or cascades to the scalar ``workspace_id`` range bindings in
CMS/Engine.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone

from shared.audit import AuditAction, AuditEntityType, AuditEvent, audit_log
from workspaces.models import Workspace

logger = logging.getLogger(__name__)

#: Matched to the ``Workspace.name`` column bound; the service owns the invariant
#: for every caller of the facade, not only the HTTP boundary (ADR-046-R12).
_MAX_NAME_LENGTH = 200


@dataclass(frozen=True, slots=True)
class WorkspaceAuditContext:
    """Trusted request attribution supplied by the HTTP boundary."""

    actor_type: str
    actor_id: int | None
    actor_principal_uuid: UUID | None = None
    source_ip: str | None = None
    user_agent: str = ""
    request_id: str = ""


@dataclass(frozen=True, slots=True)
class WorkspaceProjection:
    """Immutable public workspace projection (scalars only).

    Handing another layer an ORM instance would let it mutate tenancy state
    outside this domain, so the facade returns this frozen scalar view instead.
    """

    uuid: UUID
    organization_uuid: UUID
    organization_name: str
    name: str
    is_personal: bool
    is_archived: bool
    archived_at: datetime | None
    egress_policy: str
    created_at: datetime
    updated_at: datetime


class WorkspaceLifecycleError(Exception):
    """A safe, classified workspace lifecycle command outcome."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _error(code: str, message: str) -> WorkspaceLifecycleError:
    """Build a classified lifecycle command error."""
    return WorkspaceLifecycleError(code, message)


def _validate_name(name: object) -> str:
    """Validate and normalize a workspace name for every caller of the facade."""
    if not isinstance(name, str):
        raise _error("name_invalid", "Workspace name must be a string")
    cleaned = name.strip()
    if not cleaned:
        raise _error("name_blank", "Workspace name must not be blank")
    if len(cleaned) > _MAX_NAME_LENGTH:
        raise _error("name_too_long", f"Workspace name exceeds {_MAX_NAME_LENGTH} characters")
    return cleaned


def _projection(workspace: Workspace) -> WorkspaceProjection:
    """Project a workspace row onto the immutable public projection."""
    organization = workspace.organization
    return WorkspaceProjection(
        uuid=workspace.uuid,
        organization_uuid=organization.uuid,
        organization_name=organization.name,
        name=workspace.name,
        is_personal=workspace.personal_for_user_id is not None,
        is_archived=workspace.archived_at is not None,
        archived_at=workspace.archived_at,
        egress_policy=workspace.egress_policy,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )


def _reject_personal(workspace: Workspace) -> None:
    """Protect the personal compatibility workspace from lifecycle mutation."""
    if workspace.personal_for_user_id is not None:
        raise _error(
            "personal_workspace_protected",
            "Personal workspaces cannot be managed through the lifecycle surface",
        )


def _write_audit(
    workspace: Workspace,
    action: AuditAction,
    audit: WorkspaceAuditContext,
    *,
    previous_state: dict[str, object] | None = None,
    new_state: dict[str, object] | None = None,
) -> None:
    """Write a strict workspace lifecycle audit event within the caller's transaction.

    Records internal integer IDs, the action, and bounded state/field *names*
    only -- never the workspace display name, organization name, or any other
    tenant value.
    """
    audit_log(
        AuditEvent(
            entity_type=AuditEntityType.WORKSPACE,
            entity_id=workspace.pk,
            action=action,
            actor_type=audit.actor_type,
            actor_id=audit.actor_id,
            actor_principal_uuid=audit.actor_principal_uuid,
            previous_state=previous_state,
            new_state=new_state,
            context="workspace_lifecycle",
            source_ip=audit.source_ip,
            user_agent=audit.user_agent[:500],
            request_id=audit.request_id[:64],
        ),
        strict=True,
    )


def _rename_workspace_locked(
    workspace: Workspace, cleaned: str, audit: WorkspaceAuditContext, actor_id: int | None
) -> WorkspaceProjection:
    """Apply one authorized rename to a locked workspace."""
    _reject_personal(workspace)
    if workspace.name == cleaned:
        return _projection(workspace)
    workspace.name = cleaned
    try:
        with transaction.atomic():
            workspace.save(update_fields=["name", "updated_at"])
    except IntegrityError:
        raise _error("name_taken", "A workspace with that name already exists in the organization") from None
    _write_audit(
        workspace,
        AuditAction.UPDATE,
        audit,
        new_state={"workspace_id": workspace.pk, "changed_fields": ["name"]},
    )
    logger.info("workspace renamed workspace_id=%s actor_id=%s", workspace.pk, actor_id)
    return _projection(workspace)


def _archive_workspace_locked(
    workspace: Workspace, audit: WorkspaceAuditContext, actor_id: int | None
) -> WorkspaceProjection:
    """Apply one authorized archive to a locked workspace."""
    _reject_personal(workspace)
    if workspace.is_default:
        raise _error("default_workspace", "The default workspace cannot be archived")
    if workspace.archived_at is not None:
        return _projection(workspace)
    workspace.archived_at = timezone.now()
    workspace.save(update_fields=["archived_at", "updated_at"])
    _write_audit(
        workspace,
        AuditAction.ARCHIVE,
        audit,
        new_state={"workspace_id": workspace.pk, "archived": True},
    )
    logger.info("workspace archived workspace_id=%s actor_id=%s", workspace.pk, actor_id)
    return _projection(workspace)


def _restore_workspace_locked(
    workspace: Workspace, audit: WorkspaceAuditContext, actor_id: int | None
) -> WorkspaceProjection:
    """Apply one authorized restoration to a locked workspace."""
    _reject_personal(workspace)
    if workspace.archived_at is None:
        return _projection(workspace)
    workspace.archived_at = None
    workspace.save(update_fields=["archived_at", "updated_at"])
    _write_audit(
        workspace,
        AuditAction.RESTORE,
        audit,
        new_state={"workspace_id": workspace.pk, "archived": False},
    )
    logger.info("workspace restored workspace_id=%s actor_id=%s", workspace.pk, actor_id)
    return _projection(workspace)
