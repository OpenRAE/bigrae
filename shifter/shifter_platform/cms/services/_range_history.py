"""Safe Mission Control range history, including terminal native generations."""

from __future__ import annotations

from cms.models import RangeInstance
from shared.credentials import CredentialContext, resolve_current_credential
from shared.enums import RangeSource
from shared.identity_scope import ResourceScope

from ._scoped_range_queries import authorized_range_rows, list_scoped_ranges


def list_mission_control_range_history(
    user: CredentialContext, *, scope: ResourceScope | None = None
) -> list[RangeInstance]:
    """Return the user's Mission Control range history, newest first (#1370)."""
    if not isinstance(user, CredentialContext):
        raise TypeError("user must be a CredentialContext")
    return _principal_range_history(user, scope)


def _principal_range_history(user: CredentialContext, scope: ResourceScope | None) -> list[RangeInstance]:
    """Project native personal or explicitly selected history through current leaf policy."""

    if scope is None:
        current = resolve_current_credential(user)
        candidates = RangeInstance.all_objects.filter(
            owner_principal_uuid=current.principal.uuid,
            range_source=RangeSource.MISSION_CONTROL.value,
        ).order_by("-created_at")

        return authorized_range_rows(current, candidates, include_terminal=True)
    return list_scoped_ranges(user, scope, include_terminal=True, range_source=RangeSource.MISSION_CONTROL.value)
