"""Tests for CTF bracket feature (CTF-405).

Tests covering:
- CTFBracket model creation and constraints
- Bracket service CRUD and assignment
- Bracket-filtered scoreboards
- Bracket views and API endpoints
"""

from __future__ import annotations

from datetime import timedelta

import django.db
import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from ctf.enums import ChallengeCategory, ChallengeDifficulty, EventStatus, ParticipantStatus
from ctf.models import CTFBracket, CTFChallenge, CTFEvent, CTFParticipant, CTFSubmission
from ctf.services.scoring._maintenance import recompute_event_leaderboard
from ctf.services.scoring._read import get_scoreboard

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def ctf_event_with_brackets(db, organizer_user):
    """Create an active event with brackets."""
    event = CTFEvent.objects.create(
        name="Bracket CTF Event",
        description="Event with brackets",
        created_by=organizer_user,
        status=EventStatus.ACTIVE.value,
        event_start=timezone.now() - timedelta(hours=1),
        event_end=timezone.now() + timedelta(hours=7),
        scenario_id="basic",
    )
    return event


@pytest.fixture
def brackets(db, ctf_event_with_brackets):
    """Create beginner, intermediate, advanced brackets."""
    event = ctf_event_with_brackets
    beginner = CTFBracket.objects.create(
        event=event,
        name="Beginner",
        description="For newcomers",
        display_order=0,
    )
    intermediate = CTFBracket.objects.create(
        event=event,
        name="Intermediate",
        description="Some experience",
        display_order=1,
    )
    advanced = CTFBracket.objects.create(
        event=event,
        name="Advanced",
        description="Experienced players",
        display_order=2,
    )
    return beginner, intermediate, advanced


# ---------------------------------------------------------------------------
# Model Tests
# ---------------------------------------------------------------------------


class TestCTFBracketModel:
    """Tests for the CTFBracket model."""

    def test_create_bracket(self, db, ctf_event_with_brackets):
        """Bracket can be created with event, name, and display_order."""
        bracket = CTFBracket.objects.create(
            event=ctf_event_with_brackets,
            name="Beginner",
            display_order=0,
        )
        assert bracket.name == "Beginner"
        assert bracket.event == ctf_event_with_brackets
        assert bracket.display_order == 0
        assert bracket.description == ""

    def test_bracket_str(self, db, ctf_event_with_brackets):
        """Bracket __str__ returns the name."""
        bracket = CTFBracket.objects.create(
            event=ctf_event_with_brackets,
            name="Advanced",
        )
        assert str(bracket) == "Advanced"

    def test_bracket_ordering(self, brackets):
        """Brackets are ordered by display_order then name."""
        beginner, intermediate, advanced = brackets
        result = list(CTFBracket.objects.filter(event=beginner.event))
        assert result == [beginner, intermediate, advanced]

    def test_unique_name_per_event(self, db, ctf_event_with_brackets):
        """Duplicate bracket names within same event are rejected."""
        CTFBracket.objects.create(
            event=ctf_event_with_brackets,
            name="Beginner",
        )
        with pytest.raises((ValidationError, django.db.IntegrityError)):
            CTFBracket.objects.create(
                event=ctf_event_with_brackets,
                name="Beginner",
            )

    def test_same_name_different_events(self, db, organizer_user):
        """Same bracket name is allowed across different events."""
        event1 = CTFEvent.objects.create(
            name="Event 1",
            created_by=organizer_user,
            status=EventStatus.DRAFT.value,
            event_start=timezone.now() + timedelta(days=1),
            event_end=timezone.now() + timedelta(days=1, hours=8),
            scenario_id="basic",
        )
        event2 = CTFEvent.objects.create(
            name="Event 2",
            created_by=organizer_user,
            status=EventStatus.DRAFT.value,
            event_start=timezone.now() + timedelta(days=2),
            event_end=timezone.now() + timedelta(days=2, hours=8),
            scenario_id="basic",
        )
        b1 = CTFBracket.objects.create(event=event1, name="Beginner")
        b2 = CTFBracket.objects.create(event=event2, name="Beginner")
        assert b1.name == b2.name
        assert b1.event != b2.event

    def test_soft_delete(self, brackets):
        """Soft-deleted bracket allows re-creation of same name."""
        beginner, _, _ = brackets
        event = beginner.event
        beginner.delete()
        assert beginner.deleted_at is not None
        # Can create new bracket with same name
        new_beginner = CTFBracket.objects.create(event=event, name="Beginner")
        assert new_beginner.pk != beginner.pk

    def test_participant_count_property(self, db, ctf_event_with_brackets, participant_user):
        """participant_count returns correct count."""
        bracket = CTFBracket.objects.create(
            event=ctf_event_with_brackets,
            name="Test",
        )
        assert bracket.participant_count == 0
        CTFParticipant.objects.create(
            event=ctf_event_with_brackets,
            user=participant_user,
            email=participant_user.email,
            name="Player",
            status=ParticipantStatus.ACTIVE.value,
            registered_at=timezone.now(),
            bracket=bracket,
        )
        assert bracket.participant_count == 1


