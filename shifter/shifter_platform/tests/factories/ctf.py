"""CTF model factories for the platform tests.

``build()`` makes an unsaved graph without database access. ``create()`` saves
through the model ``save()`` and its validation. The event factory sets no
tenancy scope: a caller supplies it, for example with ``individual_event_scope``.
"""

from __future__ import annotations

from datetime import timedelta

import factory
from django.utils import timezone

from ctf.enums import (
    ChallengeCategory,
    ChallengeDifficulty,
    EventStatus,
    ParticipantStatus,
    ScheduledTaskStatus,
)
from ctf.models import CTFBracket, CTFChallenge, CTFEvent, CTFParticipant, CTFScheduledTask, CTFTeam
from shared.principal_port import principal_for_user
from tests.factories.users import UserFactory
from workspaces import services as workspace_services
from workspaces.models import Account


def individual_event_scope(user) -> dict[str, object]:
    """Return the real direct-account event scope for a synthetic individual."""
    principal = principal_for_user(user)
    Account.objects.get_or_create(
        individual_principal_uuid=principal.uuid,
        defaults={"kind": Account.Kind.INDIVIDUAL, "name": f"Test account {user.pk}"},
    )
    scope = workspace_services.individual_account_scope(principal)
    binding = workspace_services.resolve_resource_scope(scope)
    return {
        "scope_kind": "account",
        "account_id": binding.account_id,
        "organization_id": None,
        "workspace_id": None,
    }


class CTFEventFactory(factory.django.DjangoModelFactory):
    """A registration-phase event that starts one day ahead and lasts eight hours."""

    class Meta:
        model = CTFEvent

    name = factory.Sequence(lambda n: f"Test CTF Event {n}")
    created_by = factory.SubFactory(UserFactory)
    status = EventStatus.REGISTRATION.value
    event_start = factory.LazyFunction(lambda: timezone.now() + timedelta(days=1))
    event_end = factory.LazyAttribute(lambda event: event.event_start + timedelta(hours=8))
    scenario_id = "basic"


class CTFChallengeFactory(factory.django.DjangoModelFactory):
    """An easy 100-point web challenge."""

    class Meta:
        model = CTFChallenge

    event = factory.SubFactory(CTFEventFactory)
    name = factory.Sequence(lambda n: f"Test Challenge {n}")
    description = "Find the flag in the source code"
    category = ChallengeCategory.WEB.value
    points = 100
    difficulty = ChallengeDifficulty.EASY.value


class CTFParticipantFactory(factory.django.DjangoModelFactory):
    """An active participant whose email is the user's email."""

    class Meta:
        model = CTFParticipant

    event = factory.SubFactory(CTFEventFactory)
    user = factory.SubFactory(UserFactory)
    email = factory.SelfAttribute("user.email")
    name = factory.Sequence(lambda n: f"Test Participant {n}")
    status = ParticipantStatus.ACTIVE.value
    registered_at = factory.LazyFunction(timezone.now)


class CTFTeamFactory(factory.django.DjangoModelFactory):
    """A team in a team-mode event with a four-member limit."""

    class Meta:
        model = CTFTeam

    event = factory.SubFactory(CTFEventFactory, team_mode=True, team_size_limit=4)
    name = factory.Sequence(lambda n: f"Test Team {n}")


class CTFBracketFactory(factory.django.DjangoModelFactory):
    """A bracket in an event."""

    class Meta:
        model = CTFBracket

    event = factory.SubFactory(CTFEventFactory)
    name = factory.Sequence(lambda n: f"Test Bracket {n}")


class CTFScheduledTaskFactory(factory.django.DjangoModelFactory):
    """A pending range spin-up task one hour ahead."""

    class Meta:
        model = CTFScheduledTask

    event = factory.SubFactory(CTFEventFactory)
    task_type = "spin_up_ranges"
    scheduled_for = factory.LazyFunction(lambda: timezone.now() + timedelta(hours=1))
    status = ScheduledTaskStatus.PENDING.value
