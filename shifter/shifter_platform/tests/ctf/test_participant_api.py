"""Integration tests for the canonical participant CTF API (``/api/v1/ctf/me/*``).

These exercise the typed participant read surface end-to-end through the DRF
stack (permissions, event-scoped participant resolution, projections). They
assert both the happy-path shape and the participant-safety invariant: flag
hashes, flag formats, and solutions never appear in the participant projection.
"""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from ctf.enums import ChallengeCategory, ChallengeDifficulty, ParticipantStatus
from ctf.models import CTFChallenge, CTFHint, CTFParticipant, CTFSubmission, CTFTeam

from ._api_flow_helpers import call_json


def _activate(user, event) -> None:
    """Point the user's profile at ``event`` as their active CTF event."""
    from management.services import set_active_ctf_event

    set_active_ctf_event(user, event.pk)


class TestParticipantCurrentEvent:
    """``GET /api/v1/ctf/me/event/``."""

    def test_returns_current_event_and_self_state(
        self, authenticated_participant_client, ctf_participant, participant_user, ctf_event
    ):
        """A participant sees their event plus their own participant state."""
        _activate(participant_user, ctf_event)

        response = call_json(authenticated_participant_client, "get", "api_participant_current_event")

        assert response.status_code == 200
        body = response.json()
        assert body["event"]["id"] == str(ctf_event.id)
        assert body["event"]["name"] == ctf_event.name
        assert body["participant"]["id"] == str(ctf_participant.id)
        assert body["participant"]["cached_solve_count"] == 0

    def test_404_when_no_active_event(self, authenticated_participant_client, ctf_participant, participant_user):
        """A participant with no active event selected gets a 404 envelope."""
        response = call_json(authenticated_participant_client, "get", "api_participant_current_event")

        assert response.status_code == 404

    def test_forbidden_for_non_participant(self, authenticated_organizer_client):
        """An organizer (not a participant) is rejected."""
        response = call_json(authenticated_organizer_client, "get", "api_participant_current_event")

        assert response.status_code == 403


class TestParticipantChallengeList:
    """``GET /api/v1/ctf/me/challenges/``."""

    def test_lists_available_challenges_with_solve_state(
        self, authenticated_participant_client, ctf_participant, participant_user, ctf_event, ctf_challenge
    ):
        """The browse list carries solve state and never leaks flag/solution."""
        _activate(participant_user, ctf_event)
        CTFSubmission.objects.create(
            participant=ctf_participant,
            challenge=ctf_challenge,
            submitted_flag="FLAG{correct}",
            is_correct=True,
            points_awarded=ctf_challenge.points,
            attempt_number=1,
            ip_address="192.168.1.1",
        )

        response = call_json(authenticated_participant_client, "get", "api_participant_challenges")

        assert response.status_code == 200
        items = response.json()
        assert len(items) == 1
        item = items[0]
        assert item["id"] == str(ctf_challenge.id)
        assert item["solved"] is True
        assert "flag_hash" not in item
        assert "flags" not in item
        assert "flag_format" not in item
        assert "solution" not in item
        # CTF-113 / CTF-119: browse entries carry tag and topic labels for
        # client-side filtering.
        assert item["tags"] == []
        assert item["topics"] == []

    def test_list_includes_tag_and_topic_labels(
        self, authenticated_participant_client, ctf_participant, participant_user, ctf_event, ctf_challenge
    ):
        from ctf.services.challenge._challenge_write import update_challenge

        _activate(participant_user, ctf_event)
        update_challenge(
            ctf_challenge.pk,
            {"tags": ["XDR", "linux"], "topics": ["SQL Injection"]},
            actor_id=ctf_challenge.event.created_by_id,
        )

        response = call_json(authenticated_participant_client, "get", "api_participant_challenges")

        assert response.status_code == 200
        item = response.json()[0]
        assert sorted(item["tags"]) == ["linux", "xdr"]
        assert item["topics"] == ["sql injection"]

    def test_excludes_hidden_and_unreleased(
        self, authenticated_participant_client, ctf_participant, participant_user, ctf_event, ctf_challenge
    ):
        """Hidden and not-yet-released challenges are filtered server-side."""
        _activate(participant_user, ctf_event)
        CTFChallenge.objects.create(
            event=ctf_event,
            name="Hidden Challenge",
            description="secret",
            category=ChallengeCategory.WEB.value,
            points=100,
            difficulty=ChallengeDifficulty.EASY.value,
            visibility="hidden",
        )
        CTFChallenge.objects.create(
            event=ctf_event,
            name="Future Challenge",
            description="later",
            category=ChallengeCategory.WEB.value,
            points=100,
            difficulty=ChallengeDifficulty.EASY.value,
            release_time=timezone.now() + timedelta(days=1),
        )

        response = call_json(authenticated_participant_client, "get", "api_participant_challenges")

        assert response.status_code == 200
        names = {item["name"] for item in response.json()}
        assert names == {ctf_challenge.name}


