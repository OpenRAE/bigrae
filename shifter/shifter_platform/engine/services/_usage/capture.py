"""Open, close, and split usage intervals from authoritative resource state (#325).

Callers hold the resource row lock and supply the transaction, so an interval
change commits with the transition or attribution change that caused it. Each
function reconciles the ledger with the resource's current state, so a repeated
call with the same state changes nothing.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from engine.models import RaesArtifactSatisfactionBinding, UsageInterval, UsageMeter
from shared.enums import ResourceStatus

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime
    from uuid import UUID

    from engine.models import Instance, Range, Request

_READY = ResourceStatus.READY.value
_DESTROYED = ResourceStatus.DESTROYED.value


@dataclass(frozen=True, slots=True)
class _Attribution:
    """Owner and scope copied into each interval when it opens."""

    owner_principal_uuid: UUID | None
    user_id: int | None
    scope_kind: str
    account_id: int | None
    organization_id: int | None
    workspace_id: int | None


_UNATTRIBUTED = _Attribution(
    owner_principal_uuid=None, user_id=None, scope_kind="", account_id=None, organization_id=None, workspace_id=None
)


def _attribution(row: Range | Request | None) -> _Attribution:
    """Copy owner and scope; a device without a request is recorded unattributed."""
    if row is None:
        return _UNATTRIBUTED
    return _Attribution(
        owner_principal_uuid=row.owner_principal_uuid,
        user_id=row.user_id,
        scope_kind=row.scope_kind,
        account_id=row.account_id,
        organization_id=row.organization_id,
        workspace_id=row.workspace_id,
    )


def _open_interval(meter: str, resource_uuid: UUID) -> UsageInterval | None:
    """Lock and return the open interval for one meter and resource, if any."""
    return (
        UsageInterval.objects.select_for_update()
        .filter(meter=meter, resource_uuid=resource_uuid, ended_at__isnull=True)
        .first()
    )


def _close(interval: UsageInterval, at: datetime) -> None:
    """End an interval at ``at``; a late observation never produces a negative interval."""
    interval.ended_at = max(at, interval.started_at)
    interval.save(update_fields=["ended_at"])


def _reconcile(
    meter: str,
    resource_uuid: UUID,
    *,
    opens: bool,
    keeps: bool,
    at: datetime,
    quantity: Callable[[], int | None],
    attribution: _Attribution,
) -> None:
    """Open the meter when the state starts usage; close it when the state ends usage."""
    current = _open_interval(meter, resource_uuid)
    if current is None and opens:
        UsageInterval.objects.create(
            meter=meter, resource_uuid=resource_uuid, quantity=quantity(), started_at=at, **asdict(attribution)
        )
    elif current is not None and not keeps:
        _close(current, at)


def _instance_count(range_obj: Range) -> int | None:
    """Count the realized members, or None when the range has no member projection."""
    instances = range_obj.provisioned_instances
    return len(instances) if isinstance(instances, list) and instances else None


def _disk_gb(range_obj: Range) -> int | None:
    """Sum the provisioned disk of every realized member, or None when any is unknown.

    A member key is ``<node address>#<index>``, and every member of a node gets
    that node's disk. A node can realize several members.
    """
    members = range_obj.provisioned_instances
    if not isinstance(members, list) or not members:
        return None
    sizes = dict(
        RaesArtifactSatisfactionBinding.objects.filter(range=range_obj).values_list("target_address", "disk_size_gb")
    )
    total = 0
    for member in members:
        address, separator, _index = str(member.get("uuid", "")).rpartition("#")
        size = sizes.get(address) if separator else None
        if size is None:
            return None
        total += size
    return total


def record_range_usage(range_obj: Range, at: datetime, *, cleanup_verified_absent: bool) -> None:
    """Reconcile a range's compute and storage intervals with its current status.

    Compute counts only ``ready`` time. Storage starts at ``ready`` and stays
    open while a paused or failed range can keep disks. A ``destroyed`` status
    ends storage only with verified-absent cleanup evidence. Without it,
    residual disks can remain, so storage continues with an unknown quantity.
    """
    attribution = _attribution(range_obj)
    ready = range_obj.status == _READY
    _reconcile(
        UsageMeter.COMPUTE,
        range_obj.uuid,
        opens=ready,
        keeps=ready,
        at=at,
        quantity=lambda: _instance_count(range_obj),
        attribution=attribution,
    )
    storage = _open_interval(UsageMeter.STORAGE, range_obj.uuid)
    if storage is None:
        if ready:
            UsageInterval.objects.create(
                meter=UsageMeter.STORAGE,
                resource_uuid=range_obj.uuid,
                quantity=_disk_gb(range_obj),
                started_at=at,
                **asdict(attribution),
            )
    elif range_obj.status == _DESTROYED:
        if cleanup_verified_absent:
            _close(storage, at)
        elif storage.quantity is not None:
            _close(storage, at)
            UsageInterval.objects.create(
                meter=UsageMeter.STORAGE,
                resource_uuid=range_obj.uuid,
                quantity=None,
                started_at=max(at, storage.started_at),
                **asdict(attribution),
            )


def record_ngfw_usage(ngfw: Instance, at: datetime) -> None:
    """Reconcile one NGFW device's interval with its current status.

    The interval belongs to the device, so a device shared by several ranges is
    counted once.
    """
    ready = ngfw.status == _READY
    _reconcile(
        UsageMeter.NGFW,
        ngfw.uuid,
        opens=ready,
        keeps=ready,
        at=at,
        quantity=lambda: 1,
        attribution=_attribution(ngfw.request),
    )


def split_range_usage(range_obj: Range, at: datetime) -> None:
    """Move a range's open intervals to its current owner and scope at ``at``.

    Each open interval closes at ``at`` with its old attribution, and a copy with
    the new attribution opens at the same instant. History keeps the owner and
    scope that were current when the usage occurred.
    """
    attribution = asdict(_attribution(range_obj))
    for meter in UsageMeter.values:
        current = _open_interval(meter, range_obj.uuid)
        if current is None:
            continue
        if at <= current.started_at:
            UsageInterval.objects.filter(pk=current.pk).update(**attribution)
            continue
        _close(current, at)
        UsageInterval.objects.create(
            meter=meter, resource_uuid=range_obj.uuid, quantity=current.quantity, started_at=at, **attribution
        )
