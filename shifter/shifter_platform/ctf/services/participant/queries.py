"""Participant query and eligibility helpers."""

from __future__ import annotations

from contextlib import suppress
from typing import TYPE_CHECKING
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Q, QuerySet
from django.utils import timezone

from ctf.enums import ParticipantRole, ParticipantStatus
from ctf.exceptions import CTFNotFoundError, CTFPermissionError, CTFStateError
from ctf.models import CTFEvent, CTFParticipant, CTFTeam
from ctf.models.participant_eligibility import (
    _PLAYING_PARTICIPANT_STATUSES,
    eligible_participant_q,
    viewing_participant_q,
)
from shared.auth import CTF_PARTICIPANT_GROUP

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser, User
else:
    User = get_user_model()


def ranked_participant_q(field_prefix: str = "") -> Q:
    """Return a `Q` predicate matching participants who appear in rankings.

    Subset of :func:`eligible_participant_q`: hidden participants (CTF-606)
    and observers (CTF-604) play or watch without ever ranking, so every
    scoreboard read and materialized team-score rebuild must filter through
    this predicate. Individual materialized columns (``cached_score``) are
    still maintained for hidden participants — they see their own score.

    Args:
        field_prefix: Same ORM prefix contract as :func:`eligible_participant_q`.

    Returns:
        A `Q` object combining eligibility with the ranked-visibility checks.
    """
    p = field_prefix
    return eligible_participant_q(field_prefix) & Q(**{f"{p}hidden": False, f"{p}role": ParticipantRole.PLAYER.value})


def assert_participant_can_compete(participant: CTFParticipant, *, validate_team: bool = False) -> None:
    """Raise unless `participant` may take competitive actions (submit, hints).

    The imperative twin of :func:`eligible_participant_q` for callers already
    holding a row, plus the CTF-604 role rule: observers watch but never act.

    A teamless participant competes as an individual in every event mode,
    including team mode (#3000): a team is not a prerequisite for submitting a
    flag or scoring. When ``validate_team`` is set the caller additionally
    rejects a participant whose ``team_id`` points to a team that is not a live
    team of the same event. Flag submission sets it so a stale or cross-event
    membership cannot drive team-score maintenance; a ``None`` team always
    passes.

    Raises:
        CTFStateError: If the participant is unregistered, their status is
            outside the playing set (invited, disqualified, banned), or
            ``validate_team`` is set and their team reference is invalid.
        CTFPermissionError: If the participant is an observer.
    """
    if participant.registered_at is None or participant.status not in _PLAYING_PARTICIPANT_STATUSES:
        raise CTFStateError(
            "Participant is not eligible",
            details={"participant_id": str(participant.id), "status": participant.status},
        )
    if participant.role == ParticipantRole.OBSERVER.value:
        raise CTFPermissionError(
            "Observers cannot submit flags or unlock hints",
            details={"participant_id": str(participant.id)},
        )
    if (
        validate_team
        and participant.team_id is not None
        and not CTFTeam.objects.filter(pk=participant.team_id, event_id=participant.event_id).exists()
    ):
        raise CTFStateError(
            "Your team is not a valid team for this event",
            details={"participant_id": str(participant.id)},
        )


def is_active_participant(user: User, event: CTFEvent | None = None) -> bool:
    """Return True if `user` is a non-disqualified registered participant.

    Used by `@ctf_participant_required`, the scoreboard endpoint, the
    challenge-file download endpoint, and any other surface that needs the
    same predicate as the scoring service. Without this, a disqualified
    participant whose `registered_at` is still set could pass the gate even
    though scoring excludes their rows.

    Args:
        user: The Django user to check.
        event: When supplied, scope the check to a single event; otherwise
            "is participant of any event" (e.g. for the platform-wide
            participant role decorator).
    """
    qs = CTFParticipant.objects.filter(eligible_participant_q(), user=user)
    if event is not None:
        qs = qs.filter(event=event)
    return qs.exists()


def is_viewing_participant(user: User, event: CTFEvent | None = None) -> bool:
    """Return True if `user` may view event content (playing OR disqualified).

    The read-surface twin of :func:`is_active_participant` (CTF-609). Used by
    the canonical participant API's permission gate so a disqualified
    participant can still browse the event; mutations stay compete-gated in
    the service layer.
    """
    qs = CTFParticipant.objects.filter(viewing_participant_q(), user=user)
    if event is not None:
        qs = qs.filter(event=event)
    return qs.exists()


