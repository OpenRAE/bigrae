"""Reconcile stale CMS projection rows against authoritative engine state.

Scans for CMS ``RangeInstance`` rows whose status has not advanced despite the
corresponding authoritative ``engine.Range`` having moved forward. When drift
is found the reconciler re-drives the same domain transition the live event
would have triggered.

Operational characteristics:
- One-shot by default (process a bounded batch and exit), suitable for a
  Kubernetes CronJob or AWS scheduled task.
- Optional ``--loop`` mode for persistent deployments.
- Uses ``select_for_update(skip_locked=True)`` to be safe under concurrent
  reconciler instances without blocking.
- Emits WARNING-level log lines whenever drift is detected, giving operators
  an observable signal for lost-event recovery.
- Never logs payloads, secrets, or raw exception reprs (uses safe_log_id /
  safe_log_value from the shared sanitiser).
"""

from __future__ import annotations

import contextlib
import logging
import tempfile
import time
from argparse import ArgumentParser
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from cms import services as cms_services
from cms.handlers.ctf_bridge import ctf_status_delivery_backlog, drain_ctf_status_deliveries
from cms.handlers.range_events import apply_range_status
from cms.models import RangeInstance
from cms.services.secret_rotation import reconcile_pending_secret_rotations
from engine.services import (
    lock_range_status_projection,
    reconcile_disposable_workers,
    reconcile_range_cleanup_verification,
)
from shared.enums import TERMINAL_STATUSES, ResourceStatus
from shared.log_sanitize import safe_log_id

logger = logging.getLogger(__name__)

HEARTBEAT_FILE = Path(tempfile.gettempdir()) / "worker-reconciler-heartbeat"

# ---------------------------------------------------------------------------
# Status recovery relation (which lost transitions the reconciler may repair)
# ---------------------------------------------------------------------------

# The range lifecycle is NOT a single increasing ordinal: a range can be PAUSED
# and then RESUME back to READY. A linear rank wrongly classifies the
# paused/resuming → ready recovery (the lost resume event the reconciler exists
# to repair) as a backward move. Instead we model the legitimate recoveries
# explicitly: for each current CMS status, the set of authoritative engine
# statuses the reconciler may converge it to. Terminal statuses (FAILED,
# DESTROYED) are absorbing — once CMS is terminal the reconciler never moves it,
# so a stale/racy engine read cannot resurrect a finished range. Backward
# regressions (e.g. READY → PROVISIONING) are intentionally absent; the engine
# emits its own forward events for any genuine re-provision.
_RECOVERY_TRANSITIONS: dict[str, frozenset[str]] = {
    ResourceStatus.PENDING.value: frozenset(
        {
            ResourceStatus.PROVISIONING.value,
            ResourceStatus.READY.value,
            ResourceStatus.PAUSING.value,
            ResourceStatus.PAUSED.value,
            ResourceStatus.RESUMING.value,
            ResourceStatus.DESTROYING.value,
            ResourceStatus.DESTROYED.value,
            ResourceStatus.FAILED.value,
        }
    ),
    ResourceStatus.PROVISIONING.value: frozenset(
        {
            ResourceStatus.READY.value,
            ResourceStatus.PAUSING.value,
            ResourceStatus.PAUSED.value,
            ResourceStatus.RESUMING.value,
            ResourceStatus.DESTROYING.value,
            ResourceStatus.DESTROYED.value,
            ResourceStatus.FAILED.value,
        }
    ),
    ResourceStatus.READY.value: frozenset(
        {
            ResourceStatus.PAUSING.value,
            ResourceStatus.PAUSED.value,
            ResourceStatus.RESUMING.value,
            ResourceStatus.DESTROYING.value,
            ResourceStatus.DESTROYED.value,
            ResourceStatus.FAILED.value,
        }
    ),
    ResourceStatus.PAUSING.value: frozenset(
        {
            ResourceStatus.PAUSED.value,
            ResourceStatus.RESUMING.value,
            ResourceStatus.READY.value,
            ResourceStatus.DESTROYING.value,
            ResourceStatus.DESTROYED.value,
            ResourceStatus.FAILED.value,
        }
    ),
    ResourceStatus.PAUSED.value: frozenset(
        {
            ResourceStatus.RESUMING.value,
            ResourceStatus.READY.value,
            ResourceStatus.DESTROYING.value,
            ResourceStatus.DESTROYED.value,
            ResourceStatus.FAILED.value,
        }
    ),
    ResourceStatus.RESUMING.value: frozenset(
        {
            ResourceStatus.READY.value,
            ResourceStatus.PAUSING.value,
            ResourceStatus.PAUSED.value,
            ResourceStatus.DESTROYING.value,
            ResourceStatus.DESTROYED.value,
            ResourceStatus.FAILED.value,
        }
    ),
    ResourceStatus.DESTROYING.value: frozenset(
        {
            ResourceStatus.DESTROYED.value,
            ResourceStatus.FAILED.value,
        }
    ),
    ResourceStatus.DESTROYED.value: frozenset(),
    ResourceStatus.FAILED.value: frozenset(),
}

