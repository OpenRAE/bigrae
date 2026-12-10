"""PostgreSQL proof for principal invitation acceptance serialization."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection

from tests.workspaces.test_account_policy_admin import Provider
from tests.workspaces.test_policy_invitations import _bound_recipient, _policy_claim
from workspaces import services
from workspaces.models import WorkspaceMembership

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]


def test_concurrent_acceptance_creates_exactly_one_membership(monkeypatch):
    email = "race-invitee@example.test"
    workspace, invitation, _, claim = _policy_claim(monkeypatch, email)
    user, principal, identity = _bound_recipient(email, "concurrent-recipient")
    barrier = threading.Barrier(2)

    def accept():
        try:
            barrier.wait(timeout=10)
            return services.policy_accept_workspace_invitation(user, identity, claim, Provider())
        except services.WorkspaceInvitationError as exc:
            return exc.code
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(accept) for _ in range(2)]
        outcomes = [attempt.result() for attempt in attempts]

    assert outcomes.count(workspace.uuid) == 1
    assert outcomes.count("invitation_invalid") == 1
    assert WorkspaceMembership.objects.filter(workspace=workspace, principal_uuid=principal.uuid).count() == 1
    invitation.refresh_from_db()
    assert invitation.accepted_by_principal_uuid == principal.uuid
    assert invitation.accepted_at is not None
