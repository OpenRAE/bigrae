"""Provider-neutral authenticated handoff for staged workspace invitations."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.contrib.auth.signals import user_logged_in
from django.urls import reverse

from shared.audit import request_audit
from shared.verified_identity import VerifiedIdentity
from shared.workspace_invitation_handoff import (
    INVITATION_OUTCOME_SESSION_KEY,
    POST_LOGIN_CONTINUATION_SESSION_KEY,
    STAGED_INVITATION_SESSION_KEY,
    WorkspaceInvitationAcceptance,
    WorkspaceInvitationAcceptanceError,
    WorkspaceInvitationClaim,
    accept_workspace_invitation,
)

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from django.http import HttpRequest

_VERIFIED_IDENTITY_REQUEST_ATTRIBUTE = "_workspace_invitation_verified_identity"
logger = logging.getLogger(__name__)


def attach_fresh_verified_identity(request: HttpRequest | None, identity: VerifiedIdentity) -> None:
    """Attach provider-verified evidence to the in-flight auth transaction only."""
    if request is not None:
        setattr(request, _VERIFIED_IDENTITY_REQUEST_ATTRIBUTE, identity)


def preserve_staged_invitation_across_logout(request: HttpRequest) -> dict[str, str] | None:
    """Copy only the nonsecret staged claim across forced reauthentication."""
    claim = WorkspaceInvitationClaim.from_session(request.session.get(STAGED_INVITATION_SESSION_KEY))
    return claim.as_session_value() if claim is not None else None


def pop_post_login_continuation(request: HttpRequest) -> str | None:
    """Return the single allowlisted invitation continuation, if present."""
    session = getattr(request, "session", None)
    if session is None:
        return None
    if request.method == "HEAD":
        value = session.get(POST_LOGIN_CONTINUATION_SESSION_KEY)
    else:
        value = session.pop(POST_LOGIN_CONTINUATION_SESSION_KEY, None)
    expected = reverse("workspace_invitation_accept")
    return expected if value == expected else None


def consume_staged_workspace_invitation(sender: object, request: HttpRequest, user: User, **kwargs: object) -> None:
    """Consume a grant only during login carrying fresh provider evidence."""
    del sender, kwargs
    if STAGED_INVITATION_SESSION_KEY not in request.session:
        return
    staged = request.session.pop(STAGED_INVITATION_SESSION_KEY)
    outcome: dict[str, str] = {"status": "failed", "code": "invitation_invalid"}
    claim = WorkspaceInvitationClaim.from_session(staged)
    identity = getattr(request, _VERIFIED_IDENTITY_REQUEST_ATTRIBUTE, None)
    if claim is not None and isinstance(identity, VerifiedIdentity):
        audit = request_audit(request)
        try:
            workspace_uuid = accept_workspace_invitation(
                WorkspaceInvitationAcceptance(
                    user=user,
                    identity=identity,
                    claim=claim,
                    audit=audit,
                )
            )
        except WorkspaceInvitationAcceptanceError as exc:
            outcome["code"] = exc.code if exc.code == "membership_exists" else "invitation_invalid"
        except Exception:  # noqa: BLE001  # Keep the authenticated login usable if invitation processing fails.
            logger.warning("Workspace invitation acceptance failed request_id=%s", audit.request_id)
        else:
            outcome = {"status": "accepted", "workspace_uuid": str(workspace_uuid)}
    request.session[INVITATION_OUTCOME_SESSION_KEY] = outcome
    request.session[POST_LOGIN_CONTINUATION_SESSION_KEY] = reverse("workspace_invitation_accept")


def register_workspace_invitation_login_signal() -> None:
    """Register the provider-neutral post-login invitation consumer once."""
    user_logged_in.connect(
        consume_staged_workspace_invitation,
        dispatch_uid="config_workspace_invitation_login",
        weak=False,
    )
