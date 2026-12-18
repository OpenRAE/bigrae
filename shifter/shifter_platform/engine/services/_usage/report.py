"""Authorized per-owner usage totals over one selected period (#325).

The report clips every interval to ``[start, cutoff)`` in SQL and groups by
owner, meter, and quantity. It multiplies quantity by the overlap in exact
integer microseconds, so no float rounding enters a total. Unknown quantities
stay in separate totals; they are never counted as zero.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.db import connection
from django.db.migrations.recorder import MigrationRecorder
from django.db.models import DateTimeField, DurationField, ExpressionWrapper, F, Q, Sum, Value
from django.db.models.functions import Coalesce, Greatest, Least
from django.utils import timezone

from engine.models import UsageInterval, UsageMeter
from shared.authorization import AuthorizationRequest, TargetRef
from shared.identity_scope import ResourceScope
from shared.principal_port import resolve_principal

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from shared.authorization import AuthorizationProvider
    from shared.credentials import CredentialContext

READ_USAGE_ACTION = "installation.read_usage"
MAX_PERIOD = timedelta(days=366)
# The migration that created the ledger; no usage exists before it was applied.
_LEDGER_MIGRATION = ("engine", "0131_usage_interval")
_MICROSECOND = timedelta(microseconds=1)
_MICROSECONDS_PER_SECOND = 1_000_000
_DENIED = "Usage read denied"


class UsageReadDenied(ValueError):
    """The caller may not read installation usage."""


class UsagePeriodError(ValueError):
    """The requested period is not a valid bounded UTC period."""


@dataclass(frozen=True, slots=True)
class UsageTotals:
    """One owner's usage in the period, in quantity-seconds."""

    owner_principal_uuid: UUID | None
    user_id: int | None
    compute_instance_seconds: int = 0
    compute_unknown_seconds: int = 0
    storage_gb_seconds: int = 0
    storage_unknown_seconds: int = 0
    ngfw_seconds: int = 0


@dataclass(frozen=True, slots=True)
class UsageReport:
    """Per-owner totals for ``[start, cutoff)`` and the evidence limits."""

    start: datetime
    end: datetime
    cutoff: datetime
    metering_started_at: datetime | None
    rows: tuple[UsageTotals, ...]


# (meter, quantity known) -> the UsageTotals field that accumulates it.
_FIELDS = {
    (UsageMeter.COMPUTE, True): "compute_instance_seconds",
    (UsageMeter.COMPUTE, False): "compute_unknown_seconds",
    (UsageMeter.STORAGE, True): "storage_gb_seconds",
    (UsageMeter.STORAGE, False): "storage_unknown_seconds",
    (UsageMeter.NGFW, True): "ngfw_seconds",
    (UsageMeter.NGFW, False): "ngfw_seconds",
}


def _authorize(actor: CredentialContext, provider: AuthorizationProvider) -> None:
    """Admit only a live principal that holds ``installation.read_usage``; any failure denies."""
    try:
        if actor.kind == "temporary":
            raise UsageReadDenied(_DENIED)
        resolve_principal(actor.principal)
        request = AuthorizationRequest(
            actor.principal, READ_USAGE_ACTION, TargetRef("installation"), ResourceScope("installation"), actor.ceiling
        )
        if not provider.check(request).allowed:
            raise UsageReadDenied(_DENIED)
    except Exception as exc:
        raise UsageReadDenied(_DENIED) from exc


def _validate_period(start: datetime, end: datetime) -> None:
    """Require aware times, ``start < end``, and at most ``MAX_PERIOD``."""
    if timezone.is_naive(start) or timezone.is_naive(end):
        raise UsagePeriodError("The period must use timezone-aware times.")
    if start >= end:
        raise UsagePeriodError("The period start must be earlier than its end.")
    if end - start > MAX_PERIOD:
        raise UsagePeriodError("The period must not be longer than 366 days.")


def _metering_started_at() -> datetime | None:
    """Return when the ledger migration was applied, or None when it is not recorded."""
    app, name = _LEDGER_MIGRATION
    return (
        MigrationRecorder(connection).migration_qs.filter(app=app, name=name).values_list("applied", flat=True).first()
    )


def _overlaps(start: datetime, cutoff: datetime) -> QuerySet[UsageInterval, dict[str, Any]]:
    """Sum each (owner, meter, quantity) group's overlap with ``[start, cutoff)`` in SQL."""
    start_value = Value(start, output_field=DateTimeField())
    cutoff_value = Value(cutoff, output_field=DateTimeField())
    overlap = ExpressionWrapper(
        Least(Coalesce(F("ended_at"), cutoff_value), cutoff_value) - Greatest(F("started_at"), start_value),
        output_field=DurationField(),
    )
    return (
        UsageInterval.objects.filter(Q(started_at__lt=cutoff) & (Q(ended_at__isnull=True) | Q(ended_at__gt=start)))
        .values("owner_principal_uuid", "user_id", "meter", "quantity")
        .annotate(overlap=Sum(overlap))
        .order_by()
    )


def _totals(start: datetime, cutoff: datetime) -> tuple[UsageTotals, ...]:
    """Multiply each group's overlap by its quantity in exact microseconds, one row per owner."""
    micros: defaultdict[tuple[UUID | None, int | None], defaultdict[str, int]] = defaultdict(lambda: defaultdict(int))
    for group in _overlaps(start, cutoff):
        quantity = group["quantity"]
        field = _FIELDS[(group["meter"], quantity is not None)]
        owner = (group["owner_principal_uuid"], group["user_id"])
        micros[owner][field] += (quantity or 1) * (group["overlap"] // _MICROSECOND)
    rows = [
        UsageTotals(
            owner_principal_uuid=owner,
            user_id=user_id,
            **{field: value // _MICROSECONDS_PER_SECOND for field, value in fields.items()},
        )
        for (owner, user_id), fields in micros.items()
    ]
    return tuple(sorted(rows, key=lambda row: (str(row.owner_principal_uuid or ""), row.user_id or 0)))


def usage_report(
    actor: CredentialContext,
    provider: AuthorizationProvider,
    *,
    start: datetime,
    end: datetime,
    now: datetime | None = None,
) -> UsageReport:
    """Return per-owner usage totals for ``[start, end)`` after authorizing the caller.

    Open intervals and a future ``end`` stop at one captured cutoff, the earlier
    of ``end`` and the current time, so every total uses the same instant.
    """
    _authorize(actor, provider)
    _validate_period(start, end)
    cutoff = min(end, now or timezone.now())
    rows = _totals(start, cutoff) if cutoff > start else ()
    return UsageReport(start=start, end=end, cutoff=cutoff, metering_started_at=_metering_started_at(), rows=rows)