# ---------------------------------------------------------------------------
# Service Tests
# ---------------------------------------------------------------------------


class TestBracketService:
    """Tests for bracket service functions."""

    def test_create_bracket(self, db, ctf_event_with_brackets):
        """create_bracket creates and returns a bracket."""
        from ctf.services.bracket import create_bracket

        bracket = create_bracket(
            event_id=ctf_event_with_brackets.id,
            name="Beginner",
            description="New players",
            display_order=0,
        )
        assert bracket.pk is not None
        assert bracket.name == "Beginner"
        assert bracket.event_id == ctf_event_with_brackets.id

    def test_update_bracket(self, brackets):
        """update_bracket updates allowed fields."""
        from ctf.services.bracket import update_bracket

        beginner, _, _ = brackets
        updated = update_bracket(beginner.id, name="Novice", display_order=5)
        assert updated.name == "Novice"
        assert updated.display_order == 5

    def test_delete_bracket_unassigns_participants(self, db, ctf_event_with_brackets, participant_user):
        """delete_bracket soft-deletes and unassigns participants."""
        from ctf.services.bracket import create_bracket, delete_bracket

        bracket = create_bracket(ctf_event_with_brackets.id, "Beginner")
        participant = CTFParticipant.objects.create(
            event=ctf_event_with_brackets,
            user=participant_user,
            email=participant_user.email,
            name="Player",
            status=ParticipantStatus.ACTIVE.value,
            registered_at=timezone.now(),
            bracket=bracket,
        )
        delete_bracket(bracket.id)
        participant.refresh_from_db()
        assert participant.bracket is None

    def test_list_brackets(self, brackets):
        """list_brackets returns all brackets for event."""
        from ctf.services.bracket import list_brackets

        beginner, _, _ = brackets
        result = list(list_brackets(beginner.event_id))
        assert len(result) == 3

    def test_get_bracket(self, brackets):
        """get_bracket returns the bracket."""
        from ctf.services.bracket import get_bracket

        beginner, _, _ = brackets
        result = get_bracket(beginner.id)
        assert result.id == beginner.id

    def test_assign_participant_bracket(self, db, ctf_event_with_brackets, participant_user):
        """assign_participant_bracket sets bracket on participant."""
        from ctf.services.bracket import assign_participant_bracket, create_bracket

        bracket = create_bracket(ctf_event_with_brackets.id, "Beginner")
        participant = CTFParticipant.objects.create(
            event=ctf_event_with_brackets,
            user=participant_user,
            email=participant_user.email,
            name="Player",
            status=ParticipantStatus.ACTIVE.value,
            registered_at=timezone.now(),
        )
        result = assign_participant_bracket(participant.id, bracket.id)
        assert result.bracket_id == bracket.id

    def test_assign_bracket_wrong_event(self, db, organizer_user, participant_user):
        """assign_participant_bracket rejects cross-event assignment."""
        from ctf.services.bracket import assign_participant_bracket, create_bracket

        event1 = CTFEvent.objects.create(
            name="Event 1",
            created_by=organizer_user,
            status=EventStatus.ACTIVE.value,
            event_start=timezone.now() - timedelta(hours=1),
            event_end=timezone.now() + timedelta(hours=7),
            scenario_id="basic",
        )
        event2 = CTFEvent.objects.create(
            name="Event 2",
            created_by=organizer_user,
            status=EventStatus.ACTIVE.value,
            event_start=timezone.now() - timedelta(hours=1),
            event_end=timezone.now() + timedelta(hours=7),
            scenario_id="basic",
        )
        bracket = create_bracket(event1.id, "Beginner")
        participant = CTFParticipant.objects.create(
            event=event2,
            user=participant_user,
            email=participant_user.email,
            name="Player",
            status=ParticipantStatus.ACTIVE.value,
            registered_at=timezone.now(),
        )
        with pytest.raises(ValidationError, match="same event"):
            assign_participant_bracket(participant.id, bracket.id)

    def test_remove_participant_bracket(self, db, ctf_event_with_brackets, participant_user):
        """remove_participant_bracket clears bracket assignment."""
        from ctf.services.bracket import (
            assign_participant_bracket,
            create_bracket,
            remove_participant_bracket,
        )

        bracket = create_bracket(ctf_event_with_brackets.id, "Beginner")
        participant = CTFParticipant.objects.create(
            event=ctf_event_with_brackets,
            user=participant_user,
            email=participant_user.email,
            name="Player",
            status=ParticipantStatus.ACTIVE.value,
            registered_at=timezone.now(),
        )
        assign_participant_bracket(participant.id, bracket.id)
        result = remove_participant_bracket(participant.id)
        assert result.bracket is None