def get_viewing_participant_by_user(user: User, event_id: UUID | None = None) -> CTFParticipant | None:
    """Get a participant row for read surfaces (admits DISQUALIFIED, CTF-609).

    Same resolution contract as :func:`get_participant_by_user` (pass
    ``event_id`` on event-scoped routes) with the view predicate. Mutation
    paths MUST keep using :func:`get_participant_by_user`.
    """
    qs = CTFParticipant.objects.filter(viewing_participant_q(), user=user)
    if event_id:
        qs = qs.filter(event_id=event_id)
    return qs.select_related("event", "team").first()


def get_participant_by_user(user: User, event_id: UUID | None = None) -> CTFParticipant | None:
    """Get an eligible participant record for a user.

    Codex review (issue #765/#768/#769) cycle 4: this helper is the entry
    point for every challenge-, hint-, scoreboard-, and dashboard-scoped
    view that resolves "the participant for this request." It now filters
    by `eligible_participant_q()` so a user with mixed eligibility across
    events can never act as a disqualified row in event A just because
    they are also eligible in event B. Callers MUST pass `event_id` when
    the route names a specific event (or a challenge belonging to one),
    so a multi-event user resolves to the correct participant.

    Args:
        user: The Django user.
        event_id: Event UUID to filter by. Strongly recommended for
            challenge- or event-scoped surfaces; without it, the helper
            returns the first eligible row across any event, which is
            only the right semantic for surfaces that are platform-wide
            (the active-event dashboard pulls its event from
            `UserProfile.active_ctf_event_id` and passes it here).

    Returns:
        The CTFParticipant instance or None.
    """
    qs = CTFParticipant.objects.filter(eligible_participant_q(), user=user)
    if event_id:
        qs = qs.filter(event_id=event_id)

    return qs.select_related("event", "team").first()


def list_participants_for_event(event_id: UUID) -> QuerySet[CTFParticipant]:
    """List all participants for an event.

    Args:
        event_id: UUID of the event.

    Returns:
        QuerySet of CTFParticipant instances.
    """
    return CTFParticipant.objects.filter(event_id=event_id).select_related("team", "user", "bracket").order_by("name")


def get_participant(participant_id: UUID) -> CTFParticipant:
    """Get a participant by ID.

    Args:
        participant_id: UUID of the participant.

    Returns:
        The CTFParticipant instance.

    Raises:
        CTFNotFoundError: If participant doesn't exist.
    """
    try:
        return CTFParticipant.objects.select_related("event", "team", "user").get(pk=participant_id)
    except CTFParticipant.DoesNotExist:
        raise CTFNotFoundError(
            f"Participant {participant_id} not found",
            details={"participant_id": str(participant_id)},
        ) from None


def _eligible_ctf_user(user: User | AnonymousUser) -> User | None:
    """Return a concrete user only when its account boundary is intact."""
    eligible_user = None
    profile = None
    if isinstance(user, User) and user.is_active:
        with suppress(AttributeError, ObjectDoesNotExist):
            profile = user.profile
        if profile is not None:
            has_account_marker = profile.is_ctf_account and profile.user_type == "ctf_participant"
            has_safe_permissions = not user.is_staff and not user.is_superuser
            has_exact_group = set(user.groups.values_list("name", flat=True)) == {CTF_PARTICIPANT_GROUP}
            if all((has_account_marker, has_safe_permissions, has_exact_group)):
                eligible_user = user
    return eligible_user


def live_participant_for_user(user: User | AnonymousUser) -> CTFParticipant | None:
    """Return the sole live participation admitted for a temporary account."""
    concrete_user = _eligible_ctf_user(user)
    if concrete_user is None:
        return None

    now = timezone.now()
    matches = list(
        CTFParticipant.objects.select_related("event")
        .filter(
            user=concrete_user,
            deleted_at__isnull=True,
            event__status__in=["active", "paused"],
            event__event_start__lte=now,
            event__event_end__gt=now,
        )
        # CTF-609: disqualified participants keep login (view-only access);
        # CTF-605: banned participants lose event access entirely.
        .exclude(status=ParticipantStatus.BANNED.value)[:2]
    )
    return matches[0] if len(matches) == 1 else None
