"""Stable slug registry for Shifter-owned Pydantic schema classes."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pydantic import BaseModel


class UnknownSpecSlugError(LookupError):
    """Raised when a slug is not registered."""


def _build_registry() -> dict[str, type[BaseModel]]:
    """Build the schema registry after imports can no longer form a cycle."""
    from .app import NGFWAppSpec
    from .credentials import DeploymentProfileSpec, SCMCredentialSpec
    from .range import InstanceSpec, RangeSpec
    from .subnet import SubnetSpec

    return {
        "credential.scm": SCMCredentialSpec,
        "credential.deployment_profile": DeploymentProfileSpec,
        "instance.panw-ngfw": InstanceSpec,
        "app.panw-ngfw": NGFWAppSpec,
        "range_spec": RangeSpec,
        "instance_spec": InstanceSpec,
        "subnet_spec": SubnetSpec,
        "ngfw_app_spec": NGFWAppSpec,
    }


_REGISTRY: dict[str, type[BaseModel]] | None = None


def _registry() -> dict[str, type[BaseModel]]:
    """Return the lazily initialized schema registry."""
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = _build_registry()
    return _REGISTRY


def get_model_for_slug(slug: str) -> type[BaseModel]:
    """Return the Pydantic model class for a stable schema slug."""
    try:
        return _registry()[slug]
    except KeyError as exc:
        raise UnknownSpecSlugError(f"Unknown schema slug: {slug}") from exc
