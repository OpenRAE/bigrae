"""Provider-neutral portal secret rotation policy (#3032, #3066).

One immutable typed contract shared by the installation package (install-time
validation of ``settings.secret_rotation`` in ``bigrae.yaml``) and Django
settings (runtime binding from ``SECRET_ROTATION_POLICY_JSON``). Deliberately
Django-free and provider-neutral so AWS (#3032) and GCP (#3066) share the same
contract without duplicating models or exposing provider identifiers.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError, model_validator

__all__ = [
    "AWS_ROTATION_TARGETS",
    "DEFAULT_ROTATION_DAYS",
    "GCP_DEFAULT_ROTATION_DAYS",
    "GCP_ROTATION_TARGETS",
    "GCP_TARGET_CAPABILITIES",
    "MAX_ROTATION_DAYS",
    "MIN_ROTATION_DAYS_BY_TARGET",
    "NEVER",
    "SECRET_ROTATION_TARGETS",
    "CapabilityStatus",
    "RotationInterval",
    "SecretRotationPolicy",
    "SecretRotationPolicyError",
    "SecretRotationTarget",
    "TargetCapability",
    "dump_policy_json",
    "load_policy_json",
    "min_rotation_days_for",
]

NEVER: Literal["never"] = "never"
MAX_ROTATION_DAYS = 365

CapabilityStatus = Literal["supported", "unsupported", "not_applicable"]


@dataclass(frozen=True, slots=True)
class TargetCapability:
    """Backend capability state and safe human-readable reason for one target."""

    status: CapabilityStatus
    reason: str = ""


SecretRotationTarget = Literal[
    "database",
    "cognito",
    "django",
    "dc-domain-password",
    "field-encryption",
    "guacamole-json-auth",
    "guacamole-db",
    "openfga-preshared",
    "redis",
]

AWS_ROTATION_TARGETS: tuple[SecretRotationTarget, ...] = (
    "database",
    "cognito",
    "django",
    "dc-domain-password",
)

GCP_ROTATION_TARGETS: tuple[SecretRotationTarget, ...] = (
    "django",
    "field-encryption",
    "guacamole-json-auth",
    "guacamole-db",
    "openfga-preshared",
    "redis",
    "dc-domain-password",
)

SECRET_ROTATION_TARGETS: tuple[SecretRotationTarget, ...] = (
    "database",
    "cognito",
    "django",
    "dc-domain-password",
    "field-encryption",
    "guacamole-json-auth",
    "guacamole-db",
    "openfga-preshared",
    "redis",
)

DEFAULT_ROTATION_DAYS: dict[SecretRotationTarget, int | Literal["never"]] = {
    "database": 7,
    "cognito": 30,
    "django": 30,
    "dc-domain-password": 30,
    "field-encryption": 90,
    "guacamole-json-auth": 30,
    "guacamole-db": 30,
    "openfga-preshared": 30,
    "redis": NEVER,
}

# Startup-bound secrets require at least 2 days between scheduled rotations so
# credential refresh and consumer restart cycles adopt each version before the
# next rotation retires the previous one.
MIN_ROTATION_DAYS_BY_TARGET: dict[SecretRotationTarget, int] = {
    "database": 1,
    "cognito": 2,
    "django": 2,
    "dc-domain-password": 1,
    "field-encryption": 2,
    "guacamole-json-auth": 2,
    "guacamole-db": 2,
    "openfga-preshared": 2,
    "redis": 1,
}

GCP_TARGET_CAPABILITIES: dict[SecretRotationTarget, TargetCapability] = {
    "django": TargetCapability("supported"),
    "field-encryption": TargetCapability("supported"),
    "guacamole-json-auth": TargetCapability("supported"),
    "guacamole-db": TargetCapability("supported"),
    "openfga-preshared": TargetCapability("supported"),
    "redis": TargetCapability(
        "unsupported",
        "Standard Memorystore Redis has no dual-token rotation; toggling AUTH drops authentication and clients.",
    ),
    "dc-domain-password": TargetCapability(
        "unsupported",
        "Updating Secret Manager does not rotate live Windows domain controllers; use guest-aware range rotation.",
    ),
    "database": TargetCapability(
        "not_applicable",
        "GCP deployments require Cloud SQL IAM authentication; static SQL password bundles are dormant.",
    ),
    "cognito": TargetCapability(
        "not_applicable",
        "Cognito is an AWS identity resource and does not apply to GCP deployments.",
    ),
}

GCP_DEFAULT_ROTATION_DAYS: dict[SecretRotationTarget, int | Literal["never"]] = {
    "database": NEVER,
    "cognito": NEVER,
    "django": 30,
    "dc-domain-password": NEVER,
    "field-encryption": 90,
    "guacamole-json-auth": 30,
    "guacamole-db": 30,
    "openfga-preshared": 30,
    "redis": NEVER,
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
    field_encryption: RotationInterval | None = Field(default=None, alias="field-encryption")
    guacamole_json_auth: RotationInterval | None = Field(default=None, alias="guacamole-json-auth")
    guacamole_db: RotationInterval | None = Field(default=None, alias="guacamole-db")
    openfga_preshared: RotationInterval | None = Field(default=None, alias="openfga-preshared")
    redis: RotationInterval | None = None

    @model_validator(mode="after")
    def _enforce_target_minimums(self) -> SecretRotationPolicy:
        for target, value in self.as_full_target_dict().items():
            if isinstance(value, int) and value < MIN_ROTATION_DAYS_BY_TARGET[target]:
                minimum = MIN_ROTATION_DAYS_BY_TARGET[target]
                raise ValueError(
                    f"{target} requires at least {minimum} days between scheduled rotations "
                    "to allow the daily credential refresh cycle to adopt each version."
                )
        return self

    def interval_for(self, target: SecretRotationTarget, *, provider: str | None = None) -> RotationInterval:
        """Return the configured baseline interval (or provider default) for one target."""
        attr = target.replace("-", "_")
        result: RotationInterval
        if provider == "gcp":
            cap = GCP_TARGET_CAPABILITIES.get(target)
            explicit = getattr(self, attr) if attr in self.model_fields_set else None
            if cap is not None and cap.status != "supported":
                result = GCP_DEFAULT_ROTATION_DAYS[target]
            else:
                result = explicit if explicit is not None else GCP_DEFAULT_ROTATION_DAYS[target]
        else:
            value = getattr(self, attr)
            result = DEFAULT_ROTATION_DAYS[target] if value is None else value
        return result

    def as_target_dict(self) -> dict[SecretRotationTarget, RotationInterval]:
        """Return the core target mapping compatible with existing AWS policy serialization."""
        return {
            "database": self.database,
            "cognito": self.cognito,
            "django": self.django,
            "dc-domain-password": self.dc_domain_password,
        }

    def as_full_target_dict(self) -> dict[SecretRotationTarget, RotationInterval]:
        """Return all targets with explicit overrides or canonical defaults."""
        return {target: self.interval_for(target) for target in SECRET_ROTATION_TARGETS}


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
    """Serialize the policy to compact canonical JSON omitting unset optional targets."""
    return policy.model_dump_json(by_alias=True, exclude_none=True)
