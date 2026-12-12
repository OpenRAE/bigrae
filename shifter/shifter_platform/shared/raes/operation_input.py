"""Compatibility re-export shim for :mod:`shared.contracts.raes.operation_input`."""

from shared.contracts.raes.operation_input import (
    MAX_ACCESS_BINDINGS,
    MAX_ARTIFACT_BINDINGS,
    MAX_DELIVERY_BINDINGS,
    MAX_IMAGE_CANDIDATES,
    MAX_IMAGE_KEYS,
    RaesInputBindings,
    RaesOperationInput,
    RaesOperationInputError,
    RaesRangeIdentity,
    RaesRemoteAccess,
    build_raes_operation_input,
    candidate_key,
    image_lookup_key,
    parse_raes_operation_input,
    plan_image_lookup_keys,
)

__all__ = [
    "MAX_ACCESS_BINDINGS",
    "MAX_ARTIFACT_BINDINGS",
    "MAX_DELIVERY_BINDINGS",
    "MAX_IMAGE_CANDIDATES",
    "MAX_IMAGE_KEYS",
    "RaesInputBindings",
    "RaesOperationInput",
    "RaesOperationInputError",
    "RaesRangeIdentity",
    "RaesRemoteAccess",
    "build_raes_operation_input",
    "candidate_key",
    "image_lookup_key",
    "parse_raes_operation_input",
    "plan_image_lookup_keys",
]
