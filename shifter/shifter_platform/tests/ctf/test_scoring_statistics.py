"""Tests for CTF scoring service.

Unit tests covering all public functions in ctf/services/scoring.py
and scoring-related model edge cases.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from django.utils import timezone

from ctf.enums import ChallengeCategory, ChallengeDifficulty, EventStatus, ParticipantStatus
from ctf.models import CTFChallenge, CTFEvent, CTFParticipant, CTFSubmission
from ctf.services.scoring._maintenance import recompute_event_leaderboard
from ctf.services.scoring._stats import get_challenge_statistics, get_event_statistics

# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------

_NOW = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)


def _make_participant(
    name: str,
    computed_score: int = 0,
    solve_count: int = 0,
    last_solve_time: datetime | None = None,
    team: MagicMock | None = None,
    pid: str | None = None,
) -> MagicMock:
    """Build a mock participant with annotated attributes."""
    p = MagicMock()
    p.id = pid or str(uuid4())
    p.name = name
    p.computed_score = computed_score
    p.solve_count = solve_count
    p.last_solve_time = last_solve_time
    p.team = team
    return p


def _make_team(
    name: str,
    computed_score: int = 0,
    solve_count: int = 0,
    computed_member_count: int = 0,
    last_solve_time: datetime | None = None,
    tid: str | None = None,
) -> MagicMock:
    """Build a mock team with annotated attributes."""
    t = MagicMock()
    t.id = tid or str(uuid4())
    t.name = name
    t.computed_score = computed_score
    t.solve_count = solve_count
    t.computed_member_count = computed_member_count
    t.last_solve_time = last_solve_time
    return t


# -----------------------------------------------------------------------------
# calculate_score tests
# -----------------------------------------------------------------------------


@pytest.mark.django_db
class TestGetChallengeStatistics:
    """DB-backed tests for challenge statistics."""

    def test_solve_rate_uses_event_roster_denominator(
        self,
        ctf_event,
        ctf_challenge,
        ctf_participant,
        second_participant_user,
        organizer_user,
    ):
        """Solve rate is correct solves divided by the challenge event roster."""
        second_solver = CTFParticipant.objects.create(
            event=ctf_event,
            user=second_participant_user,
            email=second_participant_user.email,
            name="Second Solver",
            status=ParticipantStatus.ACTIVE.value,
            registered_at=timezone.now(),
        )
        invited_idle = CTFParticipant.objects.create(
            event=ctf_event,
            email="idle@example.com",
            name="Idle Invitee",
            status=ParticipantStatus.REGISTERED.value,
            login_info_sent_at=timezone.now(),
        )
        other_event = CTFEvent.objects.create(
            name="Other Event",
            created_by=organizer_user,
            status=EventStatus.ACTIVE.value,
            event_start=timezone.now() - timedelta(hours=1),
            event_end=timezone.now() + timedelta(hours=7),
            scenario_id=ctf_event.scenario_id,
        )
        CTFParticipant.objects.create(
            event=other_event,
            email="other@example.com",
            name="Other Event Participant",
            status=ParticipantStatus.REGISTERED.value,
            login_info_sent_at=timezone.now(),
        )

        first_submission = CTFSubmission.objects.create(
            participant=second_solver,
            challenge=ctf_challenge,
            submitted_flag="FLAG{correct-two}",
            is_correct=True,
            points_awarded=ctf_challenge.points,
            attempt_number=1,
        )
        later_submission = CTFSubmission.objects.create(
            participant=ctf_participant,
            challenge=ctf_challenge,
            submitted_flag="FLAG{correct-one}",
            is_correct=True,
            points_awarded=ctf_challenge.points,
            attempt_number=1,
        )
        CTFSubmission.objects.filter(pk=first_submission.pk).update(
            submitted_at=timezone.now() - timedelta(minutes=5),
        )
        CTFSubmission.objects.filter(pk=later_submission.pk).update(
            submitted_at=timezone.now() - timedelta(minutes=1),
        )

        stats = get_challenge_statistics(ctf_challenge.id)

        assert invited_idle.event_id == ctf_event.id
        assert stats["total_attempts"] == 2
        assert stats["solve_count"] == 2
        assert stats["solve_rate"] == pytest.approx(2 / 3)
        assert stats["first_blood"]["participant_name"] == "Second Solver"

    def test_disqualified_solver_excluded_from_count_and_first_blood(
        self,
        ctf_event,
        ctf_challenge,
        ctf_participant,
        second_participant_user,
    ):
        """A disqualified solver leaves the count and first blood (CTF-609)."""
        disqualified = CTFParticipant.objects.create(
            event=ctf_event,
            user=second_participant_user,
            email=second_participant_user.email,
            name="Disqualified Solver",
            status=ParticipantStatus.DISQUALIFIED.value,
            registered_at=timezone.now(),
        )
        early = CTFSubmission.objects.create(
            participant=disqualified,
            challenge=ctf_challenge,
            submitted_flag="FLAG{dq}",
            is_correct=True,
            points_awarded=ctf_challenge.points,
            attempt_number=1,
        )
        late = CTFSubmission.objects.create(
            participant=ctf_participant,
            challenge=ctf_challenge,
            submitted_flag="FLAG{ok}",
            is_correct=True,
            points_awarded=ctf_challenge.points,
            attempt_number=1,
        )
        CTFSubmission.objects.filter(pk=early.pk).update(submitted_at=timezone.now() - timedelta(minutes=5))
        CTFSubmission.objects.filter(pk=late.pk).update(submitted_at=timezone.now() - timedelta(minutes=1))

        stats = get_challenge_statistics(ctf_challenge.id)

        # Attempt history is retained for every submission.
        assert stats["total_attempts"] == 2
        # The disqualified solve leaves the count and the first-blood holder.
        assert stats["solve_count"] == 1
        assert stats["first_blood"]["participant_name"] == "Test Participant"
        # The disqualified participant stays in the full-roster denominator.
        assert stats["solve_rate"] == pytest.approx(1 / 2)

    def test_first_blood_breaks_timestamp_ties_by_submission_id(
        self,
        ctf_event,
        ctf_challenge,
        ctf_participant,
        second_participant_user,
    ):
        """Equal first-solve timestamps break by submission id, not insertion luck."""
        second_solver = CTFParticipant.objects.create(
            event=ctf_event,
            user=second_participant_user,
            email=second_participant_user.email,
            name="Second Solver",
            status=ParticipantStatus.ACTIVE.value,
            registered_at=timezone.now(),
        )
        tie_time = timezone.now() - timedelta(minutes=2)
        one = CTFSubmission.objects.create(
            participant=ctf_participant,
            challenge=ctf_challenge,
            submitted_flag="FLAG{a}",
            is_correct=True,
            points_awarded=ctf_challenge.points,
            attempt_number=1,
        )
        two = CTFSubmission.objects.create(
            participant=second_solver,
            challenge=ctf_challenge,
            submitted_flag="FLAG{b}",
            is_correct=True,
            points_awarded=ctf_challenge.points,
            attempt_number=1,
        )
        CTFSubmission.objects.filter(pk__in=[one.pk, two.pk]).update(submitted_at=tie_time)

        expected = (
            CTFSubmission.objects.filter(challenge=ctf_challenge, is_correct=True)
            .order_by("submitted_at", "id")
            .first()
        )

        stats = get_challenge_statistics(ctf_challenge.id)

        assert stats["first_blood"]["participant_name"] == expected.participant.name

    def test_solve_rate_is_zero_without_event_participants(self, ctf_event):
        """A challenge with no event roster has a zero solve rate."""
        challenge = CTFChallenge.objects.create(
            event=ctf_event,
            name="Unplayed Challenge",
            description="No participants",
            category=ChallengeCategory.WEB.value,
            points=100,
            difficulty=ChallengeDifficulty.EASY.value,
            flag_format="FLAG{...}",
        )
        CTFParticipant.objects.filter(event=ctf_event).delete()

        stats = get_challenge_statistics(challenge.id)

        assert stats["total_attempts"] == 0
        assert stats["solve_count"] == 0
        assert stats["solve_rate"] == 0


def _participant(event, name: str) -> CTFParticipant:
    return CTFParticipant.objects.create(
        event=event,
        email=f"{name.lower()}@example.com",
        name=name,
        status=ParticipantStatus.ACTIVE.value,
        registered_at=timezone.now(),
    )


def _challenge(event, name: str, points: int) -> CTFChallenge:
    return CTFChallenge.objects.create(
        event=event,
        name=name,
        description=name,
        category=ChallengeCategory.WEB.value,
        points=points,
        difficulty=ChallengeDifficulty.EASY.value,
    )


def _submit(participant, challenge, *, correct: bool, attempt: int = 1) -> None:
    CTFSubmission.objects.create(
        participant=participant,
        challenge=challenge,
        submitted_flag="FLAG{x}",
        is_correct=correct,
        points_awarded=challenge.points if correct else 0,
        attempt_number=attempt,
    )


@pytest.mark.django_db
class TestGetEventStatistics:
    """DB-backed tests for get_event_statistics()."""

    def test_counts_and_score_summary(self, ctf_event):
        """Counts participants, challenges and submissions, and summarizes scores."""
        alpha, beta, gamma = (_participant(ctf_event, name) for name in ("Alpha", "Beta", "Gamma"))
        web, crypto = _challenge(ctf_event, "Web", 100), _challenge(ctf_event, "Crypto", 50)
        _challenge(ctf_event, "Unsolved", 30)
        _submit(alpha, web, correct=True)
        _submit(beta, web, correct=False)
        _submit(beta, crypto, correct=True, attempt=2)
        recompute_event_leaderboard(ctf_event.pk)

        stats = get_event_statistics(ctf_event.pk)

        assert gamma.event_id == ctf_event.pk
        assert stats["event_id"] == str(ctf_event.pk)
        assert stats["participant_count"] == 3
        assert stats["active_participants"] == 2
        assert stats["challenge_count"] == 3
        assert stats["challenges_with_zero_solves"] == 1
        assert stats["total_submissions"] == 3
        assert stats["correct_submissions"] == 2
        assert stats["incorrect_submissions"] == 1
        assert stats["total_points_awarded"] == 150
        assert stats["average_score"] == 50.0
        assert stats["median_score"] == 50
        assert stats["event_duration_hours"] == ctf_event.duration_hours
        assert stats["total_awards"] == 0

    def test_nonexistent_event(self):
        """Non-existent event returns empty dict."""
        assert get_event_statistics(uuid4()) == {}

    def test_event_with_no_activity(self, ctf_event):
        """Event with no participants or submissions returns zero counts."""
        stats = get_event_statistics(ctf_event.pk)

        assert stats["participant_count"] == 0
        assert stats["active_participants"] == 0
        assert stats["challenge_count"] == 0
        assert stats["challenges_with_zero_solves"] == 0
        assert stats["total_submissions"] == 0
        assert stats["incorrect_submissions"] == 0
        assert stats["average_score"] == 0
        assert stats["median_score"] == 0
        assert stats["total_points_awarded"] == 0

    def test_even_number_of_scores_uses_the_midpoint_median(self, ctf_event):
        """Median with an even number of ranked participants uses the midpoint."""
        challenges = [_challenge(ctf_event, f"C{points}", points) for points in (100, 80, 60, 40)]
        for index, challenge in enumerate(challenges):
            _submit(_participant(ctf_event, f"P{index}"), challenge, correct=True)
        recompute_event_leaderboard(ctf_event.pk)

        stats = get_event_statistics(ctf_event.pk)

        assert stats["challenges_with_zero_solves"] == 0
        assert stats["average_score"] == 70.0
        assert stats["median_score"] == 70.0


class TestCalculatePointsWithPenalty:
    """Tests for CTFChallenge.calculate_points_with_penalty().

    This is a pure model method that only reads self.points —
    no DB calls needed, just mock instances.
    """

    def _make_challenge(self, points):
        """Create a mock challenge with the fields needed by calculate_points_with_penalty."""
        from ctf.models import CTFChallenge

        challenge = MagicMock(spec=CTFChallenge)
        challenge.points = points
        challenge.calculate_points_with_penalty = CTFChallenge.calculate_points_with_penalty.__get__(challenge)
        return challenge

    def test_zero_penalty_returns_full_points(self):
        """0% cumulative penalty gives full points."""
        challenge = self._make_challenge(points=100)
        assert challenge.calculate_points_with_penalty(0) == 100

    def test_100_percent_penalty_floors_at_zero(self):
        """100% cumulative penalty awards 0 points (CTF-203 floor)."""
        challenge = self._make_challenge(points=100)
        assert challenge.calculate_points_with_penalty(100) == 0

    def test_partial_penalty_reduces_correctly(self):
        """25% penalty on 200 points = 150 points."""
        challenge = self._make_challenge(points=200)
        assert challenge.calculate_points_with_penalty(25) == 150

    def test_over_100_capped_floors_at_zero(self):
        """Penalties over 100% are capped at the floor (0), not historical 1."""
        challenge = self._make_challenge(points=100)
        assert challenge.calculate_points_with_penalty(150) == 0
