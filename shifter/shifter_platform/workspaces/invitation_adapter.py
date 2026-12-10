"""Bind the workspace invitation domain service to the shared auth handoff port."""

import uuid

from shared.audit import RequestAudit
from shared.authorization import configured_authorization_provider
from shared.workspace_invitation_handoff import (
    WorkspaceInvitationAcceptance,
    WorkspaceInvitationAcceptanceError,
    bind_workspace_invitation_acceptor,
)
from workspaces import services


def policy_accept_workspace_invitation_command(command: WorkspaceInvitationAcceptance) -> uuid.UUID:
    """Accept the staged invitation through the principal-policy service."""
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
    except (services.WorkspaceInvitationError, services.WorkspaceMembershipError) as exc:
        raise WorkspaceInvitationAcceptanceError(exc.code) from exc


def register_workspace_invitation_acceptor() -> None:
    """Bind the workspace acceptance adapter during app initialization."""
    bind_workspace_invitation_acceptor(policy_accept_workspace_invitation_command)
