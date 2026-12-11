"""Shared workspace membership audit context, errors, and seat rejection (ADR-046-R8)."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import NoReturn

from ._quota import (
    WorkspaceQuotaAuditContext,
    WorkspaceQuotaRejected,
    record_workspace_quota_rejection,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MembershipAuditContext:
    """Trusted request attribution supplied by the HTTP boundary."""

    actor_type: str
    actor_id: int | None
    source_ip: str | None = None
    user_agent: str = ""
    request_id: str = ""
    actor_principal_uuid: uuid.UUID | None = None


class WorkspaceMembershipError(Exception):
    """A safe, classified membership command outcome."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _error(code: str, message: str) -> WorkspaceMembershipError:
    """Build a classified membership command error."""
    return WorkspaceMembershipError(code, message)


def _seat_quota_audit(audit: MembershipAuditContext) -> WorkspaceQuotaAuditContext:
    """Forward membership request attribution to the quota decision record."""
    return WorkspaceQuotaAuditContext(
        actor_type=audit.actor_type,
        actor_id=audit.actor_id,
        actor_principal_uuid=audit.actor_principal_uuid,
        source_ip=audit.source_ip,
        user_agent=audit.user_agent,
        request_id=audit.request_id,
    )


def raise_member_seats_exhausted(rejected: WorkspaceQuotaRejected, audit: MembershipAuditContext) -> NoReturn:
    """Record a hard-cap seat rejection and raise the classified membership error.

    Called only from a committed path *after* the enclosing membership transaction
    has rolled back, so the rejection evidence survives while the denied membership
    insert does not (ADR-046-R10). Both membership-add paths (direct add and
    invitation acceptance) route their rejection through here.
    """
    record_workspace_quota_rejection(rejected.workspace_id, rejected.verdict, _seat_quota_audit(audit))
    raise _error("workspace_member_seats_exhausted", "The workspace has reached its member-seat limit") from None
