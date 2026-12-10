"""Range scope rebind records and the locked range lookup shared by the rebind services."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from cms.exceptions import RangeScopeAdminError
from cms.models import RangeInstance
from cms.models import Request as CmsRequest

# Reused opaque outcome messages (Sonar S1192: no duplicated literals). Both are
# deliberately non-enumerating.
_RANGE_NOT_FOUND = "Range not found"
_PROJECTION_INCONSISTENT = "Range projection is inconsistent"


@dataclass(frozen=True, slots=True)
class RangeScopeAuditContext:
    """Request attribution for a scope-rebind audit event, supplied by the caller."""

    actor_type: str
    actor_id: int | None
    request_id: str = ""
    source_ip: str | None = None
    user_agent: str = ""


@dataclass(frozen=True, slots=True)
class RangeRebindResult:
    """Bounded, secret-free result of a range workspace scope reassignment."""

    changed: bool


def _resolve_locked_range(request_id: uuid.UUID) -> tuple[RangeInstance, CmsRequest, int]:
    """Lock and uniquely resolve the CMS range projection + request for ``request_id``.

    Returns ``(range_instance, request, source_workspace_id)`` with both rows
    locked ``FOR UPDATE`` and the source scope confirmed consistent between them.
    Missing, duplicate, or disagreeing projections fail closed rather than let the
    move guess which row to touch.
    """
    instances = list(RangeInstance.objects.select_for_update().filter(request__request_id=request_id))
    if not instances:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.NOT_FOUND, _RANGE_NOT_FOUND)
    if len(instances) > 1:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.CONFLICT, _PROJECTION_INCONSISTENT)
    instance = instances[0]

    request = CmsRequest.objects.select_for_update().filter(request_id=request_id).first()
    if request is None or instance.request_id != request.id:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.NOT_FOUND, _RANGE_NOT_FOUND)

    source_workspace_id = instance.workspace_id
    if request.workspace_id != source_workspace_id:
        raise RangeScopeAdminError(RangeScopeAdminError.Kind.CONFLICT, "Range scope projections disagree")

    return instance, request, source_workspace_id
