"""Authorized range pause and resume."""

from uuid import UUID

from shared.credentials import CredentialContext

__all__ = ["pause_range", "resume_range"]


def pause_range(request_id: UUID, *, credential: CredentialContext) -> bool:
    """Pause an authorized range."""
    from ._principal.lifecycle import commit_prepared_range_lifecycle, prepare_range_lifecycle

    return commit_prepared_range_lifecycle(prepare_range_lifecycle(credential, request_id, "pause"))


def resume_range(request_id: UUID, *, credential: CredentialContext) -> bool:
    """Resume an authorized range."""
    from ._principal.lifecycle import commit_prepared_range_lifecycle, prepare_range_lifecycle

    return commit_prepared_range_lifecycle(prepare_range_lifecycle(credential, request_id, "resume"))