_TERMINAL_STATUS_VALUES: frozenset[str] = frozenset(s.value for s in TERMINAL_STATUSES)


def _is_allowed_recovery(from_status: str, to_status: str) -> bool:
    """Return True if converging from → to is a legitimate lost-event recovery.

    Uses the explicit ``_RECOVERY_TRANSITIONS`` relation rather than a total
    order, so paused/resuming → ready (the resume recovery) is permitted while
    backward regressions and moves out of terminal states are not. Unknown
    ``from_status`` values map to the empty set (no recovery).
    """
    return to_status in _RECOVERY_TRANSITIONS.get(from_status, frozenset())


# ---------------------------------------------------------------------------
# Reconcile functions
# ---------------------------------------------------------------------------


def _apply_locked_range_instance(instance: RangeInstance) -> str:
    """Hold the CMS and Engine locks while reconciling one range."""
    try:
        with transaction.atomic():
            current = (
                RangeInstance.all_objects.select_for_update(of=("self",))
                .select_related("request")
                .filter(pk=instance.pk, updated_at=instance.updated_at)
                .first()
            )
            return "skipped" if current is None else _reconcile_locked_projection(current)
    except Exception:
        logger.exception("Range reconciliation failed for pk=%s", safe_log_id(instance.pk))
        return "failed"


def _reconcile_locked_projection(current: RangeInstance) -> str:
    """Read Engine state after CMS is locked and apply an allowed recovery."""
    request_id = current.request.request_id if current.request else None
    projection = lock_range_status_projection(request_id=request_id, range_id=current.range_id)
    if projection is None:
        logger.warning("No matching Engine range for CMS range pk=%s", safe_log_id(current.pk))
        return "no_engine_range"
    range_id, status = projection
    if (current.is_deleted and status not in _TERMINAL_STATUS_VALUES) or (
        current.status != status and not _is_allowed_recovery(current.status, status)
    ):
        return "skipped"
    fields = None
    if current.range_id is None:
        current.range_id = range_id
        fields = ["range_id"]
    changed = apply_range_status(current, status, extra_update_fields=fields)
    return "reconciled" if changed or fields else "converged"


def stale_range_instances_queryset(cutoff: datetime, batch_size: int) -> QuerySet[RangeInstance]:
    """Locked batch of stale range rows, including cleanup in progress.

    ``of=("self",)`` scopes ``FOR UPDATE`` to the ``RangeInstance`` base table:
    ``select_related("request")`` LEFT-joins a nullable FK, and Postgres rejects
    ``FOR UPDATE`` on the nullable side of an outer join (#1395). SQLite drops
    row locking entirely, which is why this only surfaced against Postgres.
    """
    return (
        RangeInstance.all_objects.filter(
            Q(deleted_at__isnull=True) | Q(status=ResourceStatus.DESTROYING.value),
            status__in=[s.value for s in ResourceStatus if s.value not in _TERMINAL_STATUS_VALUES],
            updated_at__lt=cutoff,
        )
        .select_related("request")
        .select_for_update(skip_locked=True, of=("self",))[:batch_size]
    )


def reconcile_range_instances(
    stale_seconds: int,
    batch_size: int,
) -> dict[str, int]:
    """Reconcile stale RangeInstance rows against authoritative engine.Range status.

    Args:
        stale_seconds: Minimum age (in seconds) of ``updated_at`` before a row
            is considered stale.
        batch_size: Maximum number of rows to process in this run.

    Returns:
        Counts dict with keys ``reconciled``, ``converged``, ``skipped``,
        ``no_engine_range``.
    """
    cutoff = timezone.now() - timedelta(seconds=stale_seconds)
    counts: dict[str, int] = {
        "reconciled": 0,
        "converged": 0,
        "skipped": 0,
        "no_engine_range": 0,
        "failed": 0,
    }

    with transaction.atomic():
        stale_instances = list(stale_range_instances_queryset(cutoff, batch_size))

    for instance in stale_instances:
        counts[_apply_locked_range_instance(instance)] += 1

    return counts


# ---------------------------------------------------------------------------
# Management command
# ---------------------------------------------------------------------------


