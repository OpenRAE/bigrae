"""RAES package-source scenario registry with metadata access overlays."""

from __future__ import annotations

import enum
import logging
from typing import TYPE_CHECKING, Any

from django.db.models import Q

from cms.models import RaesPackageSource, ScenarioMetadata
from shared.credentials import CredentialContext
from shared.identity_scope import ResourceScope
from workspaces.services import content_organization_uuids

from .scoped_registry import list_scoped_scenarios
from .source_entries import _raes_launchable, _raes_source_to_dict

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from shared.schemas.cms_projections import ScenarioProjection

logger = logging.getLogger(__name__)


class ScenarioWorkflow(enum.StrEnum):
    """Workflow purpose a scenario listing / launchability check is scoped to.

    ``STAFF_REVIEW`` is the unfiltered catalog view (staff may see
    non-launchable RAES entries for review). Every other value is a launch
    purpose whose selection must be restricted to launchable entries.
    """

    STAFF_REVIEW = "staff_review"
    RANGE_LAUNCH = "range_launch"
    CTF_EVENT = "ctf_event"
    CTF_PARTICIPANT = "ctf_participant"
    EXPERIMENT = "experiment"


def _get_metadata_map() -> dict[str, dict[str, Any]]:
    """Load all ScenarioMetadata rows as a dict keyed by scenario_id.

    Returns:
        {scenario_id: {"enabled": bool, "staff_only": bool}, ...}
    """

    return {m.scenario_id: {"enabled": m.enabled, "staff_only": m.staff_only} for m in ScenarioMetadata.objects.all()}


def _get_raes_sources() -> list[RaesPackageSource]:
    """Load all RAES package-source rows for the catalog projection.

    Returns:
        List of RaesPackageSource instances.
    """

    return list(
        RaesPackageSource.objects.filter(Q(scope_kind="") | Q(scope_kind="installation", is_operator_published=True))
    )


def list_all_scenarios(
    user: User | CredentialContext | None = None,
    *,
    include_unavailable: bool = False,
    scope: ResourceScope | None = None,
) -> list[ScenarioProjection]:
    """Get all RAES package sources with metadata access overlays applied.

    Args:
        user: Requesting user. If None, returns all (no access filtering).
              If user is not staff, staff_only scenarios are excluded.
              Only enabled scenarios are returned for non-staff users.

    Returns:
        List of scenario dicts sorted by name.
    """
    if isinstance(user, CredentialContext):
        return list_scoped_scenarios(user, scope, include_unavailable=include_unavailable)
    metadata_map = _get_metadata_map()

    result = _raes_source_entries(metadata_map, user=user)

    if not include_unavailable and user is not None and not (user.is_staff or user.is_superuser):
        result = [s for s in result if s["enabled"] and not s["staff_only"]]
    result.sort(key=lambda s: s["name"])
    return result


def _raes_source_entries(metadata_map: dict[str, Any], *, user: User | None = None) -> list[ScenarioProjection]:
    """Build the authoritative RAES catalog entries."""
    entries = []

    organizations = content_organization_uuids(user) if user is not None else None
    for source in _get_raes_sources():
        if (
            source.organization_uuid is not None
            and organizations is not None
            and source.organization_uuid not in organizations
        ):
            continue
        launchable = _raes_launchable(source)
        entries.append(
            _raes_source_to_dict(source, metadata=metadata_map.get(source.scenario_id), launchable=launchable)
        )
    return entries


def get_catalog_entry(
    scenario_id: str, *, user: User | CredentialContext | None = None, scope: ResourceScope | None = None
) -> ScenarioProjection | None:
    """Return the unified projection entry for a scenario id, or None if absent.

    Includes disabled entries for review while enforcing organization ownership
    whenever a caller is supplied. Internal callers may omit the caller.
    """
    for entry in list_all_scenarios(user=user, include_unavailable=True, scope=scope):
        if entry["id"] == scenario_id:
            return entry
    return None


def list_launchable_scenarios(
    user: User | CredentialContext | None = None,
    workflow: ScenarioWorkflow = ScenarioWorkflow.RANGE_LAUNCH,
    *,
    scope: ResourceScope | None = None,
) -> list[ScenarioProjection]:
    """List scenarios a given workflow may launch.

    ``STAFF_REVIEW`` returns the full access-filtered projection (including
    non-launchable RAES entries for review). Every launch workflow returns only
    entries whose ``launchable`` flag is set.
    """
    scenarios = list_all_scenarios(user=user, scope=scope)
    if workflow == ScenarioWorkflow.STAFF_REVIEW:
        return scenarios
    return [s for s in scenarios if s.get("launchable", True)]


def is_scenario_launchable(
    scenario_id: str,
    workflow: ScenarioWorkflow = ScenarioWorkflow.RANGE_LAUNCH,
) -> bool:
    """Whether a scenario id is launchable for the given workflow.

    Unknown ids return False (callers that must distinguish "unknown" from
    "known but not launchable" should use :func:`get_catalog_entry`).
    """
    entry = get_catalog_entry(scenario_id)
    if entry is None:
        return False
    if workflow == ScenarioWorkflow.STAFF_REVIEW:
        return True
    return bool(entry.get("launchable", True))


def get_scenario_detail(scenario_id: str) -> ScenarioProjection:
    """Get a single RAES package-source scenario by ID.

    Args:
        scenario_id: Unique scenario identifier.

    Returns:
        Scenario dict with metadata overlay.

    Raises:
        ValueError: If scenario not found in either source.
    """
    detail = get_catalog_entry(scenario_id)
    if detail is None:
        raise ValueError(f"Scenario '{scenario_id}' not found")
    return detail


def check_scenario_access(
    scenario_id: str, user: User | CredentialContext, *, scope: ResourceScope | None = None
) -> ScenarioProjection:
    """Check if a user can access a scenario. Returns detail dict or raises ValueError.

    Organization ownership applies to staff too. Non-staff users are also
    blocked from disabled or staff_only scenarios.

    Args:
        scenario_id: Unique scenario identifier.
        user: The requesting user.

    Returns:
        Scenario detail dict (from get_scenario_detail).

    Raises:
        ValueError: If scenario not found or user lacks access.
    """
    detail = get_catalog_entry(scenario_id, user=user, scope=scope)
    if detail is None:
        raise ValueError("Scenario is not available")
    if isinstance(user, CredentialContext):
        return detail
    if not (user.is_staff or user.is_superuser) and (not detail["enabled"] or detail["staff_only"]):
        raise ValueError(f"Scenario '{scenario_id}' is not available")
    return detail
