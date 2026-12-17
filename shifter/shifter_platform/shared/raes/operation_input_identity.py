"""Compatibility re-export shim for :mod:`shared.contracts.raes.operation_input_identity`."""

from shared.contracts.raes.operation_input_identity import (
    RaesOperationInputError,
    RaesRangeIdentity,
    candidate_key,
    image_lookup_key,
    plan_image_lookup_keys,
)

__all__ = [
    "RaesOperationInputError",
    "RaesRangeIdentity",
    "candidate_key",
    "image_lookup_key",
    "plan_image_lookup_keys",
]