def _team_challenge(event) -> CTFChallenge:
    return CTFChallenge.objects.create(
        event=event,
        name="Team Challenge",
        description="solve it",
        category=ChallengeCategory.WEB.value,
        points=100,
        difficulty=ChallengeDifficulty.EASY.value,
    )


def _member(event, team, name: str) -> CTFParticipant:
    return CTFParticipant.objects.create(
        event=event,
        email=f"{name.lower().replace(' ', '-')}@test.com",
        name=name,
        team=team,
        status=ParticipantStatus.ACTIVE.value,
        registered_at=timezone.now(),
    )


def _correct(participant, challenge, *, minutes_ago: int = 0) -> CTFSubmission:
    """Record a correct submission at a fixed time (``submitted_at`` is auto-set on insert)."""
    submission = CTFSubmission.objects.create(
        participant=participant,
        challenge=challenge,
        submitted_flag="FLAG{correct}",
        is_correct=True,
        points_awarded=challenge.points,
        attempt_number=1,
        ip_address="192.168.1.2",
    )
    CTFSubmission.objects.filter(pk=submission.pk).update(submitted_at=timezone.now() - timedelta(minutes=minutes_ago))
    return submission


def _team_state(client, challenge) -> tuple[dict, dict]:
    """Return the list entry and the detail body for ``challenge``."""
    listed = call_json(client, "get", "api_participant_challenges")
    detail = call_json(client, "get", "api_participant_challenge_detail", kwargs={"challenge_id": challenge.id})
    assert listed.status_code == 200
    assert detail.status_code == 200
    item = next(entry for entry in listed.json() if entry["id"] == str(challenge.id))
    return item, detail.json()


class TestParticipantTeamSolvedState:
    """A teammate's solve shows as ``team_solved``, with the solver's name, on the list and the detail page."""

    def test_teammate_solve_shows_team_solved_and_solver_name(
        self, authenticated_participant_client, ctf_participant_team, participant_user, ctf_event_team, ctf_team
    ):
        _activate(participant_user, ctf_event_team)
        challenge = _team_challenge(ctf_event_team)
        _correct(_member(ctf_event_team, ctf_team, "Teammate"), challenge)

        for body in _team_state(authenticated_participant_client, challenge):
            assert body["solved"] is False
            assert body["team_solved"] is True
            assert body["team_solved_by"] == "Teammate"

    def test_solver_is_the_earliest_correct_submission(
        self, authenticated_participant_client, ctf_participant_team, participant_user, ctf_event_team, ctf_team
    ):
        _activate(participant_user, ctf_event_team)
        challenge = _team_challenge(ctf_event_team)
        _correct(_member(ctf_event_team, ctf_team, "Later Solver"), challenge, minutes_ago=1)
        _correct(_member(ctf_event_team, ctf_team, "First Solver"), challenge, minutes_ago=10)
        _correct(ctf_participant_team, challenge, minutes_ago=5)

        for body in _team_state(authenticated_participant_client, challenge):
            assert body["solved"] is True
            assert body["team_solved_by"] == "First Solver"

    def test_other_team_solve_is_not_attributed(
        self, authenticated_participant_client, ctf_participant_team, participant_user, ctf_event_team, ctf_team
    ):
        _activate(participant_user, ctf_event_team)
        challenge = _team_challenge(ctf_event_team)
        other_team = CTFTeam.objects.create(event=ctf_event_team, name="Other Team")
        _correct(_member(ctf_event_team, other_team, "Rival"), challenge)

        for body in _team_state(authenticated_participant_client, challenge):
            assert body["team_solved"] is False
            assert body["team_solved_by"] is None

    def test_deleted_teammate_solve_is_not_attributed(
        self, authenticated_participant_client, ctf_participant_team, participant_user, ctf_event_team, ctf_team
    ):
        _activate(participant_user, ctf_event_team)
        challenge = _team_challenge(ctf_event_team)
        deleted = _member(ctf_event_team, ctf_team, "Deleted Member")
        _correct(deleted, challenge, minutes_ago=10)
        _correct(_member(ctf_event_team, ctf_team, "Current Member"), challenge, minutes_ago=1)
        deleted.delete()

        for body in _team_state(authenticated_participant_client, challenge):
            assert body["team_solved"] is True
            assert body["team_solved_by"] == "Current Member"

    def test_solo_event_never_reports_team_solved(
        self, authenticated_participant_client, ctf_participant, participant_user, ctf_event, ctf_challenge
    ):
        _activate(participant_user, ctf_event)
        _correct(ctf_participant, ctf_challenge)

        item, detail = _team_state(authenticated_participant_client, ctf_challenge)

        for body in (item, detail):
            assert body["solved"] is True
            assert body["team_solved"] is False
            assert body["team_solved_by"] is None


