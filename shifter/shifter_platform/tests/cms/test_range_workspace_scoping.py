"""Cross-workspace denial across every interactive range lifecycle surface (#1327).

Acceptance criterion: "Authorization tests cover cross-workspace denial for each
lifecycle surface." Each test drives a real ``RangeInstance`` (with its Engine
Range/Request rows) created by the ``provision_range`` fixture, then strands the
range in a workspace the owner is not a member of -- exactly what a membership
removal leaves behind -- and proves the surface denies before any status write,
Engine dispatch, or secret retrieval. Authorization is conjunctive (ADR-046-R8):
owning the range is necessary but not sufficient; a permitting workspace role is
also required, and a workspace role never shares another member's range.
"""

from __future__ import annotations

import pytest

from cms import services
from cms.exceptions import CMSError
from engine.models import Range as EngineRange
from workspaces.models import Organization, Workspace

pytestmark = pytest.mark.django_db


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="ws-scope@e.com", email="ws-scope@e.com")


def _set_scope(range_instance, workspace_id: int) -> None:
    """Move all three ownership projections onto ``workspace_id`` for test setup."""
    range_instance.workspace_id = workspace_id
    range_instance.save(update_fields=["workspace_id"])
    request = range_instance.request
    request.workspace_id = workspace_id
    request.save(update_fields=["workspace_id"])
    EngineRange.objects.filter(request__request_id=request.request_id).update(workspace_id=workspace_id)


def _strand_outside_membership(range_instance) -> Workspace:
    """Bind the range to a workspace the owner has no membership in (a revoked scope)."""
    organization = Organization.objects.create(name="Stranded Org")
    workspace = Workspace.objects.create(organization=organization, name="Stranded")
    _set_scope(range_instance, workspace.id)
    return workspace


def test_query_surfaces_omit_or_deny_a_stranded_range(provision_range, user):
    range_instance = provision_range(user)
    request_id = str(range_instance.request.request_id)
    _strand_outside_membership(range_instance)

    assert services.get_active_range(user) is None
    with pytest.raises(CMSError):
        services.get_range_by_request_id(user, request_id)
