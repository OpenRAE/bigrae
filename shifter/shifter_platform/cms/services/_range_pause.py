"""Range pause entry points for authenticated callers."""

from shared.credentials import CredentialContext

from ._scoped_range_lifecycle import run_scoped_range_lifecycle


def pause_range(credential: CredentialContext, range_instance_pk: int) -> None:
    """Pause an authorized range by its CMS primary key."""
    run_scoped_range_lifecycle(credential, "pause", instance_pk=range_instance_pk)


def pause_range_by_request_id(credential: CredentialContext, request_id: str) -> None:
    """Pause an authorized range by its request UUID."""
    run_scoped_range_lifecycle(credential, "pause", request_id=request_id)
