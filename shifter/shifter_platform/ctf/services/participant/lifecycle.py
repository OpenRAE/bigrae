"""Organizer operations that add or remove a participant."""

from __future__ import annotations

import logging
from contextlib import suppress
from uuid import UUID

from django.db import transaction

from ctf.exceptions import CTFNotFoundError, CTFPermissionError, CTFValidationError
from ctf.models import CTFParticipant, CTFTeam
from ctf.services.communication.lifecycle import on_participant_removed
from ctf.services.participant.accounts import (
    anonymize_participant_account,
    lock_event_for_participant_management,
    provision_participant_seat,
)
from ctf.services.participant.moderation import refresh_participant_standing
from ctf.services.range.tasks import request_event_provisioning
from ctf.services.webhook import emit_webhook
from shared.log_sanitize import safe_log_value

logger = logging.getLogger(__name__)


def add_participant(
    event_id: UUID,
    email: str,
    name: str,
    team_id: UUID | None = None,
    username: str | None = None,
    *,
    actor: object,
) -> CTFParticipant:
    """Add a participant to a CTF event by provisioning a fresh isolated account.

    Immediate seat provisioning: the returned participation is ``registered``
    with a linked isolated account -- there is no invitation awaiting acceptance.

    Args:
        event_id: UUID of the event.
        email: Optional delivery email for non-secret login information.
        name: Participant's display name.
        team_id: Optional team UUID to assign.
        actor: Current actor for the participant management action.

    Returns:
        The created CTFParticipant instance.

    Raises:
        CTFNotFoundError: If event or team doesn't exist.
        CTFPermissionError: If the actor lacks participant management authority.
        CTFValidationError: If participant already exists or data is invalid.
    """
    logger.info("Creating participant account for event %s", safe_log_value(event_id))

    # CTF-705: the registration deadline closes SELF-registration; organizer
    # manual additions (this path and bulk import) intentionally bypass it so
    # stragglers can be added to a live event. Capacity still applies below.

    with transaction.atomic():
        event = lock_event_for_participant_management(event_id, actor)
        team = None
        if team_id is not None:
            try:
                team = CTFTeam.objects.select_for_update().get(pk=team_id, event=event)
            except CTFTeam.DoesNotExist:
                raise CTFNotFoundError(
                    f"Team {team_id} not found in event {event_id}",
                    details={"team_id": str(team_id), "event_id": str(event_id)},
                ) from None

        if event.max_participants and event.participants.count() >= event.max_participants:
            raise CTFValidationError(
                f"Event has reached maximum participants ({event.max_participants})",
                code="CTF_MAX_PARTICIPANTS_REACHED",
                details={"event_id": str(event_id), "max": event.max_participants},
            )

        # CTF-601: a delivery email may appear at most once per event; check
        # under the event lock so concurrent invites cannot double-insert
        # (the partial unique constraint backstops any other write path).
        normalized_email = email.lower().strip()
        if normalized_email and event.participants.filter(email=normalized_email).exists():
            raise CTFValidationError(
                "A participant with this email already exists for this event",
                code="CTF_DUPLICATE_EMAIL",
                details={"event_id": str(event_id), "email": normalized_email},
            )

        if team is not None and team.is_full:
            raise CTFValidationError(
                "Team is at its size limit",
                code="CTF_TEAM_FULL",
                details={"team_id": str(team.pk)},
            )

        # A participant manager may create a seat without managing ranges.
        with suppress(CTFPermissionError):
            request_event_provisioning(event.pk, source="participant_accounts", actor_id=actor, defer_if_busy=True)

        # Organizer add is immediate seat provisioning: the participation is
        # registered with a fresh isolated account in one step (no transient
        # INVITED hop, no invitation awaiting acceptance).
        participant = provision_participant_seat(
            event, email=normalized_email, name=name.strip(), team=team, username=username
        )
        logger.info(
            "Provisioned participant account for event %s (id: %s)",
            safe_log_value(event_id),
            participant.id,
        )

    # CTF-1203: wait for the caller's outer transaction, when there is one.
    transaction.on_commit(
        lambda: emit_webhook(
            event,
            "participant_registered",
            {"participant_id": str(participant.pk), "name": participant.name},
        )
    )

    return participant


def delete_participant(participant_id: UUID, *, actor: object) -> bool:
    """Soft delete a participant.

    Args:
        participant_id: UUID of the participant.
        actor: Current actor for the participant management action.

    Returns:
        True if deleted successfully.

    Raises:
        CTFNotFoundError: If participant doesn't exist.
        CTFPermissionError: If the actor lacks participant management authority.
    """
    logger.info("Deleting participant %s", safe_log_value(participant_id))

    with transaction.atomic():
        # Release and removal both lock the event before changing participant data.
        try:
            candidate = CTFParticipant.objects.only("event_id").get(pk=participant_id)
            event = lock_event_for_participant_management(candidate.event_id, actor)
            participant = CTFParticipant.objects.select_for_update().get(pk=participant_id, event=event)
        except CTFParticipant.DoesNotExist:
            raise CTFNotFoundError(
                f"Participant {participant_id} not found",
                details={"participant_id": str(participant_id)},
            ) from None

        # Clear CTF participant profile if user was linked
        if participant.user_id is not None:
            anonymize_participant_account(participant.pk)

        participant.delete(soft=True)

        # A removed member no longer counts toward the team score.
        refresh_participant_standing(participant)

        # Stop this participation's unclaimed communications and erase its delivery
        # coordinate in the same transaction as the removal; the immutable snapshot
        # identity survives as bounded evidence (#2099, AC3).
        on_participant_removed(participant)

    logger.info("Deleted participant %s", safe_log_value(participant_id))

    return True
