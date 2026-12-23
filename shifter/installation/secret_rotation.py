"""Portal secret rotation policy at the installation boundary (#3032).

Thin installer adapter over the shared, Django-free
:class:`shared.contracts.secret_rotation.SecretRotationPolicy`. This owns the
``settings.secret_rotation`` block -- a shared, cross-backend platform setting,
not a backend-owned key -- so the loader strips it before each closed backend
settings model and validates it here. The validated form is published to the
runtime by ``installation.render.render_secret_rotation_env``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError
from shared.contracts.secret_rotation import SecretRotationPolicy

from .errors import ConfigIssue

#: Reserved key under ``RootConfig.settings`` that carries the secret rotation policy.
SETTINGS_KEY = "secret_rotation"


def validate_settings_block(settings: Mapping[str, Any]) -> tuple[dict[str, Any], list[ConfigIssue]]:
    """Validate the ``secret_rotation`` block within a ``settings`` mapping.

    An absent key selects the canonical defaults downstream. An explicit null
    or non-mapping value is rejected rather than silently activating defaults.
    """
    normalized = dict(settings)
    issues: list[ConfigIssue] = []
    if SETTINGS_KEY in settings:
        raw = settings[SETTINGS_KEY]
        if raw is None:
            issues.append(
                ConfigIssue(
                    f"settings.{SETTINGS_KEY}",
                    "must not be null; omit the block entirely to use the default rotation policy",
                )
            )
        elif not isinstance(raw, Mapping):
            issues.append(
                ConfigIssue(
                    f"settings.{SETTINGS_KEY}",
                    f"must be a mapping of supported secret rotation target names; got {type(raw).__name__}",
                )
            )
        else:
            try:
                policy = SecretRotationPolicy.model_validate(dict(raw))
                normalized[SETTINGS_KEY] = policy.model_dump(mode="json", by_alias=True, exclude_none=True)
            except ValidationError as exc:
                issues = _issues_from_pydantic_error(exc)
    return normalized, issues


def _issues_from_pydantic_error(exc: ValidationError) -> list[ConfigIssue]:
    """Convert a policy ``ValidationError`` into ``settings.secret_rotation.*`` issues."""
    issues: list[ConfigIssue] = []
    for err in exc.errors():
        loc_parts = [str(part) for part in err["loc"]]
        path = ".".join(["settings", SETTINGS_KEY, *loc_parts]) if loc_parts else f"settings.{SETTINGS_KEY}"
        issues.append(ConfigIssue(path, err["msg"]))
    return issues
