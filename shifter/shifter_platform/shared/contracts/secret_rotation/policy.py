"""Provider-neutral portal secret rotation policy (#3032).

One immutable typed contract shared by the installation package (install-time
validation of ``settings.secret_rotation`` in ``bigrae.yaml``) and Django
settings (runtime binding from ``SECRET_ROTATION_POLICY_JSON``). Deliberately
Django-free and provider-neutral so AWS (#3032) and GCP (#3066) share the same
contract without duplicating models or exposing provider identifiers.
"""

from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError, model_validator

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

NEVER: Literal["never"] = "never"
MAX_ROTATION_DAYS = 365

SecretRotationTarget = Literal["database", "cognito", "django", "dc-domain-password"]
SECRET_ROTATION_TARGETS: tuple[SecretRotationTarget, ...] = (
    "database",
    "cognito",
    "django",
    "dc-domain-password",
)

DEFAULT_ROTATION_DAYS: dict[SecretRotationTarget, int] = {
    "database": 7,
    "cognito": 30,
    "django": 30,
    "dc-domain-password": 30,
}

# Startup-bound secrets (cognito, django) require at least 2 days between
# scheduled rotations so the daily platform-credential-refresh CronJob can
# restart consumers before the next rotation revokes the previous version.
MIN_ROTATION_DAYS_BY_TARGET: dict[SecretRotationTarget, int] = {
    "database": 1,
    "cognito": 2,
    "django": 2,
    "dc-domain-password": 1,
}


def min_rotation_days_for(target: SecretRotationTarget) -> int:
    """Return the minimum allowed scheduled rotation interval in days."""
    return MIN_ROTATION_DAYS_BY_TARGET[target]


# StrictInt rejects bools, floats, and numeric strings.
_RotationDays = Annotated[StrictInt, Field(ge=1, le=MAX_ROTATION_DAYS)]
RotationInterval = _RotationDays | Literal["never"]


class SecretRotationPolicyError(Exception):
    """The secret rotation policy JSON is missing, malformed, or invalid."""


class SecretRotationPolicy(BaseModel):
    """Operator-declared portal secret rotation baseline policy (provider-neutral)."""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    database: RotationInterval = DEFAULT_ROTATION_DAYS["database"]
    cognito: RotationInterval = DEFAULT_ROTATION_DAYS["cognito"]
    django: RotationInterval = DEFAULT_ROTATION_DAYS["django"]
    dc_domain_password: RotationInterval = Field(
        default=DEFAULT_ROTATION_DAYS["dc-domain-password"],
        alias="dc-domain-password",
    )

    @model_validator(mode="after")
    def _enforce_target_minimums(self) -> SecretRotationPolicy:
        for target, value in self.as_target_dict().items():
            if isinstance(value, int) and value < MIN_ROTATION_DAYS_BY_TARGET[target]:
                minimum = MIN_ROTATION_DAYS_BY_TARGET[target]
                raise ValueError(
                    f"{target} requires at least {minimum} days between scheduled rotations "
                    "to allow the daily credential refresh cycle to adopt each version."
                )
        return self

    def interval_for(self, target: SecretRotationTarget) -> RotationInterval:
        """Return the configured baseline interval for one logical target."""
        if target == "dc-domain-password":
            return self.dc_domain_password
        return getattr(self, target)

    def as_target_dict(self) -> dict[SecretRotationTarget, RotationInterval]:
        """Return the target-keyed baseline mapping using canonical target names."""
        return {
            "database": self.database,
            "cognito": self.cognito,
            "django": self.django,
            "dc-domain-password": self.dc_domain_password,
        }


def load_policy_json(raw: str | None) -> SecretRotationPolicy:
    """Parse the policy JSON delivered at runtime, failing closed on bad input.

    Only true absence (``raw is None``) yields the canonical defaults. A present
    but blank value is rejected as a broken deployment substitution.
    """
    if raw is None:
        return SecretRotationPolicy()
    text = raw.strip()
    if not text:
        raise SecretRotationPolicyError(
            "Secret rotation policy is present but blank; unset the variable to use the defaults"
        )
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SecretRotationPolicyError(f"Secret rotation policy is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SecretRotationPolicyError("Secret rotation policy must be a JSON object")
    try:
        return SecretRotationPolicy.model_validate(data)
    except ValidationError as exc:
        raise SecretRotationPolicyError(f"Secret rotation policy is invalid: {exc}") from exc


def dump_policy_json(policy: SecretRotationPolicy) -> str:
    """Serialize the policy to compact canonical JSON using canonical target aliases."""
    return policy.model_dump_json(by_alias=True)
