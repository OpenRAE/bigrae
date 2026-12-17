"""Tests for CTF scoring service.

Unit tests covering all public functions in ctf/services/scoring.py
and scoring-related model edge cases.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone

from ctf.enums import ChallengeCategory, ChallengeDifficulty, EventStatus, ParticipantStatus
from ctf.models import CTFAward, CTFChallenge, CTFEvent, CTFParticipant, CTFSubmission, CTFTeam
from ctf.services.scoring._maintenance import recompute_event_leaderboard
from ctf.services.scoring._read import get_scoreboard, get_team_scoreboard
from ctf.services.scoring._stats import get_score_timeline
from tests.ctf.conftest import individual_event_scope

# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------

_NOW = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)


_EVENT_START = timezone.now().replace(microsecond=0) - timedelta(hours=8)


@pytest.fixture
def scoring_event(organizer_user) -> CTFEvent:
    """An active event that started eight hours ago."""
    return CTFEvent.objects.create(
        name="Scoring Event",
        created_by=organizer_user,
        **individual_event_scope(organizer_user),
        status=EventStatus.ACTIVE.value,
        event_start=_EVENT_START,
        event_end=_EVENT_START + timedelta(hours=12),
        scenario_id="basic",
    )


def _participant(event: CTFEvent, name: str, team: CTFTeam | None = None) -> CTFParticipant:
    return CTFParticipant.objects.create(
        event=event,
        email=f"{name.lower()}@example.com",
        name=name,
        team=team,
        status=ParticipantStatus.ACTIVE.value,
        registered_at=timezone.now(),
    )


def _solve(participant: CTFParticipant, name: str, points: int, at, *, correct: bool = True) -> None:
    challenge = CTFChallenge.objects.create(
        event=participant.event,
        name=name,
        description=name,
        category=ChallengeCategory.WEB.value,
        points=points,
        difficulty=ChallengeDifficulty.EASY.value,
    )
    submission = CTFSubmission.objects.create(
        participant=participant,
        challenge=challenge,
        submitted_flag="FLAG{x}",
        is_correct=correct,
        points_awarded=points if correct else 0,
        attempt_number=1,
    )
    CTFSubmission.objects.filter(pk=submission.pk).update(submitted_at=at)


def _award(participant: CTFParticipant, points: int, reason: str, at) -> None:
    award = CTFAward.objects.create(
        event=participant.event,
        participant=participant,
        points=points,
        reason=reason,
        granted_by=participant.event.created_by,
    )
    CTFAward.objects.filter(pk=award.pk).update(created_at=at)


@pytest.mark.django_db
class TestGetScoreTimeline:
    """get_score_timeline() returns the chronological, cumulative score of one participant."""

    def test_solves_are_ordered_and_cumulative(self, scoring_event):
        alice = _participant(scoring_event, "Alice")
        _solve(alice, "Crypto 201", 200, _EVENT_START + timedelta(hours=4))
        _solve(alice, "Web 101", 100, _EVENT_START + timedelta(hours=2))

        timeline = get_score_timeline(alice.pk)

        assert [(e["type"], e["cumulative"]) for e in timeline] == [("start", 0), ("solve", 100), ("solve", 300)]

    def test_awards_and_penalties_merge_by_time(self, scoring_event):
        alice = _participant(scoring_event, "Alice")
        _solve(alice, "Pwn 301", 200, _EVENT_START + timedelta(hours=2))
        _award(alice, 25, "Bonus", _EVENT_START + timedelta(hours=3))
        _award(alice, -50, "Penalty", _EVENT_START + timedelta(hours=4))

        timeline = get_score_timeline(alice.pk)

        assert [e["type"] for e in timeline] == ["start", "solve", "award", "award"]
        assert [e["cumulative"] for e in timeline] == [0, 200, 225, 175]
        assert timeline[3]["points"] == -50

    def test_empty_activity_returns_the_origin_at_event_start(self, scoring_event):
        alice = _participant(scoring_event, "Alice")

        timeline = get_score_timeline(alice.pk)

        assert timeline == [
            {
                "timestamp": _EVENT_START.isoformat(),
                "points": 0,
                "cumulative": 0,
                "label": timeline[0]["label"],
                "type": "start",
            }
        ]

    def test_incorrect_submissions_are_excluded(self, scoring_event):
        alice = _participant(scoring_event, "Alice")
        _solve(alice, "Web 101", 100, _EVENT_START + timedelta(hours=1), correct=False)

        assert len(get_score_timeline(alice.pk)) == 1

    def test_labels_are_truncated_to_fifty_characters(self, scoring_event):
        alice = _participant(scoring_event, "Alice")
        _solve(alice, "A" * 60, 100, _EVENT_START + timedelta(hours=1))

        assert len(get_score_timeline(alice.pk)[1]["label"]) == 50

    def test_pre_start_awards_fold_into_the_origin(self, scoring_event):
        alice = _participant(scoring_event, "Alice")
        _award(alice, 50, "Early bonus", _EVENT_START - timedelta(hours=2))
        _solve(alice, "Web 101", 100, _EVENT_START + timedelta(hours=2))

        timeline = get_score_timeline(alice.pk)

        assert [(e["type"], e["points"], e["cumulative"]) for e in timeline] == [
            ("start", 50, 50),
            ("solve", 100, 150),
        ]


@pytest.mark.django_db
class TestScoreboardFreeze:
    """freeze_at limits a board to submissions and awards made before the cutoff."""

    def test_individual_board_counts_only_rows_before_the_freeze(self, scoring_event):
        freeze = _EVENT_START + timedelta(hours=4)
        alice = _participant(scoring_event, "Alice")
        _solve(alice, "Early", 100, freeze - timedelta(hours=1))
        _solve(alice, "Late", 50, freeze + timedelta(hours=1))
        _award(alice, 10, "Late bonus", freeze + timedelta(hours=1))
        recompute_event_leaderboard(scoring_event.pk)

        assert [row["score"] for row in get_scoreboard(scoring_event.pk, freeze_at=freeze)] == [100]
        assert [row["score"] for row in get_scoreboard(scoring_event.pk, freeze_at=None)] == [160]

    def test_team_board_counts_only_rows_before_the_freeze(self, scoring_event):
        freeze = _EVENT_START + timedelta(hours=4)
        scoring_event.team_mode = True
        scoring_event.save(update_fields=["team_mode", "updated_at"])
        team = CTFTeam.objects.create(event=scoring_event, name="Alpha")
        alice = _participant(scoring_event, "Alice", team=team)
        _solve(alice, "Early", 100, freeze - timedelta(hours=1))
        _solve(alice, "Late", 50, freeze + timedelta(hours=1))
        recompute_event_leaderboard(scoring_event.pk)

        assert [row["score"] for row in get_team_scoreboard(scoring_event.pk, freeze_at=freeze)] == [100]
        assert [row["score"] for row in get_team_scoreboard(scoring_event.pk, freeze_at=None)] == [150]


class TestIsScoreboardFrozen:
    """Tests for CTFEvent.is_scoreboard_frozen property."""

    def _make_event(self, freeze_at=None, status="active"):
        """Create a mock event with freeze configuration."""
        from ctf.models import CTFEvent

        event = MagicMock(spec=CTFEvent)
        event.scoreboard_freeze_at = freeze_at
        event.status = status
        event.is_scoreboard_frozen = CTFEvent.is_scoreboard_frozen.fget(event)
        return event

    def test_frozen_when_past_freeze_time_and_active(self):
        """Event is frozen when now >= freeze_at and status is active."""
        event = self._make_event(
            freeze_at=_NOW - timedelta(hours=1),
            status="active",
        )
        assert event.is_scoreboard_frozen is True

    def test_not_frozen_when_no_freeze_time(self):
        """Event is not frozen when scoreboard_freeze_at is None."""
        event = self._make_event(freeze_at=None, status="active")
        assert event.is_scoreboard_frozen is False

    def test_not_frozen_when_event_ended(self):
        """Event is not frozen when status is ended (freeze lifts on end)."""
        event = self._make_event(
            freeze_at=_NOW - timedelta(hours=1),
            status="ended",
        )
        assert event.is_scoreboard_frozen is False

    @patch("ctf.models.event.timezone")
    def test_not_frozen_before_freeze_time(self, mock_tz):
        """Event is not frozen when freeze_at is in the future."""
        mock_tz.now.return_value = _NOW
        event = self._make_event(
            freeze_at=_NOW + timedelta(hours=24),
            status="active",
        )
        assert event.is_scoreboard_frozen is False


class TestScoreboardVisibility:
    """Tests for the CTF-404 three-mode scoreboard visibility field."""

    def test_scoreboard_public_by_default(self):
        """scoreboard_visibility defaults to public (pre-CTF-404 behavior)."""
        from ctf.models import CTFEvent

        field = CTFEvent._meta.get_field("scoreboard_visibility")
        assert field.default == "public"

    @pytest.mark.django_db
    def test_compat_property_tracks_mode(self, organizer_user):
        """The scoreboard_visible compatibility bit is False only when hidden."""
        from django.utils import timezone as dj_timezone

        from ctf.models import CTFEvent

        event = CTFEvent.objects.create(
            name="Visibility Event",
            created_by=organizer_user,
            event_start=dj_timezone.now() + timedelta(days=1),
            event_end=dj_timezone.now() + timedelta(days=1, hours=8),
            scenario_id="basic",
        )
        assert event.scoreboard_visible is True
        event.scoreboard_visibility = "participants"
        assert event.scoreboard_visible is True
        event.scoreboard_visibility = "hidden"
        assert event.scoreboard_visible is False

    def test_scoreboard_visibility_in_mutable_fields(self):
        """scoreboard_visibility is in the event mutable fields whitelist."""
        from ctf.services.event._crud import _EVENT_MUTABLE_FIELDS

        assert "scoreboard_visibility" in _EVENT_MUTABLE_FIELDS
