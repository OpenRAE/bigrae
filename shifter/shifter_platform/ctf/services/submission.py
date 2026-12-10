"""CTF Submission service.

Provides business logic for flag submission and scoring.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Q, QuerySet

from ctf.enums import LiveNotificationKind, ScoringMode
from ctf.exceptions import CTFNotFoundError, CTFValidationError
from ctf.models import (
    CTFChallenge,
    CTFChallengeRating,
    CTFParticipant,
    CTFSubmission,
)
from ctf.services.challenge._access import assert_challenge_available_for_participant
from ctf.services.challenge._flag_verify import verify_flag
from ctf.services.notification.live import request_live_notice, request_position_reconcile
from ctf.services.participant.queries import assert_participant_can_compete
from ctf.services.scoring._maintenance import apply_dynamic_decay, recompute_participant_score, recompute_team_score
from ctf.services.submission_gates import (
    _check_attempt_limit_or_raise,
    _check_submission_cooldown_or_raise,
)
from ctf.services.submission_receipts import (
    SubmissionDecision,
    consume_receipt,
    revalidate_receipt_for_commit,
    verify_and_score,
)
from ctf.services.webhook import emit_webhook
from shared.log_sanitize import safe_log_value

logger = logging.getLogger(__name__)
_REDACTED_RECEIPT = "[signed receipt redacted]"

# Pacing gates split out for size (python:S104); same-transaction semantics.


def _validate_submitted_flag(submitted_flag: object) -> str:
    """Reject values that cannot be persisted before any verifier can run."""
    if not isinstance(submitted_flag, str):
        raise CTFValidationError("Submitted flag must be a string")
    storage_limit = CTFSubmission._meta.get_field("submitted_flag").max_length
    if storage_limit is not None and len(submitted_flag) > storage_limit:
        raise CTFValidationError(
            "Submitted flag exceeds the maximum length",
            details={"max_length": storage_limit},
        )
    return submitted_flag


def _load_submission_entities(participant_id: UUID, challenge_id: UUID) -> tuple[CTFParticipant, CTFChallenge]:
    """Load the submitting participant and target challenge or raise not-found."""
    try:
        participant = CTFParticipant.objects.select_related("event").get(pk=participant_id)
    except CTFParticipant.DoesNotExist:
        raise CTFNotFoundError(
            f"Participant {participant_id} not found",
            details={"participant_id": str(participant_id)},
        ) from None

    try:
        challenge = CTFChallenge.objects.select_related("event").get(pk=challenge_id)
    except CTFChallenge.DoesNotExist:
        raise CTFNotFoundError(
            f"Challenge {challenge_id} not found",
            details={"challenge_id": str(challenge_id)},
        ) from None
    return participant, challenge


def _record_submission_locked(
    participant: CTFParticipant,
    challenge: CTFChallenge,
    submitted_flag: str,
    *,
    decision: SubmissionDecision,
    ip_address: str | None,
) -> CTFSubmission:
    """Re-check gating under the participant lock, insert, and maintain scores.

    Serializes per participant so the already-solved / attempt-limit / cooldown
    checks and the INSERT cannot interleave with a concurrent submission for
    the same challenge (#1135, #1137). Without the lock two concurrent correct
    submissions both passed the already-solved check and double-scored, and
    concurrent wrong guesses both passed the max_attempts cap. The reads below
    run under select_for_update so they are authoritative; the partial unique
    constraint on (participant, challenge) WHERE is_correct is the DB backstop.
    """
    event = participant.event
    challenge_id = challenge.id
    dynamic_mode = event.scoring_mode == ScoringMode.DYNAMIC.value
    with transaction.atomic():
        # Lock only the participant and challenge rows, and with NO KEY UPDATE: the
        # submission never changes their keys. A FOR UPDATE lock here blocked the
        # key-share locks that an event-wide communication release takes on
        # participant rows while it holds the event row, and the submission's own
        # foreign-key checks then waited on that event row: a deadlock.
        locked_participant = (
            CTFParticipant.objects.select_for_update(no_key=True, of=("self",))
            .select_related("event")
            .get(pk=participant.id)
        )
        # The challenge lock is the shared fence for receipt context and dynamic
        # scoring. Legacy static/regex/HTTP submissions retain the same behavior;
        # they simply gain a final availability check against the locked rows.
        locked_challenge = (
            CTFChallenge.objects.select_for_update(no_key=True, of=("self",))
            .select_related("event")
            .get(pk=challenge.pk)
        )

        assert_participant_can_compete(locked_participant, validate_team=True)
        assert_challenge_available_for_participant(locked_participant, locked_challenge)
        if decision.receipt_evidence is not None:
            revalidate_receipt_for_commit(decision.receipt_evidence, locked_participant, locked_challenge)

        submissions = CTFSubmission.objects.filter(participant=locked_participant, challenge=locked_challenge)
        if submissions.filter(is_correct=True).exists():
            raise CTFValidationError(
                "Challenge already solved",
                code="CTF_ALREADY_SOLVED",
                details={"challenge_id": str(challenge_id)},
            )
        attempt_count = _check_attempt_limit_or_raise(submissions, event, challenge, challenge_id)
        _check_submission_cooldown_or_raise(participant, challenge, challenge_id)

        try:
            submission = CTFSubmission.objects.create(
                participant=locked_participant,
                challenge=locked_challenge,
                submitted_flag=_REDACTED_RECEIPT if decision.sensitive_submission else submitted_flag,
                is_correct=decision.is_correct,
                points_awarded=decision.points,
                attempt_number=attempt_count + 1,
                ip_address=ip_address,
            )
        except IntegrityError as exc:
            # ctf_unique_correct_submission backstop: another correct submission
            # for this (participant, challenge) committed first.
            raise CTFValidationError(
                "Challenge already solved",
                code="CTF_ALREADY_SOLVED",
                details={"challenge_id": str(challenge_id)},
            ) from exc

        # Update participant last active
        locked_participant.update_last_active()

        if decision.is_correct and decision.receipt_evidence is not None:
            consume_receipt(submission, decision.receipt_evidence)

        first_blood = _maintain_scores(
            submission,
            locked_participant,
            locked_challenge,
            is_correct=decision.is_correct,
            dynamic_mode=dynamic_mode,
        )
        if decision.is_correct:
            _request_live_work(locked_challenge, first_blood=first_blood)

    _emit_solve_events(submission, participant, challenge, is_correct=decision.is_correct, first_blood=first_blood)

    return submission


def _maintain_scores(
    submission: CTFSubmission,
    participant: CTFParticipant,
    challenge: CTFChallenge,
    *,
    is_correct: bool,
    dynamic_mode: bool,
) -> bool:
    """Maintain leaderboard state and report whether this is first blood."""
    if dynamic_mode and is_correct:
        apply_dynamic_decay(challenge)
        submission.refresh_from_db(fields=["points_awarded"])
    elif is_correct:
        recompute_participant_score(participant.id)
        recompute_team_score(participant.team_id)
    return is_correct and CTFSubmission.objects.filter(challenge=challenge, is_correct=True).count() == 1


def _request_live_work(challenge: CTFChallenge, *, first_blood: bool) -> None:
    """Queue live notification work in the solve transaction (CTF-802, ADR-072)."""
    request_position_reconcile(challenge.event_id)
    if first_blood:
        request_live_notice(challenge.event, LiveNotificationKind.FIRST_BLOOD, challenge.pk)


def _emit_solve_events(
    submission: CTFSubmission,
    participant: CTFParticipant,
    challenge: CTFChallenge,
    *,
    is_correct: bool,
    first_blood: bool,
) -> None:
    """Emit solve fanout after the authoritative transaction commits."""
    if not is_correct:
        return

    solve_data = {
        "challenge_id": str(challenge.pk),
        "challenge_name": challenge.name,
        "participant_id": str(participant.pk),
        "participant_name": participant.name,
        "points": submission.points_awarded,
    }
    emit_webhook(challenge.event, "flag_solve", solve_data)
    if first_blood:
        emit_webhook(challenge.event, "first_blood", solve_data)


def submit_flag(
    participant_id: UUID,
    challenge_id: UUID,
    submitted_flag: str,
    ip_address: str | None = None,
) -> CTFSubmission:
    """Submit a flag for a challenge.

    Orchestrates the explicit units: entity loading, the shared availability
    policy, lock-free verification/scoring, and the locked attempt recording.

    Args:
        participant_id: UUID of the participant.
        challenge_id: UUID of the challenge.
        submitted_flag: The flag value submitted.
        ip_address: Client IP address for audit.

    Returns:
        The CTFSubmission instance.

    Raises:
        CTFNotFoundError: If participant or challenge doesn't exist.
        CTFStateError: If event is not active or challenge not released.
        CTFRateLimitError: If max attempts exceeded.
        CTFValidationError: If submission is invalid.
    """
    submitted_flag = _validate_submitted_flag(submitted_flag)

    logger.debug(
        "Flag submission: participant=%s, challenge=%s",
        participant_id,
        safe_log_value(challenge_id),
    )

    participant, challenge = _load_submission_entities(participant_id, challenge_id)

    # Compete gate before any flag verification work: refuses unregistered,
    # disqualified, and banned rows plus observers (CTF-604/605/609). A teamless
    # participant competes as an individual (#3000); validate_team only rejects a
    # stale or cross-event team reference, never the absence of a team.
    assert_participant_can_compete(participant, validate_team=True)

    # Issue #769: shared participant→challenge availability policy. Same
    # contract as use_hint(), so hints can never be easier to obtain than
    # flag submission. Covers event match, ACTIVE status, competition
    # window (CTF-702), visibility, release state, and prerequisites.
    assert_challenge_available_for_participant(participant, challenge)

    decision = verify_and_score(
        participant,
        challenge,
        submitted_flag,
        verifier=verify_flag,
    )
    return _record_submission_locked(
        participant,
        challenge,
        submitted_flag,
        decision=decision,
        ip_address=ip_address,
    )


def get_participant_submissions(
    participant_id: UUID,
    challenge_id: UUID | None = None,
) -> QuerySet[CTFSubmission]:
    """Get submissions for a participant.

    Args:
        participant_id: UUID of the participant.
        challenge_id: Optional challenge UUID to filter by.

    Returns:
        QuerySet of CTFSubmission instances.
    """
    qs = CTFSubmission.objects.filter(participant_id=participant_id)

    if challenge_id:
        qs = qs.filter(challenge_id=challenge_id)

    return qs.select_related("challenge").order_by("-submitted_at")


@dataclass(frozen=True)
class SubmissionFilters:
    """Typed organizer filters for one event's submission log (CTF-1305).

    ``search`` is literal text matched case-insensitively against the participant
    display name, the challenge name, and the stored submitted value.
    """

    is_correct: bool | None = None
    participant_id: UUID | None = None
    challenge_id: UUID | None = None
    submitted_after: datetime | None = None
    submitted_before: datetime | None = None
    search: str = ""


def filter_event_submissions(event_id: UUID, filters: SubmissionFilters) -> QuerySet[CTFSubmission]:
    """Return one event's submissions that match ``filters``, newest first.

    Both the participant and the challenge of each row are constrained to the
    event before any filter applies, so an ID from another event matches nothing.
    The caller MUST have authorized submission review for ``event_id``.
    """
    qs = CTFSubmission.objects.filter(participant__event_id=event_id, challenge__event_id=event_id)
    if filters.is_correct is not None:
        qs = qs.filter(is_correct=filters.is_correct)
    if filters.participant_id is not None:
        qs = qs.filter(participant_id=filters.participant_id)
    if filters.challenge_id is not None:
        qs = qs.filter(challenge_id=filters.challenge_id)
    if filters.submitted_after is not None:
        qs = qs.filter(submitted_at__gte=filters.submitted_after)
    if filters.submitted_before is not None:
        qs = qs.filter(submitted_at__lte=filters.submitted_before)
    if filters.search:
        qs = qs.filter(
            Q(participant__name__icontains=filters.search)
            | Q(challenge__name__icontains=filters.search)
            | Q(submitted_flag__icontains=filters.search)
        )
    return qs.select_related("participant", "challenge").order_by("-submitted_at", "-id")


def get_challenge_submissions(challenge_id: UUID) -> QuerySet[CTFSubmission]:
    """Get all submissions for a challenge (admin view).

    Args:
        challenge_id: UUID of the challenge.

    Returns:
        QuerySet of CTFSubmission instances.
    """
    return (
        CTFSubmission.objects.filter(challenge_id=challenge_id).select_related("participant").order_by("-submitted_at")
    )


def get_correct_submissions(challenge_id: UUID) -> QuerySet[CTFSubmission]:
    """Get correct submissions for a challenge.

    Args:
        challenge_id: UUID of the challenge.

    Returns:
        QuerySet of correct CTFSubmission instances, ordered by time.
    """
    return (
        CTFSubmission.objects.filter(
            challenge_id=challenge_id,
            is_correct=True,
        )
        .select_related("participant")
        .order_by("submitted_at")
    )


def rate_challenge(
    participant_id: UUID,
    challenge_id: UUID,
    value: int,
) -> CTFChallengeRating:
    """Rate a challenge (1-5). Participant must have solved the challenge.

    Creates a new rating or updates existing one (upsert).

    Args:
        participant_id: UUID of the participant.
        challenge_id: UUID of the challenge.
        value: Rating value (1-5).

    Returns:
        The CTFChallengeRating instance.

    Raises:
        CTFNotFoundError: If participant or challenge doesn't exist.
        CTFValidationError: If participant hasn't solved the challenge or value is invalid.
    """
    if not (1 <= value <= 5):
        raise CTFValidationError(
            "Rating must be between 1 and 5",
            details={"value": value},
        )

    try:
        participant = CTFParticipant.objects.get(pk=participant_id)
    except CTFParticipant.DoesNotExist:
        raise CTFNotFoundError(
            f"Participant {participant_id} not found",
            details={"participant_id": str(participant_id)},
        ) from None

    # Codex review (#765 cycle 6): an internal caller passing a raw
    # participant_id for an INVITED or DISQUALIFIED row would otherwise
    # bypass the access predicate the views apply via
    # `is_active_participant`. The shared compete assert also enforces the
    # CTF-604 observer rule at this choke point.
    assert_participant_can_compete(participant)

    try:
        challenge = CTFChallenge.objects.get(pk=challenge_id)
    except CTFChallenge.DoesNotExist:
        raise CTFNotFoundError(
            f"Challenge {challenge_id} not found",
            details={"challenge_id": str(challenge_id)},
        ) from None

    # Validate participant and challenge belong to the same event
    if challenge.event_id != participant.event_id:
        raise CTFValidationError(
            "Challenge does not belong to participant's event",
            details={
                "participant_event": str(participant.event_id),
                "challenge_event": str(challenge.event_id),
            },
        )

    # Check event has ratings enabled
    if challenge.event.rating_visibility == "disabled":
        raise CTFValidationError(
            "Ratings are disabled for this event",
            details={"challenge_id": str(challenge_id)},
        )

    # Check participant solved the challenge
    solved = CTFSubmission.objects.filter(
        participant=participant,
        challenge=challenge,
        is_correct=True,
    ).exists()

    if not solved:
        raise CTFValidationError(
            "You must solve a challenge before rating it",
            details={"challenge_id": str(challenge_id)},
        )

    # Upsert rating
    rating, _ = CTFChallengeRating.objects.update_or_create(
        participant=participant,
        challenge=challenge,
        defaults={"value": value},
    )

    logger.info(
        "Challenge rated: participant=%s, challenge=%s, value=%d",
        participant_id,
        safe_log_value(challenge_id),
        value,
    )

    return rating


def get_challenge_rating(challenge_id: UUID) -> dict[str, float | int | None]:
    """Get average rating and count for a challenge.

    Args:
        challenge_id: UUID of the challenge.

    Returns:
        Dict with 'average' (float or None) and 'count' (int).
    """
    result = CTFChallengeRating.objects.filter(challenge_id=challenge_id).aggregate(
        average=Avg("value"),
        count=Count("id"),
    )
    return {
        "average": round(result["average"], 1) if result["average"] is not None else None,
        "count": result["count"],
    }
