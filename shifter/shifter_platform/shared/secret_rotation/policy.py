"""Compatibility re-export shim for :mod:`shared.contracts.secret_rotation.policy`."""

from shared.contracts.secret_rotation.policy import (
    DEFAULT_ROTATION_DAYS,
    MAX_ROTATION_DAYS,
    MIN_ROTATION_DAYS_BY_TARGET,
    NEVER,
    SECRET_ROTATION_TARGETS,
    RotationInterval,
    SecretRotationPolicy,
    SecretRotationPolicyError,
    SecretRotationTarget,
    dump_policy_json,
    load_policy_json,
    min_rotation_days_for,
)

__all__ = [
    "DEFAULT_ROTATION_DAYS",
    "MAX_ROTATION_DAYS",
    "MIN_ROTATION_DAYS_BY_TARGET",
    "NEVER",
    "SECRET_ROTATION_TARGETS",
    "RotationInterval",
    "SecretRotationPolicy",
    "SecretRotationPolicyError",
    "SecretRotationTarget",
    "dump_policy_json",
    "load_policy_json",
    "min_rotation_days_for",
]
