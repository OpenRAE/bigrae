"""Compatibility re-export shim for :mod:`shared.contracts.warm_pool`."""

from shared.contracts.warm_pool import (
    ActivationInput,
    ActivationInputError,
    CompatibilityKey,
    WarmPoolBucketPolicy,
    WarmPoolCompatibilityError,
    WarmPoolOverride,
    WarmPoolPolicyError,
    WarmPoolRuntimePolicy,
    build_activation_input,
    compatibility_digest,
    load_policy_json,
    parse_activation_input,
    resolve_effective_policy,
)

__all__ = [
    "ActivationInput",
    "ActivationInputError",
    "CompatibilityKey",
    "WarmPoolBucketPolicy",
    "WarmPoolCompatibilityError",
    "WarmPoolOverride",
    "WarmPoolPolicyError",
    "WarmPoolRuntimePolicy",
    "build_activation_input",
    "compatibility_digest",
    "load_policy_json",
    "parse_activation_input",
    "resolve_effective_policy",
]
