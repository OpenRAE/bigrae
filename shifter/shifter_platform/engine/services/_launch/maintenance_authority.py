"""Server-owned credential maintenance of an admitted, ready range generation.

Maintenance borrows no actor's grant. It records the range's current admission
evidence (the same evidence that cleanup uses) and admits only the
``range-credentials rotate`` operation against unchanged runtime custody. A
range without principal custody uses the incumbent compatibility path and
records no authority.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from engine.models import ProvisionerLaunchIntent, Range, RangeAuthorityChange

    CleanupOrigin = ProvisionerLaunchIntent | RangeAuthorityChange

_MAINTENANCE_AUTHORITY_UNAVAILABLE = "Maintenance authority unavailable"
_ORIGIN_KINDS = frozenset({"principal", "warm_pool"})
MAINTENANCE = "maintenance"


def _origin_matches_custody(origin: CleanupOrigin, runtime: Range, digest: str) -> bool:
    """True when the origin admitted the range's current request and custody."""
    return (
        runtime.request is not None
        and origin.authority_kind in _ORIGIN_KINDS
        and origin.authority_binding_digest == digest
    )


def _intent_records_origin(intent: ProvisionerLaunchIntent, origin: CleanupOrigin, runtime: Range, digest: str) -> bool:
    """True when the rotation recorded this origin's evidence for the same request and custody."""
    from .cleanup_authority import recorded_origin_fields

    request_id = str(runtime.request.request_id) if runtime.request is not None else None
    return (
        intent.authority_kind == MAINTENANCE
        and intent.authority_binding_digest == digest
        and origin.payload.get("request_id") == request_id
        and all(getattr(intent, name) == value for name, value in recorded_origin_fields(origin).items())
    )


def prepare_maintenance_authority(runtime: Range) -> dict[str, object]:
    """Return the launch-intent authority fields for one rotation, or none without custody."""
    from .._range.authority_history import current_range_cleanup_origin
    from .authority import range_runtime_binding_digest
    from .cleanup_authority import recorded_origin_fields

    if runtime.owner_principal_uuid is None:
        return {}
    origin = current_range_cleanup_origin(runtime)
    if origin is None or not _origin_matches_custody(origin, runtime, range_runtime_binding_digest(runtime)):
        raise ValueError(_MAINTENANCE_AUTHORITY_UNAVAILABLE)
    fields = recorded_origin_fields(origin)
    fields.update({"authority_kind": MAINTENANCE, "cleanup_origin_operation_uuid": origin.operation_id})
    return fields


def assert_maintenance_authority(intent: ProvisionerLaunchIntent, runtime: Range) -> None:
    """Admit a rotation only under its recorded origin and unchanged range custody."""
    from .._range.authority_history import cleanup_origin_record
    from .authority import range_runtime_binding_digest

    if intent.payload.get("resource") != "range-credentials" or intent.payload.get("operation") != "rotate":
        raise ValueError(_MAINTENANCE_AUTHORITY_UNAVAILABLE)
    if runtime.owner_principal_uuid is None:
        if intent.authority_kind:
            raise ValueError(_MAINTENANCE_AUTHORITY_UNAVAILABLE)
        return
    origin_uuid = intent.cleanup_origin_operation_uuid
    origin = cleanup_origin_record(origin_uuid if isinstance(origin_uuid, UUID) else None)
    digest = range_runtime_binding_digest(runtime)
    if (
        origin is None
        or not _origin_matches_custody(origin, runtime, digest)
        or not _intent_records_origin(intent, origin, runtime, digest)
    ):
        raise ValueError(_MAINTENANCE_AUTHORITY_UNAVAILABLE)
