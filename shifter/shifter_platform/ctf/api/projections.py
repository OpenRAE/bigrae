"""Server-owned participant-safe projections for the canonical CTF API.

These functions are the single place the participant ``/api/v1/ctf/me/*`` reads
are shaped. They compose the already-audited ``ctf.services.*`` facades and
return plain dicts that the DRF serializers in :mod:`ctf.api.serializers` type.

Permission-sensitive fields (flag hashes, validator config,
solutions, unreleased/hidden content, other participants' scores) are filtered
here, server-side, so the participant surface can never leak them regardless of
what the client requests. Domain correctness (availability policy, prerequisite
gating, scoring) stays in the service layer; these helpers only marshal a
participant-safe view of it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ctf.api.organizer._base import _participant_username
from ctf.models import CTFChallengeRating, CTFSubmission
from ctf.services.attachment import get_challenge_files
from ctf.services.challenge._challenge_read import get_available_challenges
from ctf.services.challenge._prerequisites import check_prerequisites_met
from ctf.services.hint import get_hints, get_total_hint_penalty, get_unlocked_hints
from ctf.services.notification.live import effective_live_kinds
from ctf.services.participant.play import (
    challenge_points_lost,
    compute_attempt_state,
    compute_hint_purchase_info,
    hint_point_costs,
    resolve_target_connection_info,
)
from ctf.services.scoring._stats import get_challenge_statistics
from ctf.services.submission import get_challenge_rating, get_participant_submissions

if TYPE_CHECKING:
    from uuid import UUID

    from ctf.models import CTFChallenge, CTFEvent, CTFParticipant
    from shared.credentials import CredentialContext


def participant_current_event(participant: CTFParticipant) -> dict[str, Any]:
    """Return the participant's current event plus their own participant state.

    The event fields are the read-only shape the participant workspace needs to
    render (scoring mode, team mode, scoreboard/attempt policy, window). No
    organizer-only configuration (range_config, reminder schedule, spare counts,
    email templates) is included.
    """
    event = participant.event
    return {
        "event": {
            "id": str(event.id),
            "name": event.name,
            "description": event.description,
            "status": event.status,
            "team_mode": event.team_mode,
            "scoring_mode": event.scoring_mode,
            "rating_visibility": event.rating_visibility,
            "submission_history_visible": event.submission_history_visible,
            "attempt_limit_mode": event.attempt_limit_mode,
            "scoreboard_visible": event.scoreboard_visible,
            "scoreboard_visibility": event.scoreboard_visibility,
            "event_start": event.event_start,
            "event_end": event.event_end,
            "registration_deadline": event.effective_registration_deadline,
            "rules": event.rules,
            "logo_url": event.logo_url,
            "theme_color": event.theme_color,
            "live_notifications": effective_live_kinds(event),
        },
        "participant": _participant_self(participant),
    }


def _participant_self(participant: CTFParticipant) -> dict[str, Any]:
    """Return the participant's own state (never another participant's)."""
    team = participant.team
    bracket = participant.bracket
    return {
        "id": str(participant.id),
        "name": participant.name,
        "status": participant.status,
        "role": participant.role,
        "affiliation": participant.affiliation,
        "range_status": participant.range_status,
        "cached_score": participant.cached_score,
        "cached_solve_count": participant.cached_solve_count,
        "team": {"id": str(team.id), "name": team.name} if team is not None else None,
        "bracket": {"id": str(bracket.id), "name": bracket.name} if bracket is not None else None,
    }


def participant_challenge_list(participant: CTFParticipant) -> list[dict[str, Any]]:
    """Return the participant-safe browse list of available challenges.

    Uses the availability policy in :func:`ctf.services.challenge._challenge_read.get_available_challenges`
    (hidden/unreleased excluded, prerequisite-gated challenges excluded for this
    participant) and overlays this participant's own solve state. Flag hashes,
    flag formats, solutions, and validator config are never included.
    """
    challenges = get_available_challenges(participant.event_id, participant_id=participant.id).prefetch_related(
        "tags", "topics"
    )
    solved_ids = set(
        get_participant_submissions(participant.id).filter(is_correct=True).values_list("challenge_id", flat=True)
    )
    team_solvers = _team_first_solvers(participant)
    return [
        {
            "id": str(challenge.id),
            "name": challenge.name,
            "category": challenge.category,
            "points": challenge.points,
            "difficulty": challenge.difficulty,
            "order": challenge.order,
            "solved": challenge.id in solved_ids,
            "team_solved": challenge.id in team_solvers,
            "team_solved_by": team_solvers.get(challenge.id),
            "tags": [tag.name for tag in challenge.tags.all()],
            "topics": [topic.name for topic in challenge.topics.all()],
        }
        for challenge in challenges
    ]


def participant_submissions(participant: CTFParticipant) -> list[dict[str, Any]]:
    """Return the participant's own submission history, newest first (#3002).

    ``submitted_flag`` is the stored submitted value of a correct row on a live
    challenge and ``None`` otherwise (ADR-028). It never comes from the authored ``CTFFlag``
    answers, and a signed receipt keeps its stored redaction marker. The caller
    MUST have admitted ``participant`` for the current credential.
    """
    return [
        {
            "id": str(submission.id),
            "challenge_id": str(submission.challenge_id),
            "challenge_name": submission.challenge.name,
            "is_correct": submission.is_correct,
            "points_awarded": submission.points_awarded,
            "attempt_number": submission.attempt_number,
            "submitted_at": submission.submitted_at,
            "submitted_flag": _disclosed_flag(submission),
        }
        for submission in get_participant_submissions(participant.id)
    ]


CHALLENGE_ATTEMPT_PAGE_SIZE = 100


def challenge_attempts(participant: CTFParticipant, challenge: CTFChallenge, page: int) -> dict[str, Any]:
    """Return one page of the participant's own attempts on one challenge, newest first (ADR-028-R4).

    Each row carries the stored submitted value, correct or not; a signed receipt
    keeps its stored redaction marker. The caller MUST have admitted
    ``participant`` for the challenge's event, applied the challenge read gate,
    and checked that the event shows participant history.
    """
    attempts = get_participant_submissions(participant.id, challenge.id).order_by("-submitted_at", "-id")
    start = (page - 1) * CHALLENGE_ATTEMPT_PAGE_SIZE
    stop = start + CHALLENGE_ATTEMPT_PAGE_SIZE
    total = attempts.count()
    return {
        "submissions": [
            {
                "id": str(submission.id),
                "is_correct": submission.is_correct,
                "points_awarded": submission.points_awarded,
                "attempt_number": submission.attempt_number,
                "submitted_at": submission.submitted_at,
                "submitted_flag": submission.submitted_flag,
            }
            for submission in attempts[start:stop]
        ],
        "total": total,
        "page": page,
        "next_page": page + 1 if stop < total else None,
        "history_visible": True,
    }


def _disclosed_flag(submission: CTFSubmission) -> str | None:
    """Return the stored value of a correct submission on a live challenge, else ``None``.

    ``select_related`` does not apply the challenge's soft-delete manager, so a
    retained submission on a deleted challenge keeps its metadata but no value.
    """
    if submission.is_correct and submission.challenge.deleted_at is None:
        return submission.submitted_flag
    return None


def _team_first_solvers(participant: CTFParticipant, challenge_id: UUID | None = None) -> dict[UUID, str]:
    """Map each challenge the participant's team has solved to its first solver's display name.

    The first solver is the current team member with the earliest correct
    submission (ties broken by submission id). A teammate's solve counts once
    for the team, so the browse list and the detail page show it with that name.
    The participant's own solves are included. Soft-deleted members and teams
    are excluded. The map is empty outside team mode or for an unteamed
    participant.
    """
    if not participant.event.team_mode or participant.team_id is None:
        return {}
    qs = CTFSubmission.objects.filter(
        participant__team_id=participant.team_id,
        participant__event_id=participant.event_id,
        participant__deleted_at__isnull=True,
        participant__team__deleted_at__isnull=True,
        is_correct=True,
    )
    if challenge_id is not None:
        qs = qs.filter(challenge_id=challenge_id)
    first_solvers: dict[UUID, str] = {}
    for solved_id, solver_name in qs.order_by("submitted_at", "id").values_list("challenge_id", "participant__name"):
        first_solvers.setdefault(solved_id, solver_name)
    return first_solvers


def participant_team(participant: CTFParticipant) -> dict[str, Any] | None:
    """Return the participant's team and its members, or ``None`` when unteamed.

    Only teammate display names are exposed (no per-member scores or accounts),
    and only for the participant's own team. Returns ``None`` for solo events or
    an unassigned participant so the caller can render an empty state.
    """
    team = participant.team
    if team is None:
        return None
    members = team.members.filter(deleted_at__isnull=True).order_by("name")
    is_captain = team.captain_id == participant.pk
    return {
        "id": str(team.id),
        "name": team.name,
        "members": [
            {
                "id": str(member.id),
                "name": member.name,
                "is_captain": member.id == team.captain_id,
            }
            for member in members
        ],
        "is_captain": is_captain,
        "team_size_limit": team.event.team_size_limit,
        # The invite code is the joining secret; only the captain sees it, and
        # only while it is still valid (not spent, not expired) (CTF-504).
        "invite_code": team.invite_code if (is_captain and team.invite_code_is_valid) else None,
        # Code settings are shown to the captain only.
        "invite_code_single_use": team.invite_code_single_use if is_captain else None,
        "invite_code_expires_at": team.invite_code_expires_at if is_captain else None,
    }


def participant_challenge_detail(
    participant: CTFParticipant, challenge: CTFChallenge, *, credential: CredentialContext
) -> dict[str, Any]:
    """Return the participant-safe detail projection for one challenge.

    Composes the canonical challenge / hint / submission / scoring services and
    the shared play helpers (:mod:`ctf.services.participant.play`). The flag
    hash and validator configuration are never included. The flag-format hint
    is included as guidance only. Hint text is present only for hints this
    participant has unlocked. The solution is surfaced only once the event has
    ended/archived, matching the legacy participant-detail policy. The caller MUST have already asserted the
    challenge is readable for this participant.
    """
    event = participant.event
    submissions = get_participant_submissions(participant.id, challenge_id=challenge.id)
    is_solved = submissions.filter(is_correct=True).exists()
    team_solvers = _team_first_solvers(participant, challenge.id)

    all_hints = list(get_hints(challenge.id))
    unlocked_ids = {hint.id for hint in get_unlocked_hints(participant.id, challenge.id)}
    total_hint_penalty = get_total_hint_penalty(participant.id, challenge.id)
    hint_purchase = compute_hint_purchase_info(event, challenge, all_hints, unlocked_ids, total_hint_penalty)
    hint_costs = hint_point_costs(event, challenge, all_hints)
    next_hint = hint_purchase["next_hint"]

    prereqs_met, unmet = check_prerequisites_met(challenge.id, participant.id)
    attempt_count, timeout_retry_after, attempts_remaining = compute_attempt_state(
        challenge, participant, submissions, submissions.count()
    )
    show_solution = bool(challenge.solution and event.status in ("ended", "archived"))

    return {
        "id": str(challenge.id),
        "name": challenge.name,
        "description": challenge.description,
        "category": challenge.category,
        "tags": [tag.name for tag in challenge.tags.all()],
        "topics": [topic.name for topic in challenge.topics.all()],
        "points": challenge.points,
        "difficulty": challenge.difficulty,
        "flag_format": challenge.flag_format,
        "max_attempts": challenge.max_attempts,
        "attempt_limit_mode": event.attempt_limit_mode,
        "solved": is_solved,
        "team_solved": challenge.id in team_solvers,
        "team_solved_by": team_solvers.get(challenge.id),
        "attempt_count": attempt_count,
        "attempts_remaining": attempts_remaining,
        "timeout_retry_after": timeout_retry_after,
        "hints": [
            {
                "id": str(hint.id),
                "order": hint.order,
                "penalty": hint.penalty,
                "cost_points": hint_costs[hint.id],
                "unlocked": hint.id in unlocked_ids,
                "text": hint.text if hint.id in unlocked_ids else None,
            }
            for hint in all_hints
        ],
        "next_hint_id": str(next_hint.id) if next_hint is not None else None,
        "next_hint_cost": hint_purchase["next_hint_cost"],
        "points_after_next_hint": hint_purchase["points_after_next_hint"],
        "total_hint_penalty": total_hint_penalty,
        "total_hint_penalty_points": challenge_points_lost(event, challenge, total_hint_penalty),
        "files": [
            {
                "id": str(challenge_file.id),
                "filename": challenge_file.filename,
                "display_name": challenge_file.display_name,
                "size_bytes": challenge_file.file_size_bytes,
                "content_type": challenge_file.content_type,
            }
            for challenge_file in get_challenge_files(challenge.id)
        ],
        "prerequisites_met": prereqs_met,
        "unmet_prerequisites": [{"id": str(required.id), "name": required.name} for required in unmet],
        "connection_info": resolve_target_connection_info(challenge, participant, credential=credential),
        # CTF-110: a LOCKED challenge is readable but not submittable; the SPA
        # uses this to replace the submit form with a locked notice.
        "locked": challenge.is_visibility_locked,
        "show_solution": show_solution,
        "solution": challenge.solution if show_solution else None,
        "rating": _participant_rating(event, participant, challenge),
        "statistics": _participant_challenge_stats(event, challenge),
    }


def _participant_challenge_stats(event: CTFEvent, challenge: CTFChallenge) -> dict[str, Any] | None:
    """Return per-challenge statistics for the participant, or ``None`` (CTF-407).

    ``None`` when the event does not publish statistics to participants; the
    aggregate query is skipped in that case. When enabled, the four metrics come
    from the one canonical scoring read, so participants and organizers see the
    same definition.
    """
    if not event.participant_challenge_stats_visible:
        return None

    return get_challenge_statistics(challenge.id)


def _participant_rating(event: CTFEvent, participant: CTFParticipant, challenge: CTFChallenge) -> dict[str, Any] | None:
    """Return the challenge rating projection for the participant, or None.

    ``None`` when ratings are disabled for the event. The aggregate average and
    count are surfaced only when rating visibility is ``public``; the
    participant's own rating is always included so they can see/adjust it.
    """
    if event.rating_visibility == "disabled":
        return None

    own = CTFChallengeRating.objects.filter(participant=participant, challenge=challenge).first()
    public = event.rating_visibility == "public"
    aggregate = get_challenge_rating(challenge.id) if public else {"average": None, "count": 0}
    return {
        "average": aggregate["average"],
        "count": aggregate["count"],
        "own_rating": own.value if own is not None else None,
        "public": public,
    }


def participant_profile(participant: CTFParticipant) -> dict[str, Any]:
    """Event-scoped profile for the me-surface (CTF-610).

    Platform identity (username) appears only for isolated CTF accounts; the
    solve history itself lives on the submissions endpoint.
    """
    return {
        "id": str(participant.id),
        "name": participant.name,
        "affiliation": participant.affiliation,
        "time_zone": participant.time_zone,
        "email": participant.email,
        "username": _participant_username(participant),
        "role": participant.role,
        "status": participant.status,
        "event": {"id": str(participant.event.id), "name": participant.event.name},
        "score": participant.cached_score,
        "solve_count": participant.cached_solve_count,
    }
