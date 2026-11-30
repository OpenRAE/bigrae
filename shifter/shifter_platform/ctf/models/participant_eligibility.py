"""Participant eligibility predicates shared by models and services.

The compete and view predicates live side by side so they cannot drift apart.
"""

from __future__ import annotations

from django.db.models import Q

from ctf.enums import ParticipantStatus

# Participant statuses considered "playing" for access-control AND scoring.
# DISQUALIFIED is intentionally excluded — a disqualified participant must
# be invisible to scoring AND blocked from access-control surfaces. Codex
# review #765/#768/#769 caught the predicate divergence between scoring
# and access checks; `eligible_participant_q` below is now the single
# source of truth and is reused by both layers.
_PLAYING_PARTICIPANT_STATUSES: tuple[str, ...] = (
    ParticipantStatus.ACTIVE.value,
    ParticipantStatus.REGISTERED.value,
    ParticipantStatus.COMPLETED.value,
)

# Statuses allowed on read-only event surfaces. CTF-609: a disqualified
# participant keeps VIEW access (challenges, scoreboard, own profile) while
# staying out of scoring and blocked from every mutation. BANNED (CTF-605)
# appears in neither tuple — a banned participant has no event access at all.
_VIEWING_PARTICIPANT_STATUSES: tuple[str, ...] = (
    *_PLAYING_PARTICIPANT_STATUSES,
    ParticipantStatus.DISQUALIFIED.value,
)


def eligible_participant_q(field_prefix: str = "") -> Q:
    """Return a `Q` predicate matching participants eligible for scoring/access.

    A participant is eligible iff the row is not soft-deleted, they have
    completed registration (`registered_at` is set), AND their status is one
    of ACTIVE / REGISTERED / COMPLETED — i.e. NOT disqualified. The explicit
    `deleted_at` check matters for joined lookups (`participant__`,
    `members__`): the soft-delete manager does not filter a join. This is the single shared
    predicate used by `is_active_participant` (access control), by
    `get_scoreboard` (individual rankings), and by `get_team_scoreboard`
    (team aggregates) so the three layers cannot drift apart.

    Args:
        field_prefix: Django ORM lookup prefix to prepend, e.g. `""` when
            filtering on `CTFParticipant` directly, or `"members__"` when
            filtering on `CTFTeam` and reaching across the team→members
            relation. Must end in `__` when non-empty.

    Returns:
        A `Q` object combining the registration and status checks.
    """
    p = field_prefix
    return Q(
        **{
            f"{p}deleted_at__isnull": True,
            f"{p}registered_at__isnull": False,
            f"{p}status__in": _PLAYING_PARTICIPANT_STATUSES,
        }
    )


def viewing_participant_q(field_prefix: str = "") -> Q:
    """Return a `Q` predicate matching participants allowed to VIEW event content.

    Superset of :func:`eligible_participant_q`: identical registration check,
    but DISQUALIFIED rows are admitted (CTF-609 keeps their read access).
    Use this ONLY on read surfaces; every mutation and every scoring query
    must keep resolving through the compete predicate so a disqualified or
    banned row can never act or rank. The two predicates live side by side
    here so they cannot drift apart (the divergence class from reviews
    #765/#768/#769).

    Args:
        field_prefix: Same ORM prefix contract as :func:`eligible_participant_q`.

    Returns:
        A `Q` object combining the registration and view-status checks.
    """
    p = field_prefix
    return Q(
        **{
            f"{p}deleted_at__isnull": True,
            f"{p}registered_at__isnull": False,
            f"{p}status__in": _VIEWING_PARTICIPANT_STATUSES,
        }
    )
