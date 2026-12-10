"""Integration tests for CTF-1305 submission history (#537).

The organizer log (``POST /api/v1/ctf/events/<id>/submissions/search/``) shows
every submission of one event to actors with the submissions capability. The
participant attempt list (``GET /api/v1/ctf/challenges/<id>/submissions/``)
shows only the admitted participant's own attempts. The event setting
``submission_history_visible`` gates both personal history reads.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth.models import Group, User
from django.test import Client
from django.utils import timezone

from ctf.enums import ChallengeCategory, ChallengeDifficulty, ChallengeVisibility, ParticipantStatus
from ctf.models import CTFChallenge, CTFEvent, CTFParticipant, CTFSubmission
from tests.ctf.conftest import individual_event_scope

from ._api_flow_helpers import call_json

_SEARCH = "api_event_submission_search"
_ATTEMPTS = "api_challenge_submissions"


def _submit(participant, challenge, flag: str, *, correct: bool, minutes_ago: int = 0) -> CTFSubmission:
    submission = CTFSubmission.objects.create(
        participant=participant,
        challenge=challenge,
        submitted_flag=flag,
        is_correct=correct,
        points_awarded=challenge.points if correct else 0,
        attempt_number=1,
        ip_address="192.0.2.10",
    )
    if minutes_ago:
        CTFSubmission.objects.filter(pk=submission.pk).update(
            submitted_at=timezone.now() - timedelta(minutes=minutes_ago)
        )
        submission.refresh_from_db()
    return submission


def _challenge(event, name: str) -> CTFChallenge:
    return CTFChallenge.objects.create(
        event=event,
        name=name,
        description="solve it",
        category=ChallengeCategory.WEB.value,
        points=50,
        difficulty=ChallengeDifficulty.EASY.value,
    )


def _player(event, email: str, name: str, **extra) -> CTFParticipant:
    return CTFParticipant.objects.create(
        event=event, email=email, name=name, status=ParticipantStatus.ACTIVE.value, **extra
    )


def _search(client, event, body=None):
    return call_json(client, "post", _SEARCH, kwargs={"event_id": event.id}, body=body or {})


def _ids(response) -> list[str]:
    return [row["id"] for row in response.json()["submissions"]]


def _activate(user, event) -> None:
    from management.services import set_active_ctf_event

    set_active_ctf_event(user, event.pk)


def _staff_client(organizer_client, event, role: str) -> Client:
    from management.services import get_user_profile, principal_for_user
    from shared.auth import CTF_ORGANIZER_GROUP

    user = User.objects.create_user(username="staff@test.com", email="staff@test.com", password="testpass123")  # nosec B106
    user.groups.add(Group.objects.get_or_create(name=CTF_ORGANIZER_GROUP)[0])
    profile = get_user_profile(user)
    profile.user_type = "ctf_organizer"
    profile.save(update_fields=["user_type"])
    assigned = call_json(
        organizer_client,
        "post",
        "api_event_staff",
        kwargs={"event_id": event.id},
        body={"principal_uuid": str(principal_for_user(user).uuid), "role": role},
    )
    assert assigned.status_code == 201
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def ledger(ctf_event, ctf_participant, ctf_challenge):
    """Three submissions across two participants and two challenges of ``ctf_event``."""
    other_player = _player(ctf_event, "rival@test.com", "Rival Player")
    second = _challenge(ctf_event, "Second Challenge")
    return {
        "old_wrong": _submit(ctf_participant, ctf_challenge, "flag{wrong.guess}", correct=False, minutes_ago=30),
        "rival_right": _submit(other_player, second, "flag{rival}", correct=True, minutes_ago=20),
        "new_right": _submit(ctf_participant, ctf_challenge, "flag{right}", correct=True, minutes_ago=10),
        "rival": other_player,
        "second": second,
    }


class TestOrganizerSubmissionSearch:
    def test_owner_reads_every_event_submission_newest_first(
        self, authenticated_organizer_client, ctf_event, ctf_participant, ctf_challenge, ledger
    ):
        ctf_challenge.flags.create(value="authored-answer", flag_type="static")

        response = _search(authenticated_organizer_client, ctf_event)

        assert response.status_code == 200
        assert "no-store" in response["Cache-Control"]
        body = response.json()
        assert body["count"] == 3
        assert body["next_page"] is None
        assert _ids(response) == [str(ledger[k].id) for k in ("new_right", "rival_right", "old_wrong")]
        row = body["submissions"][0]
        assert row["participant_id"] == str(ctf_participant.id)
        assert row["participant_name"] == ctf_participant.name
        assert row["challenge_id"] == str(ctf_challenge.id)
        assert row["challenge_name"] == ctf_challenge.name
        assert row["is_correct"] is True
        assert row["submitted_flag"] == "flag{right}"
        assert body["submissions"][2]["submitted_flag"] == "flag{wrong.guess}"
        assert "email" not in row and "ip_address" not in row
        assert b"authored-answer" not in response.content
        assert b"192.0.2.10" not in response.content
        assert ctf_participant.email.encode() not in response.content

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ({"result": "correct"}, ["new_right", "rival_right"]),
            ({"result": "incorrect"}, ["old_wrong"]),
            ({"search": "WRONG.GUESS"}, ["old_wrong"]),
            ({"search": "second chall"}, ["rival_right"]),
            ({"search": "rival player"}, ["rival_right"]),
            ({"search": "rival@test.com"}, []),
        ],
    )
    def test_result_and_search_filters(self, authenticated_organizer_client, ctf_event, ledger, body, expected):
        response = _search(authenticated_organizer_client, ctf_event, body)

        assert response.status_code == 200
        assert _ids(response) == [str(ledger[key].id) for key in expected]
        assert response.json()["count"] == len(expected)

    def test_participant_challenge_and_time_filters_combine(
        self, authenticated_organizer_client, ctf_event, ctf_participant, ctf_challenge, ledger
    ):
        by_participant = _search(authenticated_organizer_client, ctf_event, {"participant": str(ctf_participant.id)})
        by_challenge = _search(authenticated_organizer_client, ctf_event, {"challenge": str(ledger["second"].id)})
        window = _search(
            authenticated_organizer_client,
            ctf_event,
            {
                "participant": str(ctf_participant.id),
                "submitted_after": ledger["old_wrong"].submitted_at.isoformat(),
                "submitted_before": (ledger["rival_right"].submitted_at).isoformat(),
            },
        )

        assert _ids(by_participant) == [str(ledger["new_right"].id), str(ledger["old_wrong"].id)]
        assert _ids(by_challenge) == [str(ledger["rival_right"].id)]
        assert _ids(window) == [str(ledger["old_wrong"].id)]

    def test_rows_of_another_event_never_match(self, authenticated_organizer_client, ctf_event, organizer_user, ledger):
        other_event = CTFEvent.objects.create(
            name="Other Event",
            created_by=organizer_user,
            **individual_event_scope(organizer_user),
            event_start=ctf_event.event_start,
            event_end=ctf_event.event_end,
        )
        outsider = _player(other_event, "outsider@test.com", "Outsider")
        _submit(outsider, _challenge(other_event, "Foreign Challenge"), "flag{foreign}", correct=True)

        foreign = _search(authenticated_organizer_client, ctf_event, {"participant": str(outsider.id)})
        everything = _search(authenticated_organizer_client, ctf_event)

        assert foreign.status_code == 200
        assert foreign.json()["count"] == 0
        assert b"flag{foreign}" not in everything.content

    def test_pages_are_bounded_and_stable(self, authenticated_organizer_client, ctf_event, ledger):
        first = _search(authenticated_organizer_client, ctf_event, {"page_size": 2})
        second = _search(authenticated_organizer_client, ctf_event, {"page_size": 2, "page": 2})

        assert first.json() | {"submissions": None} == {
            "submissions": None,
            "count": 3,
            "page": 1,
            "page_size": 2,
            "next_page": 2,
        }
        assert second.json()["next_page"] is None
        assert _ids(first) + _ids(second) == [str(ledger[k].id) for k in ("new_right", "rival_right", "old_wrong")]

    @pytest.mark.parametrize(
        "body",
        [
            {"page_size": 201},
            {"page": 0},
            {"result": "maybe"},
            {"participant": "not-a-uuid"},
            {"search": "x" * 101},
            {"unexpected": True},
            {"submitted_after": "2026-01-02T00:00:00Z", "submitted_before": "2026-01-01T00:00:00Z"},
        ],
    )
    def test_invalid_body_is_rejected(self, authenticated_organizer_client, ctf_event, body):
        response = _search(authenticated_organizer_client, ctf_event, body)

        assert response.status_code == 400
        assert b"x" * 101 not in response.content

    def test_judge_reads_the_log(self, authenticated_organizer_client, ctf_event, ledger):
        judge = _staff_client(authenticated_organizer_client, ctf_event, "judge")
        assert _search(judge, ctf_event).json()["count"] == 3

    def test_moderator_is_denied(self, authenticated_organizer_client, ctf_event, ledger):
        moderator = _staff_client(authenticated_organizer_client, ctf_event, "moderator")
        response = _search(moderator, ctf_event)

        assert response.status_code == 403
        assert b"flag{" not in response.content

    def test_other_organizer_and_participant_are_denied(
        self, client, second_organizer_user, participant_user, ctf_event, ledger
    ):
        client.force_login(second_organizer_user)
        assert _search(client, ctf_event).status_code == 403
        client.force_login(participant_user)
        assert _search(client, ctf_event).status_code == 403


class TestParticipantChallengeAttempts:
    def test_lists_own_attempts_with_values(
        self, authenticated_participant_client, participant_user, ctf_event, ctf_participant, ctf_challenge, ledger
    ):
        _activate(participant_user, ctf_event)

        response = call_json(
            authenticated_participant_client, "get", _ATTEMPTS, kwargs={"challenge_id": ctf_challenge.id}
        )

        assert response.status_code == 200
        assert "no-store" in response["Cache-Control"]
        body = response.json()
        assert body["total"] == 2
        assert body["history_visible"] is True
        assert body["next_page"] is None
        assert [row["submitted_flag"] for row in body["submissions"]] == ["flag{right}", "flag{wrong.guess}"]
        assert [row["is_correct"] for row in body["submissions"]] == [True, False]
        assert b"192.0.2.10" not in response.content

    def test_pages_through_more_than_one_page_of_attempts(
        self, authenticated_participant_client, participant_user, ctf_event, ctf_participant, ctf_challenge
    ):
        _activate(participant_user, ctf_event)
        oldest = _submit(ctf_participant, ctf_challenge, "flag{oldest}", correct=False, minutes_ago=500)
        CTFSubmission.objects.bulk_create(
            CTFSubmission(participant=ctf_participant, challenge=ctf_challenge, submitted_flag=f"flag{{g{n}}}")
            for n in range(100)
        )

        def read(query=""):
            return call_json(
                authenticated_participant_client,
                "get",
                _ATTEMPTS,
                kwargs={"challenge_id": ctf_challenge.id},
                query=query,
            )

        first, second = read(), read("?page=2")

        assert first.json()["total"] == 101
        assert len(first.json()["submissions"]) == 100
        assert first.json()["next_page"] == 2
        assert [row["id"] for row in second.json()["submissions"]] == [str(oldest.id)]
        assert second.json()["next_page"] is None
        assert read("?page=0").status_code == 400
        assert "no-store" in read("?page=0")["Cache-Control"]

    def test_uses_the_challenge_event_setting_not_the_active_event(
        self, authenticated_participant_client, participant_user, ctf_participant, ctf_challenge, ctf_event_team, ledger
    ):
        # The same principal also plays in a second event, which is active and turns history off.
        CTFParticipant.objects.create(
            event=ctf_event_team,
            principal_uuid=ctf_participant.principal_uuid,
            email=participant_user.email,
            name="Second Event Player",
            status=ParticipantStatus.ACTIVE.value,
            registered_at=timezone.now(),
        )
        _activate(participant_user, ctf_event_team)
        ctf_event_team.submission_history_visible = False
        ctf_event_team.save(update_fields=["submission_history_visible"])

        response = call_json(
            authenticated_participant_client, "get", _ATTEMPTS, kwargs={"challenge_id": ctf_challenge.id}
        )

        assert response.json()["history_visible"] is True
        assert response.json()["total"] == 2

    def test_excludes_a_teammate_attempt(
        self, authenticated_participant_client, participant_user, ctf_event_team, ctf_team, ctf_participant_team
    ):
        _activate(participant_user, ctf_event_team)
        challenge = _challenge(ctf_event_team, "Team Challenge")
        teammate = _player(ctf_event_team, "mate@test.com", "Teammate", team=ctf_team)
        _submit(teammate, challenge, "flag{teammate-guess}", correct=False)
        own = _submit(ctf_participant_team, challenge, "flag{own-guess}", correct=False)

        response = call_json(authenticated_participant_client, "get", _ATTEMPTS, kwargs={"challenge_id": challenge.id})

        assert [row["id"] for row in response.json()["submissions"]] == [str(own.id)]
        assert b"teammate-guess" not in response.content

    def test_challenge_outside_participation_is_not_found(
        self, authenticated_participant_client, participant_user, ctf_event, ctf_participant, organizer_user
    ):
        _activate(participant_user, ctf_event)
        other_event = CTFEvent.objects.create(
            name="Elsewhere",
            created_by=organizer_user,
            **individual_event_scope(organizer_user),
            event_start=ctf_event.event_start,
            event_end=ctf_event.event_end,
        )
        foreign = _challenge(other_event, "Foreign")

        response = call_json(authenticated_participant_client, "get", _ATTEMPTS, kwargs={"challenge_id": foreign.id})

        assert response.status_code == 404

    def test_unreadable_challenge_is_forbidden(
        self, authenticated_participant_client, participant_user, ctf_event, ctf_participant, ctf_challenge, ledger
    ):
        _activate(participant_user, ctf_event)
        ctf_challenge.visibility = ChallengeVisibility.HIDDEN.value
        ctf_challenge.save(update_fields=["visibility"])

        response = call_json(
            authenticated_participant_client, "get", _ATTEMPTS, kwargs={"challenge_id": ctf_challenge.id}
        )

        assert response.status_code == 403
        assert b"flag{" not in response.content


class TestParticipantHistorySetting:
    def test_disabled_setting_hides_both_personal_histories(
        self, authenticated_participant_client, participant_user, ctf_event, ctf_participant, ctf_challenge, ledger
    ):
        _activate(participant_user, ctf_event)
        ctf_event.submission_history_visible = False
        ctf_event.save(update_fields=["submission_history_visible"])

        attempts = call_json(
            authenticated_participant_client, "get", _ATTEMPTS, kwargs={"challenge_id": ctf_challenge.id}
        )
        account = call_json(authenticated_participant_client, "get", "api_submissions")
        current = call_json(authenticated_participant_client, "get", "api_participant_current_event")

        assert attempts.status_code == 200
        assert attempts.json() == {
            "submissions": [],
            "total": 0,
            "page": 1,
            "next_page": None,
            "history_visible": False,
        }
        assert "no-store" in attempts["Cache-Control"]
        assert account.status_code == 200
        assert account.json() == {"submissions": [], "total": 0}
        assert current.json()["event"]["submission_history_visible"] is False

    def test_disabled_setting_keeps_the_organizer_log(self, authenticated_organizer_client, ctf_event, ledger):
        ctf_event.submission_history_visible = False
        ctf_event.save(update_fields=["submission_history_visible"])

        assert _search(authenticated_organizer_client, ctf_event).json()["count"] == 3

    def test_organizer_turns_the_setting_off_and_on(self, authenticated_organizer_client, ctf_event):
        def put(body):
            return call_json(
                authenticated_organizer_client, "put", "api_event_detail", kwargs={"event_id": ctf_event.id}, body=body
            )

        def read():
            return call_json(
                authenticated_organizer_client, "get", "api_event_detail", kwargs={"event_id": ctf_event.id}
            ).json()["submission_history_visible"]

        assert read() is True
        assert put({"submission_history_visible": False}).status_code == 200
        assert read() is False
        assert put({"name": "Renamed"}).status_code == 200
        assert read() is False
        assert put({"submission_history_visible": True}).status_code == 200
        assert read() is True


class TestSubmissionHistoryContract:
    @pytest.fixture(scope="class")
    def schema(self):
        import json

        from shared.api.contract import generate_openapi_document

        return json.loads(generate_openapi_document())

    def test_new_operations_publish_scopes_and_errors(self, schema):
        search = schema["paths"]["/api/v1/ctf/events/{event_id}/submissions/search/"]["post"]
        attempts = schema["paths"]["/api/v1/ctf/challenges/{challenge_id}/submissions/"]["get"]

        assert search["x-required-scopes"] == ["ctf:event:read"]
        assert attempts["x-required-scopes"] == ["ctf:play:read"]
        assert {"400", "404", "503"} <= set(search["responses"]) & set(attempts["responses"])

    def test_the_setting_is_optional_in_existing_responses(self, schema):
        components = schema["components"]["schemas"]
        for name in ("EventDetail", "ParticipantEvent"):
            assert "submission_history_visible" in components[name]["properties"]
            assert "submission_history_visible" not in components[name].get("required", [])
