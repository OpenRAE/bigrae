"""Compatibility re-export shim for :mod:`shared.contracts.raes.image_policy`."""

from shared.contracts.raes.image_policy import (
    ResolvedImage,
    is_concrete_image_ref,
    resolve_from_candidates,
    validate_management_ssh_port,
    validate_management_ssh_username,
    validate_provider_image_id,
)

__all__ = [
    "ResolvedImage",
    "is_concrete_image_ref",
    "resolve_from_candidates",
    "validate_management_ssh_port",
    "validate_management_ssh_username",
    "validate_provider_image_id",
]