# ---------------------------------------------------------------------------
# Scoring Tests
# ---------------------------------------------------------------------------


def _ranked(event: CTFEvent, name: str, points: int, bracket: CTFBracket | None = None) -> CTFParticipant:
    """Create an active participant with one correct solve worth ``points``."""
    participant = CTFParticipant.objects.create(
        event=event,
        email=f"{name.lower()}@example.com",
        name=name,
        bracket=bracket,
        status=ParticipantStatus.ACTIVE.value,
        registered_at=timezone.now(),
    )
    challenge = CTFChallenge.objects.create(
        event=event,
        name=f"{name} challenge",
        description="Bracket scoring",
        category=ChallengeCategory.WEB.value,
        points=points,
        difficulty=ChallengeDifficulty.EASY.value,
    )
    CTFSubmission.objects.create(
        participant=participant,
        challenge=challenge,
        submitted_flag="FLAG{x}",
        is_correct=True,
        points_awarded=points,
        attempt_number=1,
    )
    return participant


@pytest.mark.django_db
class TestBracketScoring:
    """Tests for bracket-filtered scoreboards."""

    def test_get_scoreboard_with_bracket_filter(self, ctf_event_with_brackets, brackets):
        """get_scoreboard returns only the selected bracket, ranked by score."""
        beginner, _intermediate, advanced = brackets
        _ranked(ctf_event_with_brackets, "Alice", 200, beginner)
        _ranked(ctf_event_with_brackets, "Bob", 100, beginner)
        _ranked(ctf_event_with_brackets, "Carol", 500, advanced)
        recompute_event_leaderboard(ctf_event_with_brackets.pk)

        result = get_scoreboard(ctf_event_with_brackets.pk, bracket_id=beginner.pk)

        assert [(row["name"], row["rank"]) for row in result] == [("Alice", 1), ("Bob", 2)]

    def test_get_scoreboard_without_bracket_no_filter(self, ctf_event_with_brackets, brackets):
        """get_scoreboard without bracket_id ranks every bracket together."""
        beginner, _intermediate, advanced = brackets
        _ranked(ctf_event_with_brackets, "Alice", 200, beginner)
        _ranked(ctf_event_with_brackets, "Carol", 500, advanced)
        recompute_event_leaderboard(ctf_event_with_brackets.pk)

        result = get_scoreboard(ctf_event_with_brackets.pk)

        assert [row["name"] for row in result] == ["Carol", "Alice"]

    def test_scoreboard_includes_bracket_name(self, ctf_event_with_brackets, brackets):
        """Scoreboard entries include bracket_name field."""
        _beginner, _intermediate, advanced = brackets
        _ranked(ctf_event_with_brackets, "Alice", 500, advanced)
        recompute_event_leaderboard(ctf_event_with_brackets.pk)

        assert get_scoreboard(ctf_event_with_brackets.pk)[0]["bracket_name"] == "Advanced"

    def test_scoreboard_bracket_name_none_when_no_bracket(self, ctf_event_with_brackets):
        """bracket_name is None when participant has no bracket."""
        _ranked(ctf_event_with_brackets, "Alice", 500)
        recompute_event_leaderboard(ctf_event_with_brackets.pk)

        assert get_scoreboard(ctf_event_with_brackets.pk)[0]["bracket_name"] is None


