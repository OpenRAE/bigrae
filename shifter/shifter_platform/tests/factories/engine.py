"""Engine model factories for the platform tests."""

from __future__ import annotations

import factory

from engine.models import Range
from tests.factories.users import UserFactory


class EngineRangeFactory(factory.django.DjangoModelFactory):
    """A pending range in the legacy workspace scope, owned by a user.

    A caller that gives another scope shape also gives the matching
    ``workspace_id``, ``account_id``, and ``organization_id`` values.
    """

    class Meta:
        model = Range

    user = factory.SubFactory(UserFactory)
    workspace_id = 1
