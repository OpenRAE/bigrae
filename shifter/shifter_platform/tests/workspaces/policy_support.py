"""Shared workspace policy test doubles and invitation factories."""

from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.utils import timezone

from management import services as identities
from management.models import Principal
from shared.authorization import AuthorizationDecision, CredentialCeiling, DecisionKind, RelationshipState
from shared.credentials import CredentialContext
from shared.identity_scope import PrincipalRef
from shared.verified_identity import VerifiedIdentity
from tests._credential_helpers import persisted_credential
from workspaces import services
from workspaces.models import Workspace, WorkspaceInvitation
from workspaces.roles import WorkspaceRole


class Provider:
    model_id = "01J00000000000000000000000"
    store_id = "01J00000000000000000000001"

    def __init__(self, *, allowed: bool = True, allowed_targets: frozenset | None = None):
        self.allowed = allowed
        self.allowed_targets = allowed_targets
        self.requests = []
        self.changes = []
        self.relationships = set()

    def check(self, request):
        self.requests.append(request)
        permitted = self.allowed and (self.allowed_targets is None or request.target.uuid in self.allowed_targets)
        return AuthorizationDecision(
            DecisionKind.ALLOWED if permitted else DecisionKind.DENIED,
            "policy_allowed" if permitted else "policy_denied",
        )

    def batch_check(self, requests):
        return tuple(self.check(request) for request in requests)

    def write_relationships(self, change):
        self.changes.append(change)
        self.relationships.add(change.grant_tuple)

    def read_relationships(self, change):
        return RelationshipState(change.grant_tuple in self.relationships, False)


def policy_actor(kind="human", actions=frozenset({"installation.manage_accounts", "account.manage_organizations"})):
    if kind == "human":
        user = get_user_model().objects.create_user(username=f"user-{uuid4()}")
        principal = Principal.objects.get(user=user)
    else:
        principal = Principal.objects.create(uuid=uuid4(), kind="service", name="Administrator")
    ref = PrincipalRef(principal.uuid, kind)
    return persisted_credential(
        CredentialContext(
            ref, "session" if kind == "human" else "service", uuid4(), CredentialCeiling(actions), frozenset()
        )
    )


def create_account_workspace():
    account = services.create_account(kind="team", name="Team")
    return Workspace.objects.get(organization__account_id=account.id)


def create_policy_invitation(monkeypatch, workspace, email):
    actor = policy_actor("service", actions=frozenset({"workspace.manage_invitations"}))
    monkeypatch.setattr("workspaces.services._policy_invitations._schedule_delivery", lambda _: None)
    invitation = services.admin_issue_workspace_invitation(actor, Provider(), workspace.uuid, email)
    return WorkspaceInvitation.objects.get(public_id=invitation.invitation_uuid)


def create_invitation_recipient(email):
    user = get_user_model().objects.create_user(username=f"recipient-{uuid4()}", email=email)
    principal = identities.principal_for_user(user)
    identity = VerifiedIdentity("https://identity.example.test", f"subject-{user.pk}", email, True)
    identities.bind_principal_provider_identity(principal, identity.issuer, identity.subject)
    return user, principal, identity


def create_legacy_invitation(workspace, *, expired=False):
    creator = get_user_model().objects.create_user(username=f"legacy-creator-{uuid4()}")
    return WorkspaceInvitation.objects.create(
        workspace=workspace,
        email="legacy@example.test",
        role=WorkspaceRole.MEMBER,
        created_by=creator,
        expires_at=timezone.now() + timedelta(days=-1 if expired else 1),
    )