# ---------------------------------------------------------------------------
# View Tests
# ---------------------------------------------------------------------------


class TestBracketViews:
    """Tests for canonical bracket APIs used by the SPA."""

    def test_api_assign_bracket(
        self, authenticated_organizer_client, ctf_event_with_brackets, brackets, participant_user
    ):
        """API can assign a bracket to a participant."""
        import json

        beginner, _, _ = brackets
        participant = CTFParticipant.objects.create(
            event=ctf_event_with_brackets,
            user=participant_user,
            email=participant_user.email,
            name="Player",
            status=ParticipantStatus.ACTIVE.value,
            registered_at=timezone.now(),
        )
        response = authenticated_organizer_client.post(
            f"/api/v1/ctf/participants/{participant.pk}/bracket/",
            json.dumps({"bracket_id": str(beginner.id)}),
            content_type="application/json",
        )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        assert data["bracket"]["name"] == "Beginner"

    def test_api_remove_bracket(
        self, authenticated_organizer_client, ctf_event_with_brackets, brackets, participant_user
    ):
        """API can remove a bracket assignment."""
        import json

        beginner, _, _ = brackets
        participant = CTFParticipant.objects.create(
            event=ctf_event_with_brackets,
            user=participant_user,
            email=participant_user.email,
            name="Player",
            status=ParticipantStatus.ACTIVE.value,
            registered_at=timezone.now(),
            bracket=beginner,
        )
        response = authenticated_organizer_client.post(
            f"/api/v1/ctf/participants/{participant.pk}/bracket/",
            json.dumps({"bracket_id": None}),
            content_type="application/json",
        )
        assert response.status_code == 200
        data = response.json()
        assert data["bracket"] is None

    def test_api_scoreboard_includes_brackets(self, authenticated_organizer_client, ctf_event_with_brackets, brackets):
        """API scoreboard includes brackets list."""
        response = authenticated_organizer_client.get(f"/api/v1/ctf/events/{ctf_event_with_brackets.pk}/scoreboard/")
        assert response.status_code == 200
        data = response.json()
        assert "brackets" in data
        assert len(data["brackets"]) == 3
        bracket_names = {b["name"] for b in data["brackets"]}
        assert bracket_names == {"Beginner", "Intermediate", "Advanced"}

    def test_api_scoreboard_with_bracket_filter(
        self, authenticated_organizer_client, ctf_event_with_brackets, brackets
    ):
        """API scoreboard returns bracket_rankings when bracket param set."""
        beginner, _, _ = brackets
        response = authenticated_organizer_client.get(
            f"/api/v1/ctf/events/{ctf_event_with_brackets.pk}/scoreboard/?bracket={beginner.id}"
        )
        assert response.status_code == 200
        data = response.json()
        assert "bracket_rankings" in data
        assert data["bracket_rankings"] is not None
