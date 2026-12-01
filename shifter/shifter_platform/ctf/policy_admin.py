"""Read-only operator inspection of CTF event records (#3040).

Each tuple is the complete field allowlist. Solutions, flags, invite codes, the
participant password override, claim tokens, recorded credentials, raw
configuration, and error bodies stay out. The organizer surface owns
participants, submissions, awards, files, and registration requests.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ctf.models import CTFBracket, CTFChallenge, CTFEvent, CTFScheduledTask, CTFTeam
from shared.admin_policy import InspectionView, inspection_registrations

if TYPE_CHECKING:
    from django.db.models import Model

    from shared.admin_policy import PolicyReadOnlyAdmin

INSPECTION_VIEWS = (
    InspectionView(
        CTFEvent,
        (
            "name",
            "status",
            "event_start",
            "event_end",
            "team_mode",
            "scenario_id",
            "scope_kind",
            "registration_deadline",
            "max_participants",
            "team_size_limit",
            "scoring_mode",
            "scoreboard_visibility",
            "event_timezone",
            "spare_range_count",
            "range_spinup_minutes",
            "auto_cleanup",
            "cleanup_delay_hours",
            "public_registration_enabled",
            "authorization_publication_state",
            "owner_principal_uuid",
            "created_at",
            "updated_at",
        ),
        list_filter=("status", "team_mode"),
        search_fields=("name",),
    ),
    InspectionView(
        CTFChallenge,
        (
            "name",
            "event",
            "category",
            "points",
            "visibility",
            "release_time",
            "difficulty",
            "order",
            "max_attempts",
            "minimum_points",
            "decay_function",
            "decay_solve_count",
            "target_instance_name",
            "target_port",
            "created_at",
            "updated_at",
        ),
        list_filter=("category", "visibility"),
        search_fields=("name",),
    ),
    InspectionView(
        CTFBracket,
        ("name", "event", "display_order", "created_at", "updated_at"),
        search_fields=("name",),
    ),
    InspectionView(
        CTFTeam,
        ("name", "event", "cached_member_count", "cached_score", "cached_solve_count", "last_solve_at", "created_at"),
        search_fields=("name",),
    ),
    InspectionView(
        CTFScheduledTask,
        (
            "task_type",
            "event",
            "status",
            "scheduled_for",
            "executed_at",
            "retry_count",
            "max_retries",
            "created_at",
            "updated_at",
        ),
        list_filter=("task_type", "status"),
    ),
)


def policy_admin_registrations() -> tuple[tuple[type[Model], type[PolicyReadOnlyAdmin]], ...]:
    """Return CTF-owned read-only admin registrations to the composition root."""
    return inspection_registrations(INSPECTION_VIEWS)
