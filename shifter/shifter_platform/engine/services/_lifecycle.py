"""Authorized range pause and resume."""

from uuid import UUID

from engine._range_state import is_range_terminal, is_range_usable
from shared.credentials import CredentialContext

__all__ = ["is_range_terminal", "is_range_usable", "pause_range", "resume_range"]


def pause_range(request_id: UUID, *, credential: CredentialContext) -> bool:
    """Pause an authorized range."""
    from ._principal.lifecycle import commit_prepared_range_lifecycle, prepare_range_lifecycle

    return commit_prepared_range_lifecycle(prepare_range_lifecycle(credential, request_id, "pause"))


def resume_range(request_id: UUID, *, credential: CredentialContext) -> bool:
    """Resume an authorized range."""
    from ._principal.lifecycle import commit_prepared_range_lifecycle, prepare_range_lifecycle

    return commit_prepared_range_lifecycle(prepare_range_lifecycle(credential, request_id, "resume"))
