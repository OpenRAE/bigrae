"""Verify a principal status notification against accepted native state and outbox."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.models import Range

from collections.abc import Mapping
from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist
from django.db import OperationalError

from shared.log_sanitize import safe_log_value
from shared.messages.events import EVENT_TYPE_STATUS_UPDATED
from shared.operation_envelope import canonical_payload_digest

from .._common import EngineError
from .._launch.authority import range_runtime_binding_digest
from .._range.authority import RangeAuthorityProjection, project_range_authority

logger = logging.getLogger(__name__)

_RANGE_CALLBACK_UNAVAILABLE = "Range callback unavailable"


def range_status_authority_fields(row: Range) -> dict[str, object]:
    """Pin the status mirror to native generation, current scope and owner."""
    if row.owner_principal_uuid is None:
        return {}
    if row.resource_generation is None:
        raise ValueError("Range generation unavailable")
    return {
        "owner_principal_uuid": str(row.owner_principal_uuid),
        "resource_generation": str(row.resource_generation),
        "operation_id": str(row.provisioner_operation_id) if row.provisioner_operation_id else None,
        "authority_binding_digest": range_runtime_binding_digest(row),
    }


def verified_range_status_projection(event: Mapping[str, object]) -> RangeAuthorityProjection | None:
    """Lock and verify the accepted status and custody for a principal-owned range."""
    from engine.models import Range

    try:
        range_id = _verified_callback_range_id(event)
        row = Range.objects.select_for_update(of=("self",)).select_related("request").get(pk=range_id)
        if row.owner_principal_uuid is None or row.request is None or row.status != event["new_status"]:
            raise ValueError(_RANGE_CALLBACK_UNAVAILABLE)
        fields = range_status_authority_fields(row)
        if fields.keys() - event.keys() or any(event[key] != value for key, value in fields.items()):
            raise ValueError(_RANGE_CALLBACK_UNAVAILABLE)
        if event["request_id"] != str(row.request.request_id):
            raise ValueError(_RANGE_CALLBACK_UNAVAILABLE)
        return project_range_authority(row.request.request_id)
    except OperationalError:
        raise
    except (KeyError, TypeError, ValueError, ObjectDoesNotExist, EngineError) as exc:
        # The callback does not match accepted native state: fail closed.
        logger.warning(
            "range status callback not verified event_id=%s exc_type=%s",
            safe_log_value(event.get("event_id")),
            type(exc).__name__,
        )
        return None
    except Exception:
        # An unexpected failure still fails closed; keep its traceback.
        logger.exception("range status callback verification failed event_id=%s", safe_log_value(event.get("event_id")))
        return None


def verify_retained_range_status(
    event: Mapping[str, object], *, request_uuid: UUID, user_id: int, workspace_id: int | None
) -> bool:
    """Verify an outbox observation for a range awaiting retirement."""
    from engine.models import Range

    try:
        if event["request_id"] != str(request_uuid) or event["user_id"] != user_id:
            return False
        range_id = _verified_callback_range_id(event)
        return (
            Range.objects.select_for_update(of=("self",))
            .filter(
                pk=range_id,
                request__request_id=request_uuid,
                owner_principal_uuid__isnull=True,
                user_id=user_id,
                workspace_id=workspace_id,
                status=event["new_status"],
            )
            .exists()
        )
    except (KeyError, TypeError, ValueError):
        return False


def _verified_callback_range_id(event: Mapping[str, object]) -> int:
    """Accept only the canonical callback bytes retained in the native outbox."""
    from engine.models import RangeEventOutbox

    if event.get("event_type") != EVENT_TYPE_STATUS_UPDATED or type(event.get("range_id")) is not int:
        raise ValueError(_RANGE_CALLBACK_UNAVAILABLE)
    identifier = UUID(str(event["event_id"]))
    if str(identifier) != event["event_id"]:
        raise ValueError(_RANGE_CALLBACK_UNAVAILABLE)
    stored = RangeEventOutbox.objects.filter(event_id=identifier, event_type=EVENT_TYPE_STATUS_UPDATED).first()
    if stored is None or canonical_payload_digest(stored.payload) != canonical_payload_digest(dict(event)):
        raise ValueError(_RANGE_CALLBACK_UNAVAILABLE)
    range_id = event["range_id"]
    if not isinstance(range_id, int) or isinstance(range_id, bool):
        raise ValueError(_RANGE_CALLBACK_UNAVAILABLE)
    return range_id
