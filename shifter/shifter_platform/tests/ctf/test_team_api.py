"""Participant team lifecycle API flows (CTF-501..506)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from ctf.models import CTFParticipant, CTFTeam
from tests.ctf._api_flow_helpers import call_json

pytestmark = pytest.mark.django_db


def _activate(user, event) -> None:
    from management.services import set_active_ctf_event

    set_active_ctf_event(user, event.pk)


def _register(event, user, name):
    """A registered, active participant bound to ``user``."""
    return CTFParticipant.objects.create(
        event=event,
        user=user,
        name=name,
        email=f"{name.lower().replace(' ', '-')}@test.com",
        status="active",
        registered_at=timezone.now(),
    )


@pytest.fixture
def team_event_participant(ctf_event_team, participant_user, authenticated_participant_client):
    _activate(participant_user, ctf_event_team)
    participant = _register(ctf_event_team, participant_user, "Team Captain")
    return ctf_event_team, participant, authenticated_participant_client


class TestTeamCreateJoinLeave:
    def test_create_makes_creator_captain(self, team_event_participant):
        _event, _participant, client = team_event_participant
        resp = call_json(client, "post", "api_team_create", body={"name": "Rocket Squad"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["name"] == "Rocket Squad"
        assert body["is_captain"] is True
        assert body["invite_code"]
        assert body["members"][0]["is_captain"] is True

    def test_create_rejects_duplicate_name(self, team_event_participant, django_user_model):
        event, _participant, client = team_event_participant
        call_json(client, "post", "api_team_create", body={"name": "Rocket Squad"})
        other_user = django_user_model.objects.create_user(username="second@test.com", email="second@test.com")
        other = _register(event, other_user, "Second Player")
        from ctf.exceptions import CTFValidationError
        from ctf.services.team import create_team

        with pytest.raises(CTFValidationError):
            create_team(other.pk, "Rocket Squad")

    def test_create_rejected_on_solo_event(self, ctf_event, participant_user, authenticated_participant_client):
        _activate(participant_user, ctf_event)
        _register(ctf_event, participant_user, "Solo Player")
        resp = call_json(authenticated_participant_client, "post", "api_team_create", body={"name": "Nope"})
        assert resp.status_code == 409

    def test_join_by_invite_code_and_capacity(self, team_event_participant, django_user_model):
        event, _captain, client = team_event_participant
        call_json(client, "post", "api_team_create", body={"name": "Joiners"})
        team = CTFTeam.objects.get(event=event, name="Joiners")
        event.team_size_limit = 2
        event.save(update_fields=["team_size_limit"])

        from ctf.exceptions import CTFStateError
        from ctf.services.team import join_team

        second_user = django_user_model.objects.create_user(username="joiner@test.com", email="joiner@test.com")
        second = _register(event, second_user, "Joiner")
        joined = join_team(second.pk, team.invite_code)
        assert joined.pk == team.pk

        third_user = django_user_model.objects.create_user(username="third@test.com", email="third@test.com")
        third = _register(event, third_user, "Third")
        with pytest.raises(CTFStateError):
            join_team(third.pk, team.invite_code)

    def test_join_api_rejects_bad_code(self, team_event_participant):
        _event, _participant, client = team_event_participant
        resp = call_json(client, "post", "api_team_join", body={"invite_code": "not-a-code"})
        assert resp.status_code == 404

    def test_leave_as_member_and_lone_captain_disbands(self, team_event_participant, django_user_model):
        event, captain, client = team_event_participant
        call_json(client, "post", "api_team_create", body={"name": "Leavers"})
        team = CTFTeam.objects.get(event=event, name="Leavers")

        from ctf.services.team import join_team, leave_team

        member_user = django_user_model.objects.create_user(username="leaver@test.com", email="leaver@test.com")
        member = _register(event, member_user, "Leaver")
        join_team(member.pk, team.invite_code)

        # Captain with teammates cannot leave.
        from ctf.exceptions import CTFStateError

        with pytest.raises(CTFStateError):
            leave_team(captain.pk)

        leave_team(member.pk)
        member.refresh_from_db()
        assert member.team_id is None

        resp = call_json(client, "post", "api_team_leave")
        assert resp.status_code == 200
        assert not CTFTeam.objects.filter(pk=team.pk).exists()


class TestCaptainActions:
    @pytest.fixture
    def team_with_member(self, team_event_participant, django_user_model):
        event, captain, client = team_event_participant
        call_json(client, "post", "api_team_create", body={"name": "Captains"})
        team = CTFTeam.objects.get(event=event, name="Captains")
        member_user = django_user_model.objects.create_user(username="mate@test.com", email="mate@test.com")
        member = _register(event, member_user, "Mate")
        from ctf.services.team import join_team

        join_team(member.pk, team.invite_code)
        return event, captain, member, team, client

    def test_rename(self, team_with_member):
        _event, _captain, _member, team, client = team_with_member
        resp = call_json(client, "post", "api_team_rename", body={"name": "Renamed Crew"})
        assert resp.status_code == 200
        team.refresh_from_db()
        assert team.name == "Renamed Crew"

    def test_regenerate_code(self, team_with_member):
        _event, _captain, _member, team, client = team_with_member
        old_code = team.invite_code
        resp = call_json(client, "post", "api_team_regenerate_code")
        assert resp.status_code == 200
        team.refresh_from_db()
        assert team.invite_code != old_code
        assert resp.json()["invite_code"] == team.invite_code

    def test_transfer_and_captain_only_guard(self, team_with_member):
        _event, _captain, member, team, client = team_with_member
        resp = call_json(client, "post", "api_team_transfer_captaincy", body={"participant_id": str(member.pk)})
        assert resp.status_code == 200
        team.refresh_from_db()
        assert team.captain_id == member.pk

        # The former captain can no longer run captain actions.
        resp = call_json(client, "post", "api_team_regenerate_code")
        assert resp.status_code == 403

    def test_remove_member(self, team_with_member):
        _event, _captain, member, _team, client = team_with_member
        resp = call_json(client, "post", "api_team_remove_member", body={"participant_id": str(member.pk)})
        assert resp.status_code == 200
        member.refresh_from_db()
        assert member.team_id is None

    def test_disband(self, team_with_member):
        _event, _captain, member, team, client = team_with_member
        resp = call_json(client, "post", "api_team_disband")
        assert resp.status_code == 200
        assert not CTFTeam.objects.filter(pk=team.pk).exists()
        member.refresh_from_db()
        assert member.team_id is None

    def test_invite_code_hidden_from_non_captain(self, team_with_member):
        _event, _captain, member, _team, _client = team_with_member
        from ctf.api import projections

        member.refresh_from_db()
        projection = projections.participant_team(member)
        assert projection["invite_code"] is None
        assert projection["is_captain"] is False


class TestTeamConfigGuards:
    def test_team_mode_frozen_after_start(self, ctf_event_active):
        """CTF-501: team settings are structural; frozen once the event starts."""
        from ctf.exceptions import CTFStateError
        from ctf.services.event._update import update_event

        with pytest.raises(CTFStateError):
            update_event(ctf_event_active.pk, {"team_mode": True})

    def test_unchanged_team_values_pass_after_start(self, ctf_event_active):
        from ctf.services.event._update import update_event

        updated = update_event(ctf_event_active.pk, {"team_mode": ctf_event_active.team_mode})
        assert updated.team_mode == ctf_event_active.team_mode

    def test_organizer_invite_assignment_honors_capacity(self, ctf_event_team, django_user_model, organizer_credential):
        """CTF-505 (#648): assigning a team at invite time cannot exceed the cap."""
        from ctf.exceptions import CTFValidationError
        from ctf.services.participant.lifecycle import add_participant
        from ctf.services.team import create_team, join_team

        ctf_event_team.team_size_limit = 2
        ctf_event_team.save(update_fields=["team_size_limit"])

        creator_user = django_user_model.objects.create_user(username="cap@test.com", email="cap@test.com")
        creator = _register(ctf_event_team, creator_user, "Cap")
        team = create_team(creator.pk, "Full House")

        mate_user = django_user_model.objects.create_user(username="mate2@test.com", email="mate2@test.com")
        mate = _register(ctf_event_team, mate_user, "Mate Two")
        join_team(mate.pk, team.invite_code)

        with pytest.raises(CTFValidationError):
            add_participant(
                event_id=ctf_event_team.pk,
                email="overflow@test.com",
                name="Overflow",
                team_id=team.pk,
                actor=organizer_credential,
            )


class TestInviteCodeSettings:
    """CTF-504: single-use mode, expiry, disclosure, and the regenerate contract."""

    def _make_team(self, event, client, name="Settings Squad"):
        call_json(client, "post", "api_team_create", body={"name": name})
        return CTFTeam.objects.get(event=event, name=name)

    def _joiner(self, event, django_user_model, label):
        user = django_user_model.objects.create_user(username=f"{label}@test.com", email=f"{label}@test.com")
        return _register(event, user, label.title())

    def test_multi_use_code_admits_multiple_joiners(self, team_event_participant, django_user_model):
        event, _captain, client = team_event_participant
        team = self._make_team(event, client)
        from ctf.services.team import join_team

        for label in ("mate-a", "mate-b"):
            joiner = self._joiner(event, django_user_model, label)
            assert join_team(joiner.pk, team.invite_code).pk == team.pk

    def test_single_use_code_is_spent_after_one_join(self, team_event_participant, django_user_model):
        event, captain, client = team_event_participant
        team = self._make_team(event, client)
        from ctf.exceptions import CTFNotFoundError
        from ctf.services.team import join_team, regenerate_invite_code

        regenerate_invite_code(captain.pk, single_use=True)
        team.refresh_from_db()
        code = team.invite_code

        first = self._joiner(event, django_user_model, "first")
        assert join_team(first.pk, code).pk == team.pk
        team.refresh_from_db()
        assert team.invite_code_spent is True

        second = self._joiner(event, django_user_model, "second")
        with pytest.raises(CTFNotFoundError):
            join_team(second.pk, code)
        second.refresh_from_db()
        assert second.team_id is None

    def test_expired_code_is_rejected(self, team_event_participant, django_user_model):
        event, captain, client = team_event_participant
        team = self._make_team(event, client)
        from ctf.exceptions import CTFNotFoundError
        from ctf.services.team import join_team, regenerate_invite_code

        regenerate_invite_code(captain.pk, expires_in_seconds=3600)
        team.refresh_from_db()
        # Drive the deadline into the past to exercise rejection deterministically.
        CTFTeam.objects.filter(pk=team.pk).update(invite_code_expires_at=timezone.now() - timedelta(seconds=1))

        joiner = self._joiner(event, django_user_model, "late")
        with pytest.raises(CTFNotFoundError):
            join_team(joiner.pk, team.invite_code)

    def test_regeneration_restarts_lifetime_and_clears_spent(self, team_event_participant, django_user_model):
        event, captain, client = team_event_participant
        team = self._make_team(event, client)
        from ctf.exceptions import CTFNotFoundError
        from ctf.services.team import join_team, regenerate_invite_code

        regenerate_invite_code(captain.pk, single_use=True, expires_in_seconds=3600)
        team.refresh_from_db()
        old_code = team.invite_code
        first = self._joiner(event, django_user_model, "first")
        join_team(first.pk, old_code)
        team.refresh_from_db()
        assert team.invite_code_spent is True

        # An omitted setting is retained; rotation restarts the lifetime and clears consumption.
        regenerate_invite_code(captain.pk)
        team.refresh_from_db()
        assert team.invite_code != old_code
        assert team.invite_code_spent is False
        assert team.invite_code_single_use is True
        assert team.invite_code_expires_at is not None

        stale = self._joiner(event, django_user_model, "stale")
        with pytest.raises(CTFNotFoundError):
            join_team(stale.pk, old_code)

        fresh = self._joiner(event, django_user_model, "fresh")
        assert join_team(fresh.pk, team.invite_code).pk == team.pk

    def test_null_lifetime_removes_expiry(self, team_event_participant):
        _event, captain, _client = team_event_participant
        from ctf.services.team import create_team, regenerate_invite_code

        team = create_team(captain.pk, "No Expiry")
        regenerate_invite_code(captain.pk, expires_in_seconds=3600)
        team.refresh_from_db()
        assert team.invite_code_expires_at is not None

        regenerate_invite_code(captain.pk, expires_in_seconds=None)
        team.refresh_from_db()
        assert team.invite_code_lifetime_seconds is None
        assert team.invite_code_expires_at is None

    def test_code_hidden_from_captain_when_spent(self, team_event_participant, django_user_model):
        event, captain, client = team_event_participant
        team = self._make_team(event, client)
        from ctf.api import projections
        from ctf.services.team import join_team, regenerate_invite_code

        regenerate_invite_code(captain.pk, single_use=True)
        team.refresh_from_db()
        joiner = self._joiner(event, django_user_model, "redeemer")
        join_team(joiner.pk, team.invite_code)

        captain.refresh_from_db()
        projection = projections.participant_team(captain)
        assert projection["invite_code"] is None
        assert projection["invite_code_single_use"] is True

    def test_regenerate_api_sets_settings_and_returns_code(self, team_event_participant):
        event, _captain, client = team_event_participant
        self._make_team(event, client)
        resp = call_json(
            client, "post", "api_team_regenerate_code", body={"single_use": True, "expires_in_seconds": 3600}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["invite_code"]
        assert body["invite_code_single_use"] is True
        assert body["invite_code_expires_at"]
        assert "no-store" in resp["Cache-Control"]

    def test_team_read_is_never_cached(self, team_event_participant):
        event, _captain, client = team_event_participant
        self._make_team(event, client)
        resp = call_json(client, "get", "api_participant_team")
        assert resp.status_code == 200
        assert "no-store" in resp["Cache-Control"]

    def test_regenerate_api_rejects_unknown_field(self, team_event_participant):
        event, _captain, client = team_event_participant
        self._make_team(event, client)
        resp = call_json(client, "post", "api_team_regenerate_code", body={"bogus": True})
        assert resp.status_code == 400

    def test_regenerate_api_accepts_empty_object_body(self, team_event_participant):
        event, _captain, client = team_event_participant
        self._make_team(event, client)
        resp = call_json(client, "post", "api_team_regenerate_code", body={})
        assert resp.status_code == 200
        assert resp.json()["invite_code"]


@pytest.mark.parametrize("action", ["disband", "leave"])
def test_recorded_zero_point_solve_prevents_dissolution(team_event_participant, action):
    from ctf.models import CTFChallenge, CTFSubmission

    event, captain, client = team_event_participant
    call_json(client, "post", "api_team_create", body={"name": "Solved team"})
    captain.refresh_from_db()
    team_id = captain.team_id
    challenge = CTFChallenge.objects.create(
        event=event, name="Example", points=100, description="Synthetic challenge", category="misc"
    )
    CTFSubmission.objects.create(
        participant=captain, challenge=challenge, is_correct=True, points_awarded=0, submitted_flag="synthetic"
    )
    response = call_json(client, "post", f"api_team_{action}", body={})
    assert response.status_code == 409
    captain.refresh_from_db()
    assert captain.team_id == team_id
    assert CTFTeam.objects.get(pk=team_id).captain_id == captain.pk


def test_organizer_can_reassign_captain(team_event_participant, organizer_user):
    from ctf.services.team import create_team, reassign_captain

    event, captain, _client = team_event_participant
    team = create_team(captain.pk, "Reassignment")
    member = CTFParticipant.objects.create(event=event, team=team, name="Member")
    updated = reassign_captain(team.pk, member.pk, actor=organizer_user)
    assert updated.captain_id == member.pk
    captain.refresh_from_db()
    assert captain.team_id == team.pk


@pytest.mark.parametrize("is_correct", [False, True])
def test_disband_checks_recorded_solves_not_cached_score(team_event_participant, is_correct):
    from ctf.exceptions import CTFStateError
    from ctf.models import CTFChallenge, CTFSubmission
    from ctf.services.team import create_team, disband_team

    event, captain, _client = team_event_participant
    team = create_team(captain.pk, "Guard cases")
    challenge = CTFChallenge.objects.create(
        event=event, name="Example", description="Synthetic", category="misc", points=100
    )
    CTFSubmission.objects.create(
        participant=captain, challenge=challenge, submitted_flag="synthetic", is_correct=is_correct, points_awarded=0
    )
    CTFTeam.objects.filter(pk=team.pk).update(cached_score=0, cached_solve_count=0)
    if is_correct:
        with pytest.raises(CTFStateError):
            disband_team(captain.pk)
        assert CTFTeam.objects.filter(pk=team.pk).exists()
    else:
        disband_team(captain.pk)
        assert not CTFTeam.objects.filter(pk=team.pk).exists()


def test_organizer_captain_endpoint(team_event_participant, authenticated_organizer_client):
    from ctf.services.team import create_team

    event, captain, _client = team_event_participant
    team = create_team(captain.pk, "API assignment")
    member = CTFParticipant.objects.create(event=event, team=team, name="New captain")
    response = call_json(
        authenticated_organizer_client,
        "post",
        "api_organizer_team_captain",
        kwargs={"team_id": team.pk},
        body={"participant_id": str(member.pk)},
    )
    assert response.status_code == 200
    assert response.json() == {"id": str(team.pk), "captain_id": str(member.pk)}
    team.refresh_from_db()
    assert team.captain_id == member.pk


def test_reassignment_refuses_unrelated_actor(team_event_participant, standard_user):
    from ctf.exceptions import CTFPermissionError
    from ctf.services.team import create_team, reassign_captain

    _event, captain, _client = team_event_participant
    team = create_team(captain.pk, "Protected")
    with pytest.raises(CTFPermissionError):
        reassign_captain(team.pk, captain.pk, actor=standard_user)
    team.refresh_from_db()
    assert team.captain_id == captain.pk


def test_reassignment_refuses_outside_member(team_event_participant, organizer_user):
    from ctf.exceptions import CTFNotFoundError
    from ctf.services.team import create_team, reassign_captain

    event, captain, _client = team_event_participant
    team = create_team(captain.pk, "Members only")
    outsider = CTFParticipant.objects.create(event=event, name="Outsider")
    with pytest.raises(CTFNotFoundError):
        reassign_captain(team.pk, outsider.pk, actor=organizer_user)
    team.refresh_from_db()
    assert team.captain_id == captain.pk


@pytest.mark.parametrize("has_team", [True, False])
def test_organizer_detail_team_identity(team_event_participant, authenticated_organizer_client, has_team):
    from ctf.services.team import create_team

    _event, captain, _client = team_event_participant
    team = create_team(captain.pk, "Detail team") if has_team else None
    response = call_json(
        authenticated_organizer_client, "get", "api_participant_detail", kwargs={"participant_id": captain.pk}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["team_id"] == (str(team.pk) if team else None)
    assert body["team_captain_id"] == (str(captain.pk) if team else None)
    assert body["team_name"] == (team.name if team else None)
    assert "invite_code" not in body