class TestParticipantTeam:
    """``GET /api/v1/ctf/me/team/``."""

    def test_returns_team_and_members(
        self, authenticated_participant_client, ctf_participant_team, participant_user, ctf_event_team, ctf_team
    ):
        """A teamed participant sees their team and teammate names."""
        _activate(participant_user, ctf_event_team)
        CTFParticipant.objects.create(
            event=ctf_event_team,
            email="teammate@test.com",
            name="Teammate",
            team=ctf_team,
            status=ParticipantStatus.ACTIVE.value,
            registered_at=timezone.now(),
        )

        response = call_json(authenticated_participant_client, "get", "api_participant_team")

        assert response.status_code == 200
        body = response.json()
        assert body["id"] == str(ctf_team.id)
        member_names = {member["name"] for member in body["members"]}
        assert {"Team Participant", "Teammate"} <= member_names

    def test_404_when_solo(self, authenticated_participant_client, ctf_participant, participant_user, ctf_event):
        """A participant not on a team gets a 404 envelope."""
        _activate(participant_user, ctf_event)

        response = call_json(authenticated_participant_client, "get", "api_participant_team")

        assert response.status_code == 404


class TestParticipantChallengeDetail:
    """``GET /api/v1/ctf/me/challenges/<id>/``."""

    def _challenge_with_solution(self, event) -> CTFChallenge:
        return CTFChallenge.objects.create(
            event=event,
            name="Solve Me",
            description="detail body",
            category=ChallengeCategory.WEB.value,
            points=100,
            difficulty=ChallengeDifficulty.EASY.value,
            flag_format="FLAG{...}",
            solution="the flag was in robots.txt",
        )

    def test_returns_detail_without_flag_or_solution_pre_end(
        self, authenticated_participant_client, ctf_participant, ctf_event
    ):
        """Detail carries hints, files, and format guidance but never the flag; solution stays hidden."""
        challenge = self._challenge_with_solution(ctf_event)
        CTFHint.objects.create(challenge=challenge, text="secret hint", penalty=10, order=0)

        response = call_json(
            authenticated_participant_client,
            "get",
            "api_participant_challenge_detail",
            kwargs={"challenge_id": challenge.id},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["id"] == str(challenge.id)
        assert "flag_hash" not in body
        assert "flags" not in body
        assert body["flag_format"] == "FLAG{...}"
        assert body["show_solution"] is False
        assert body["solution"] is None
        assert body["hints"][0]["unlocked"] is False
        assert body["hints"][0]["text"] is None

    def test_hint_costs_are_points_not_percentages(self, authenticated_participant_client, ctf_participant, ctf_event):
        """A hint penalty is a percentage; the detail reports its point cost for this challenge."""
        from ctf.models.hint import CTFHintUsage

        challenge = CTFChallenge.objects.create(
            event=ctf_event,
            name="Big Card",
            description="worth 200",
            category=ChallengeCategory.WEB.value,
            points=200,
            difficulty=ChallengeDifficulty.MEDIUM.value,
        )
        first = CTFHint.objects.create(challenge=challenge, text="h1", penalty=10, order=0)
        CTFHint.objects.create(challenge=challenge, text="h2", penalty=20, order=1)
        CTFHintUsage.objects.create(participant=ctf_participant, hint=first)

        response = call_json(
            authenticated_participant_client,
            "get",
            "api_participant_challenge_detail",
            kwargs={"challenge_id": challenge.id},
        )

        assert response.status_code == 200
        body = response.json()
        assert [hint["cost_points"] for hint in body["hints"]] == [20, 40]
        assert body["total_hint_penalty"] == 10
        assert body["total_hint_penalty_points"] == 20
        assert body["next_hint_cost"] == 40

    def test_locked_challenge_is_readable_and_flagged_locked(
        self, authenticated_participant_client, ctf_participant, ctf_event
    ):
        """CTF-110: a LOCKED challenge stays readable and carries locked=True."""
        from ctf.enums import ChallengeVisibility

        challenge = self._challenge_with_solution(ctf_event)
        challenge.visibility = ChallengeVisibility.LOCKED.value
        challenge.save(update_fields=["visibility"])

        response = call_json(
            authenticated_participant_client,
            "get",
            "api_participant_challenge_detail",
            kwargs={"challenge_id": challenge.id},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["locked"] is True

    def test_visible_challenge_is_not_locked(self, authenticated_participant_client, ctf_participant, ctf_event):
        challenge = self._challenge_with_solution(ctf_event)

        response = call_json(
            authenticated_participant_client,
            "get",
            "api_participant_challenge_detail",
            kwargs={"challenge_id": challenge.id},
        )

        assert response.status_code == 200
        assert response.json()["locked"] is False

    def test_solution_revealed_after_event_ends(self, authenticated_participant_client, ctf_participant, ctf_event):
        """Once the event has ended the solution is surfaced for review."""
        challenge = self._challenge_with_solution(ctf_event)
        ctf_event.status = "ended"
        ctf_event.save(update_fields=["status"])

        response = call_json(
            authenticated_participant_client,
            "get",
            "api_participant_challenge_detail",
            kwargs={"challenge_id": challenge.id},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["show_solution"] is True
        assert body["solution"] == "the flag was in robots.txt"

    def test_404_for_unknown_challenge(self, authenticated_participant_client, ctf_participant):
        """An unknown challenge id returns a 404 envelope."""
        response = call_json(
            authenticated_participant_client,
            "get",
            "api_participant_challenge_detail",
            kwargs={"challenge_id": "00000000-0000-0000-0000-000000000000"},
        )

        assert response.status_code == 404

    def test_forbidden_for_challenge_in_other_event(
        self, authenticated_participant_client, ctf_participant, ctf_event_active
    ):
        """A challenge in an event the participant is not in is forbidden."""
        other = CTFChallenge.objects.create(
            event=ctf_event_active,
            name="Other Event Challenge",
            description="not yours",
            category=ChallengeCategory.WEB.value,
            points=100,
            difficulty=ChallengeDifficulty.EASY.value,
        )

        response = call_json(
            authenticated_participant_client,
            "get",
            "api_participant_challenge_detail",
            kwargs={"challenge_id": other.id},
        )

        assert response.status_code == 403

    def test_statistics_hidden_by_default(self, authenticated_participant_client, ctf_participant, ctf_event):
        """With the setting off, the detail hides statistics (CTF-407)."""
        challenge = self._challenge_with_solution(ctf_event)
        _submit(ctf_participant, challenge, "FLAG{x}", correct=True)

        response = call_json(
            authenticated_participant_client,
            "get",
            "api_participant_challenge_detail",
            kwargs={"challenge_id": challenge.id},
        )

        assert response.status_code == 200
        assert response.json()["statistics"] is None

    def test_statistics_shown_when_event_enables(self, authenticated_participant_client, ctf_participant, ctf_event):
        """With the setting on, participants see the four CTF-407 metrics."""
        ctf_event.participant_challenge_stats_visible = True
        ctf_event.save(update_fields=["participant_challenge_stats_visible"])
        challenge = self._challenge_with_solution(ctf_event)
        _submit(ctf_participant, challenge, "FLAG{x}", correct=True)

        response = call_json(
            authenticated_participant_client,
            "get",
            "api_participant_challenge_detail",
            kwargs={"challenge_id": challenge.id},
        )

        assert response.status_code == 200
        stats = response.json()["statistics"]
        assert stats["challenge_id"] == str(challenge.id)
        assert stats["solve_count"] == 1
        assert stats["total_attempts"] == 1
        assert stats["solve_rate"] == 1.0
        assert stats["first_blood"]["participant_name"] == "Test Participant"

    def test_statistics_enabled_but_unsolved_has_null_holder(
        self, authenticated_participant_client, ctf_participant, ctf_event
    ):
        """An enabled, unsolved challenge returns real counts and no holder."""
        ctf_event.participant_challenge_stats_visible = True
        ctf_event.save(update_fields=["participant_challenge_stats_visible"])
        challenge = self._challenge_with_solution(ctf_event)

        response = call_json(
            authenticated_participant_client,
            "get",
            "api_participant_challenge_detail",
            kwargs={"challenge_id": challenge.id},
        )

        assert response.status_code == 200
        stats = response.json()["statistics"]
        assert stats["solve_count"] == 0
        assert stats["first_blood"] is None

    def test_statistics_never_disclose_flag_or_solution(
        self, authenticated_participant_client, ctf_participant, ctf_event
    ):
        """Enabling statistics never adds flag, solution, or target disclosure."""
        ctf_event.participant_challenge_stats_visible = True
        ctf_event.save(update_fields=["participant_challenge_stats_visible"])
        challenge = self._challenge_with_solution(ctf_event)

        response = call_json(
            authenticated_participant_client,
            "get",
            "api_participant_challenge_detail",
            kwargs={"challenge_id": challenge.id},
        )

        body = response.json()
        assert "flag_hash" not in body
        assert "flags" not in body
        assert body["solution"] is None


def _submit(
    participant, challenge, flag: str, *, correct: bool, attempt: int = 1, points: int | None = None
) -> CTFSubmission:
    return CTFSubmission.objects.create(
        participant=participant,
        challenge=challenge,
        submitted_flag=flag,
        is_correct=correct,
        points_awarded=(challenge.points if correct else 0) if points is None else points,
        attempt_number=attempt,
        ip_address="192.168.1.1",
    )


class TestParticipantSubmissionHistory:
    """``GET /api/v1/ctf/submissions/`` discloses only the viewer's own correct flag values (#3002)."""

    def test_returns_own_correct_flags_with_their_challenges(
        self, authenticated_participant_client, ctf_participant, participant_user, ctf_event, ctf_challenge
    ):
        """Each correct row carries its stored value and challenge; incorrect rows carry no value."""
        _activate(participant_user, ctf_event)
        second = CTFChallenge.objects.create(
            event=ctf_event,
            name="Second Challenge",
            description="another",
            category=ChallengeCategory.WEB.value,
            points=50,
            difficulty=ChallengeDifficulty.EASY.value,
        )
        _submit(ctf_participant, ctf_challenge, "FLAG{wrong-guess}", correct=False)
        _submit(ctf_participant, ctf_challenge, "flag{First}", correct=True, attempt=2)
        _submit(ctf_participant, second, "<b>zero-point</b>", correct=True, points=0)
        # The authored answer must not leak in place of the stored submitted value.
        ctf_challenge.flags.create(value="authored-answer", flag_type="static")

        response = call_json(authenticated_participant_client, "get", "api_submissions")

        assert response.status_code == 200
        assert "no-store" in response["Cache-Control"]
        rows = response.json()["submissions"]
        correct = {row["challenge_id"]: row for row in rows if row["is_correct"]}
        assert correct[str(ctf_challenge.id)]["submitted_flag"] == "flag{First}"
        assert correct[str(ctf_challenge.id)]["challenge_name"] == ctf_challenge.name
        assert correct[str(second.id)]["submitted_flag"] == "<b>zero-point</b>"
        assert correct[str(second.id)]["challenge_name"] == "Second Challenge"
        assert [row["submitted_flag"] for row in rows if not row["is_correct"]] == [None]
        assert b"wrong-guess" not in response.content
        assert b"authored-answer" not in response.content

    def test_excludes_teammate_and_deleted_values_and_keeps_receipt_marker(
        self, authenticated_participant_client, ctf_participant_team, participant_user, ctf_event_team, ctf_team
    ):
        """A teammate's value and a soft-deleted solve never show; a receipt marker stays redacted."""
        _activate(participant_user, ctf_event_team)
        challenges = [
            CTFChallenge.objects.create(
                event=ctf_event_team,
                name=f"Team Challenge {index}",
                description="solve it",
                category=ChallengeCategory.WEB.value,
                points=100,
                difficulty=ChallengeDifficulty.EASY.value,
            )
            for index in range(3)
        ]
        teammate = CTFParticipant.objects.create(
            event=ctf_event_team,
            email="teammate@test.com",
            name="Teammate",
            team=ctf_team,
            status=ParticipantStatus.ACTIVE.value,
            registered_at=timezone.now(),
        )
        _submit(teammate, challenges[0], "FLAG{teammate-secret}", correct=True)
        _submit(ctf_participant_team, challenges[1], "FLAG{removed}", correct=True).delete()
        _submit(ctf_participant_team, challenges[2], "[signed receipt redacted]", correct=True)

        response = call_json(authenticated_participant_client, "get", "api_submissions")

        assert response.status_code == 200
        assert response.json()["submissions"] == [
            {
                "id": response.json()["submissions"][0]["id"],
                "challenge_id": str(challenges[2].id),
                "challenge_name": "Team Challenge 2",
                "is_correct": True,
                "points_awarded": 100,
                "attempt_number": 1,
                "submitted_at": response.json()["submissions"][0]["submitted_at"],
                "submitted_flag": "[signed receipt redacted]",
            }
        ]
        assert b"teammate-secret" not in response.content
        assert b"removed" not in response.content

    def test_live_policy_denial_and_outage_return_no_values(
        self, authenticated_participant_client, ctf_participant, participant_user, ctf_event, ctf_challenge, monkeypatch
    ):
        """Credential admission rechecks live event policy and fails closed on an outage."""
        from shared.authorization import AuthorizationDecision, DecisionKind, configured_authorization_provider

        _activate(participant_user, ctf_event)
        _submit(ctf_participant, ctf_challenge, "FLAG{private}", correct=True)
        provider = configured_authorization_provider()

        monkeypatch.setattr(
            provider, "check", lambda request: AuthorizationDecision(DecisionKind.DENIED, "policy_denied")
        )
        denied = call_json(authenticated_participant_client, "get", "api_submissions")
        monkeypatch.setattr(
            provider, "check", lambda request: AuthorizationDecision(DecisionKind.EVALUATOR_ERROR, "unavailable")
        )
        outage = call_json(authenticated_participant_client, "get", "api_submissions")

        assert denied.status_code == 404
        assert outage.status_code == 503
        assert b"private" not in denied.content + outage.content
        assert "no-store" in denied["Cache-Control"]
        assert "no-store" in outage["Cache-Control"]

    def test_deleted_challenge_discloses_no_value(
        self, authenticated_participant_client, ctf_participant, participant_user, ctf_event, ctf_challenge
    ):
        """A live correct submission on a soft-deleted challenge keeps its metadata but no value."""
        _activate(participant_user, ctf_event)
        _submit(ctf_participant, ctf_challenge, "FLAG{retired}", correct=True)
        ctf_challenge.delete()

        response = call_json(authenticated_participant_client, "get", "api_submissions")

        assert response.status_code == 200
        [row] = response.json()["submissions"]
        assert row["challenge_id"] == str(ctf_challenge.id)
        assert row["is_correct"] is True
        assert row["submitted_flag"] is None
        assert b"retired" not in response.content

    def test_credential_outage_returns_503_not_404(
        self, authenticated_participant_client, ctf_participant, participant_user, ctf_event, ctf_challenge, monkeypatch
    ):
        """A credential outage is a 503 even though CredentialUnavailable subclasses ValueError."""
        from ctf.services import principal_participation
        from shared.credentials import CredentialUnavailable

        _activate(participant_user, ctf_event)
        _submit(ctf_participant, ctf_challenge, "FLAG{private}", correct=True)

        def unavailable(*_args, **_kwargs):
            raise CredentialUnavailable("authority unavailable")

        monkeypatch.setattr(principal_participation, "viewing_participant_for_credential", unavailable)
        history = call_json(authenticated_participant_client, "get", "api_submissions")
        images = call_json(authenticated_participant_client, "get", "api_me_content_images")

        assert history.status_code == 503
        assert images.status_code == 503
        assert b"private" not in history.content

    def test_disqualified_participant_can_read_own_history(
        self, authenticated_participant_client, ctf_participant, participant_user, ctf_event, ctf_challenge
    ):
        """Viewing admission admits a disqualified participant, as on the other self-reads (CTF-609)."""
        _activate(participant_user, ctf_event)
        _submit(ctf_participant, ctf_challenge, "FLAG{mine}", correct=True)
        CTFParticipant.objects.filter(pk=ctf_participant.pk).update(status=ParticipantStatus.DISQUALIFIED.value)

        response = call_json(authenticated_participant_client, "get", "api_submissions")

        assert response.status_code == 200
        assert response.json()["submissions"][0]["submitted_flag"] == "FLAG{mine}"
