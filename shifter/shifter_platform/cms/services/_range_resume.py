"""Range resume entry points for authenticated callers."""

from shared.credentials import CredentialContext

from ._scoped_range_lifecycle import run_scoped_range_lifecycle


def resume_range(credential: CredentialContext, range_instance_pk: int) -> None:
    """Resume an authorized range by its CMS primary key."""
    run_scoped_range_lifecycle(credential, "resume", instance_pk=range_instance_pk)


def resume_range_by_request_id(credential: CredentialContext, request_id: str) -> None:
    """Resume an authorized range by its request UUID."""
    run_scoped_range_lifecycle(credential, "resume", request_id=request_id)
