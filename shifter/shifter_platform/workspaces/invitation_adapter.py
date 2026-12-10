"""Bind the workspace invitation domain service to the shared auth handoff port."""

import uuid

from shared.workspace_invitation_handoff import (
    WorkspaceInvitationAcceptance,
    WorkspaceInvitationAcceptanceError,
    bind_workspace_invitation_acceptor,
)
from workspaces import services


def _accept(command: WorkspaceInvitationAcceptance) -> uuid.UUID:
    """Accept a policy-issued invitation as a principal membership.

    The policy acceptor refuses a role-bearing invitation from before the identity
    cutover. Issuing a new invitation to the same address revokes the old one.
    """
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider

    try:
        return services.policy_accept_workspace_invitation(
            command.user,
            command.identity,
            services.WorkspaceInvitationClaim(command.invitation_uuid, command.generation),
            configured_authorization_provider(),
            audit=RequestAudit(
                source_ip=command.source_ip, user_agent=command.user_agent, request_id=command.request_id
            ),
        )
    except (services.WorkspaceInvitationError, services.AccountScopeError) as exc:
        raise WorkspaceInvitationAcceptanceError(getattr(exc, "code", "invitation_invalid")) from exc


def register_workspace_invitation_acceptor() -> None:
    """Bind the workspace acceptance adapter during app initialization."""
    bind_workspace_invitation_acceptor(_accept)
