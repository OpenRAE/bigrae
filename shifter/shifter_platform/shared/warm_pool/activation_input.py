"""Compatibility re-export shim for :mod:`shared.contracts.warm_pool.activation_input`."""

from shared.contracts.warm_pool.activation_input import (
    ACTIVATION_SCHEMA,
    ActivationClaimant,
    ActivationGeneration,
    ActivationInput,
    ActivationInputError,
    build_activation_input,
    parse_activation_input,
)

__all__ = [
    "ACTIVATION_SCHEMA",
    "ActivationClaimant",
    "ActivationGeneration",
    "ActivationInput",
    "ActivationInputError",
    "build_activation_input",
    "parse_activation_input",
]
