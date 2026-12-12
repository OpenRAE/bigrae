"""Compatibility re-export shim for :mod:`shared.contracts.schemas.registry`."""

from shared.contracts.schemas.registry import (
    UnknownSpecSlugError,
    get_model_for_slug,
)

__all__ = [
    "UnknownSpecSlugError",
    "get_model_for_slug",
]
