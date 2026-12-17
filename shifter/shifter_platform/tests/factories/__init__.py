"""Model factories for the platform tests (factory_boy)."""

from tests.factories.ctf import (
    CTFBracketFactory,
    CTFChallengeFactory,
    CTFEventFactory,
    CTFParticipantFactory,
    CTFScheduledTaskFactory,
    CTFTeamFactory,
    individual_event_scope,
)
from tests.factories.engine import EngineRangeFactory
from tests.factories.users import UserFactory

__all__ = [
    "CTFBracketFactory",
    "CTFChallengeFactory",
    "CTFEventFactory",
    "CTFParticipantFactory",
    "CTFScheduledTaskFactory",
    "CTFTeamFactory",
    "EngineRangeFactory",
    "UserFactory",
    "individual_event_scope",
]
