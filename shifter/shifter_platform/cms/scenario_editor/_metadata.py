"""ScenarioMetadata service operations."""

from __future__ import annotations

import logging

from cms.models import ScenarioMetadata
from shared.credentials import CredentialContext

from ._common import ScenarioEditorError
from ._scoped_metadata import update_scoped_metadata

logger = logging.getLogger(__name__)


def update_metadata(
    user: CredentialContext,
    scenario_id: str,
    *,
    enabled: bool | None = None,
    staff_only: bool | None = None,
) -> ScenarioMetadata:
    """Mutate availability only under an admitted native credential and source lock."""
    if not isinstance(user, CredentialContext):
        raise ScenarioEditorError("Scenario metadata authority unavailable")

    return update_scoped_metadata(user, scenario_id, enabled=enabled, staff_only=staff_only)
