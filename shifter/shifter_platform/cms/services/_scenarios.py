"""Scenario service entrypoints (list / get / validate)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from cms.exceptions import CMSError
from cms.models import AgentConfig, RaesPackageSource
from cms.scenarios.registry import (
    ScenarioWorkflow,
    check_scenario_access,
    get_scenario_detail,
    is_scenario_launchable,
    list_all_scenarios,
)
from cms.scenarios.registry import list_launchable_scenarios as _registry_list_launchable
from shared.credentials import CredentialContext
from shared.identity_scope import ResourceScope
from shared.log_sanitize import safe_log_value

if TYPE_CHECKING:
    from shared.schemas.cms_projections import ScenarioProjection

logger = logging.getLogger(__name__)


def list_scenarios(user: CredentialContext, *, scope: ResourceScope | None = None) -> list[ScenarioProjection]:
    """Get available scenarios with metadata."""
    if not isinstance(user, CredentialContext):
        raise TypeError("user must be a CredentialContext")
    return list_all_scenarios(user=user, scope=scope)


def list_launchable_scenarios(
    user: CredentialContext, workflow: str = "range_launch", *, scope: ResourceScope | None = None
) -> list[ScenarioProjection]:
    """Get scenarios a given launch workflow may consume."""
    if not isinstance(user, CredentialContext):
        raise TypeError("user must be a CredentialContext")
    return _registry_list_launchable(user=user, workflow=ScenarioWorkflow(workflow), scope=scope)


def range_scenario_name(scenario_id: str) -> str | None:
    """Return the catalog name of the package source that a range records.

    The name is the same value that the catalog projection shows as ``name``.
    Pass only the ``scenario_id`` of a range that the caller can already
    enter. Access to the range authorizes its scenario name and grants no
    other access.

    Args:
        scenario_id: The ``scenario_id`` recorded on an authorized range.

    Returns:
        The catalog name, or None when no package source has this id.
    """
    source = RaesPackageSource.objects.only("scenario_id", "package_name").filter(scenario_id=scenario_id).first()
    return source.package_identity if source is not None else None


def get_scenario(
    scenario_id: str, *, credential: CredentialContext | None = None, scope: ResourceScope | None = None
) -> ScenarioProjection:
    """Get a single scenario template by ID.

    Uses the RAES package-source registry.

    Args:
        scenario_id: Unique scenario identifier

    Returns:
        Scenario dictionary with id, name, description, requirements,
        instances, is_default, enabled, staff_only fields.

    Raises:
        CMSError: If scenario not found
    """

    if credential is not None:
        try:
            return check_scenario_access(scenario_id, credential, scope=scope)
        except ValueError:
            raise CMSError("Scenario unavailable") from None

    logger.debug("get_scenario called for scenario_id=%s", safe_log_value(scenario_id))

    try:
        return get_scenario_detail(scenario_id)

    except ValueError as e:
        logger.warning("get_scenario: scenario '%s' not found", safe_log_value(scenario_id))
        raise CMSError(f"Scenario '{scenario_id}' not found") from e
    except Exception:
        logger.exception(
            "Error in get_scenario for scenario_id=%s",
            safe_log_value(scenario_id),
        )
        raise


def validate_scenario_requirements(scenario_id: str, agent: AgentConfig | None) -> None:
    """Validate that a registered RAES scenario is available for launch.

    Args:
        scenario_id: Scenario to validate against
        agent: AgentConfig instance (or None)

    Returns:
        None if validation passes

    Raises:
        CMSError: If validation fails (agent missing, wrong OS, etc.)
    """

    del agent

    logger.debug(
        "validate_scenario_requirements called for scenario_id=%s",
        safe_log_value(scenario_id),
    )

    if not is_scenario_launchable(scenario_id):
        logger.warning(
            "validate_scenario_requirements: scenario '%s' is not launchable",
            safe_log_value(scenario_id),
        )
        raise CMSError(f"Scenario '{scenario_id}' is not available for launch")

    logger.debug(
        "validate_scenario_requirements: validation passed for scenario_id=%s",
        safe_log_value(scenario_id),
    )
