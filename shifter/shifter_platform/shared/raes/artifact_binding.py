"""Compatibility re-export shim for :mod:`shared.contracts.raes.artifact_binding`."""

from shared.contracts.raes.artifact_binding import (
    MAX_ARTIFACT_BINDINGS,
    ArtifactBinding,
    ArtifactBindingError,
)

__all__ = [
    "MAX_ARTIFACT_BINDINGS",
    "ArtifactBinding",
    "ArtifactBindingError",
]
