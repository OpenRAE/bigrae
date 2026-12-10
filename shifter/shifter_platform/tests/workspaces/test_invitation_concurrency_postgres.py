"""PostgreSQL proofs for policy invitation acceptance and replacement serialization."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.contrib.auth import get_user_model
from django.db import connection

from tests.workspaces.test_account_policy_admin import Provider, _actor
from tests.workspaces.test_policy_invitations import _legacy_invitation, _workspace
from tests.workspaces.test_policy_invitations import staged_invitation as staged_invitation
from workspaces import services
from workspaces.models import WorkspaceInvitation, WorkspaceMembership
from workspaces.services._invitations import _token

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]
User = get_user_model()


class ConcurrentProvider(Provider):
    def __init__(self, barrier):
        super().__init__()
        self.barrier = barrier

    def check(self, request):
        self.barrier.wait(timeout=10)
        return super().check(request)


def _accept(user_id, identity, claim, provider):
    try:
        user = User.objects.get(pk=user_id)
        services.policy_accept_workspace_invitation(user, identity, claim, provider)
    except services.WorkspaceInvitationError as exc:
        return exc.code
    finally:
        connection.close()
    return "accepted"


def test_concurrent_policy_acceptance_creates_exactly_one_membership(staged_invitation):
    invitation, user, principal, identity, claim = staged_invitation
    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: _accept(user.pk, identity, claim, ConcurrentProvider(barrier)), range(2)))

    assert sorted(outcomes) == ["accepted", "invitation_invalid"]
    assert _accept(user.pk, identity, claim, Provider()) == "invitation_invalid"
    membership = WorkspaceMembership.objects.get(workspace=invitation.workspace)
    assert membership.principal_uuid == principal.uuid
    assert membership.user_id is None and membership.role == ""
    invitation.refresh_from_db()
    assert invitation.accepted_by_principal_uuid == principal.uuid
    assert invitation.accepted_at is not None


def test_resend_fences_an_already_staged_generation(staged_invitation):
    invitation, user, principal, identity, claim = staged_invitation
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
    services.admin_resend_workspace_invitation(actor, Provider(), invitation.workspace.uuid, invitation.public_id)
    invitation.refresh_from_db()

    assert _accept(user.pk, identity, claim, Provider()) == "invitation_invalid"
    assert not WorkspaceMembership.objects.filter(workspace=invitation.workspace).exists()
    current_claim = services.stage_workspace_invitation_token(_token(invitation))
    assert _accept(user.pk, identity, current_claim, Provider()) == "accepted"
    assert (
        WorkspaceMembership.objects.filter(workspace=invitation.workspace, principal_uuid=principal.uuid).count() == 1
    )


def test_concurrent_replacement_produces_one_current_policy_invitation(monkeypatch):
    legacy = _legacy_invitation(_workspace())
    workspace_uuid = legacy.workspace.uuid
    actor = _actor("service", actions=frozenset({"workspace.manage_invitations"}))
    barrier = threading.Barrier(2)
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)

    def replace_invitation(_):
        try:
            services.admin_issue_workspace_invitation(actor, ConcurrentProvider(barrier), workspace_uuid, legacy.email)
        except services.WorkspaceInvitationError as exc:
            return exc.code
        finally:
            connection.close()
        return "issued"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(replace_invitation, range(2)))

    assert sorted(outcomes) == ["invitation_exists", "issued"]
    legacy.refresh_from_db()
    assert legacy.revoked_at is not None
    current = WorkspaceInvitation.objects.get(
        workspace_id=legacy.workspace_id, accepted_at__isnull=True, revoked_at__isnull=True
    )
    assert current.role == ""
    assert current.created_by_principal_uuid == actor.principal.uuid
