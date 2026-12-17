"""Contract tests for the shared model factories and the shared user fixtures."""

from __future__ import annotations

import pytest

from ctf.enums import EventStatus, ParticipantStatus
from engine.models import Range as EngineRange
from shared.principal_port import principal_for_user
from tests.factories import (
    CTFBracketFactory,
    CTFChallengeFactory,
    CTFEventFactory,
    CTFParticipantFactory,
    CTFScheduledTaskFactory,
    CTFTeamFactory,
    EngineRangeFactory,
    UserFactory,
    individual_event_scope,
)


@pytest.mark.django_db
class TestUserFactory:
    def test_default_user_is_unprivileged(self):
        user = UserFactory()

        assert user.is_active
        assert not user.is_staff
        assert not user.is_superuser
        assert not user.groups.exists()
        assert not user.has_usable_password()

    def test_each_user_is_unique_and_email_matches_username(self):
        first, second = UserFactory(), UserFactory()

        assert first.username != second.username
        assert first.email == first.username

    def test_password_is_stored_as_a_hash(self):
        user = UserFactory(password="synthetic-pass-123")  # nosec B106

        assert user.password != "synthetic-pass-123"  # nosec B105
        assert user.check_password("synthetic-pass-123")

    def test_create_runs_the_identity_signals(self):
        user = UserFactory()

        assert principal_for_user(user).uuid is not None


@pytest.mark.django_db
def test_shared_user_fixtures_are_distinct_unprivileged_users(user, other_user):
    assert user.pk != other_user.pk
    assert not user.is_staff
    assert not other_user.is_staff


class TestCTFFactoryBuild:
    def test_build_makes_a_valid_graph_without_database_access(self):
        # No django_db mark: any database access raises.
        event = CTFEventFactory.build()
        challenge = CTFChallengeFactory.build(event=event)
        participant = CTFParticipantFactory.build(event=event)
        team = CTFTeamFactory.build()
        bracket = CTFBracketFactory.build(event=event)
        task = CTFScheduledTaskFactory.build(event=event)

        assert event.pk is not None
        assert event.status == EventStatus.REGISTRATION.value
        assert event.event_end > event.event_start
        assert challenge.event is event
        assert participant.event is event
        assert participant.status == ParticipantStatus.ACTIVE.value
        assert participant.email == participant.user.email
        assert team.event.team_mode
        assert bracket.event is event
        assert task.event is event

    def test_end_time_follows_a_supplied_start_time(self):
        start = CTFEventFactory.build().event_start.replace(year=2030)

        event = CTFEventFactory.build(event_start=start)

        assert event.event_end > event.event_start == start


@pytest.mark.django_db
class TestCTFFactoryCreate:
    def test_children_share_the_supplied_event(self):
        owner = UserFactory()
        event = CTFEventFactory(created_by=owner, **individual_event_scope(owner))

        challenge = CTFChallengeFactory(event=event)
        participant = CTFParticipantFactory(event=event)

        assert challenge.event_id == event.pk
        assert participant.event_id == event.pk
        assert participant.principal_uuid == principal_for_user(participant.user).uuid
        assert event.owner_principal_uuid == principal_for_user(owner).uuid


@pytest.mark.django_db
class TestEngineRangeFactory:
    def test_default_range_has_a_valid_scope_and_owner(self):
        engine_range = EngineRangeFactory()

        engine_range.refresh_from_db()
        assert engine_range.scope_kind == ""
        assert engine_range.workspace_id is not None
        assert engine_range.user is not None
        assert engine_range.status == EngineRange.Status.PENDING

    def test_supplied_owner_is_used_without_a_new_user(self):
        owner = UserFactory()
        user_count = type(owner).objects.count()

        engine_range = EngineRangeFactory(user=owner)

        assert engine_range.user_id == owner.pk
        assert type(owner).objects.count() == user_count