class Command(BaseCommand):
    """Reconcile stale CMS projection rows against authoritative engine state.

    Scans for RangeInstance rows whose status has not advanced despite the
    corresponding engine.Range having moved forward, and re-drives the
    appropriate domain transition. Runs once by default (suitable for a
    CronJob); use --loop for persistent polling.
    """

    help = (
        "Reconcile stale CMS RangeInstance rows against authoritative "
        "engine.Range status. Runs once by default (suitable "
        "for a CronJob); use --loop for persistent polling."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--loop",
            action="store_true",
            default=False,
            help="Run in a continuous loop instead of exiting after one batch.",
        )
        parser.add_argument(
            "--interval",
            type=int,
            default=60,
            help="Seconds between loop iterations (only used with --loop). Default: 60.",
        )
        parser.add_argument(
            "--stale-seconds",
            type=int,
            default=None,
            help=("Override RANGE_RECONCILE_STALE_SECONDS for this run. Defaults to the settings value."),
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=None,
            help=("Override RANGE_RECONCILE_BATCH_SIZE for this run. Defaults to the settings value."),
        )

    def handle(self, *args, **options) -> None:
        stale_seconds: int = options["stale_seconds"] or getattr(settings, "RANGE_RECONCILE_STALE_SECONDS", 300)
        batch_size: int = options["batch_size"] or getattr(settings, "RANGE_RECONCILE_BATCH_SIZE", 100)
        loop: bool = options["loop"]
        interval: int = options["interval"]

        logger.info(
            "reconcile_range_events: starting (stale_seconds=%d batch_size=%d loop=%s)",
            stale_seconds,
            batch_size,
            loop,
        )

        while True:
            self._run_once(stale_seconds, batch_size)
            if not loop:
                break
            self._touch_heartbeat()
            time.sleep(interval)

    def _touch_heartbeat(self) -> None:
        """Touch the liveness heartbeat file after each loop iteration."""
        try:
            HEARTBEAT_FILE.touch()
        except OSError:
            logger.warning("Failed to update heartbeat file: %s", HEARTBEAT_FILE)

    def _cleanup_heartbeat(self) -> None:
        """Remove the heartbeat file on graceful shutdown."""
        if HEARTBEAT_FILE.exists():
            with contextlib.suppress(OSError):
                HEARTBEAT_FILE.unlink()

    def _run_once(self, stale_seconds: int, batch_size: int) -> None:
        """Execute one reconciliation pass and log the summary."""
        ctf_delivered = drain_ctf_status_deliveries(limit=batch_size)
        ctf_backlog = ctf_status_delivery_backlog()
        ri_counts = reconcile_range_instances(stale_seconds, batch_size)

        lease_counts = cms_services.expire_due_ranges(batch_size=batch_size)

        self._reconcile_workers(batch_size)
        self._reconcile_range_cleanup(batch_size)
        self._reconcile_secret_rotations()

        total_reconciled = ri_counts["reconciled"]
        total_converged = ri_counts["converged"]
        total_skipped = ri_counts["skipped"]
        total_no_engine = ri_counts["no_engine_range"]

        log_fn = logger.warning if total_reconciled > 0 or ctf_backlog["retrying"] > 0 else logger.info
        log_fn(
            "reconcile_range_events: pass complete — "
            "reconciled=%d converged=%d skipped=%d no_engine_range=%d "
            "expired=%d expiry_failed=%d ctf_delivered=%d ctf_pending=%d ctf_retrying=%d "
            "ctf_oldest_pending_seconds=%d (range_instances: %r)",
            total_reconciled,
            total_converged,
            total_skipped,
            total_no_engine,
            lease_counts["expired"],
            lease_counts["failed"],
            ctf_delivered,
            ctf_backlog["pending"],
            ctf_backlog["retrying"],
            ctf_backlog["oldest_age_seconds"],
            ri_counts,
        )

    def _reconcile_workers(self, batch_size: int) -> None:
        """Retire only due, unheld native workers through their owning service."""

        try:
            reconcile_disposable_workers(limit=min(batch_size, 100))
        except Exception:  # noqa: BLE001  # isolate bounded cleanup without exposing provider diagnostics
            logger.warning("reconcile_range_events: worker recovery pass failed")

    def _reconcile_range_cleanup(self, batch_size: int) -> None:
        """Retry ordinary unknown cleanup through the same native Engine service."""

        try:
            queued = reconcile_range_cleanup_verification(limit=min(batch_size, 100))
            if queued:
                logger.info("reconcile_range_events: queued %d cleanup verification retries", queued)
        except Exception:  # noqa: BLE001  # isolate recovery without exposing provider diagnostics
            logger.warning("reconcile_range_events: range cleanup recovery pass failed")

    def _reconcile_secret_rotations(self) -> None:
        """Advance pending secret rotations and restore 'never' automatically (#3032)."""

        try:
            updated = int(reconcile_pending_secret_rotations())
            if updated > 0:
                logger.info("reconcile_range_events: secret rotation reconciliation pass updated state")
        except Exception:  # noqa: BLE001  # isolate recovery without exposing provider diagnostics
            logger.warning("reconcile_range_events: secret rotation reconciliation pass failed")
