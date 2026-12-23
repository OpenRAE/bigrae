"""Tests for the provider-neutral secret rotation policy contract (#3032)."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from shared.contracts.secret_rotation import (
    DEFAULT_ROTATION_DAYS,
    NEVER,
    SecretRotationPolicy,
    SecretRotationPolicyError,
    dump_policy_json,
    load_policy_json,
)


def test_defaults_when_env_unset():
    policy = load_policy_json(None)
    assert policy.as_target_dict() == {
        "database": 7,
        "cognito": 30,
        "django": 30,
        "dc-domain-password": 30,
    }
    assert policy.interval_for("database") == 7
    assert policy.interval_for("cognito") == 30
    assert policy.interval_for("django") == 30
    assert policy.interval_for("dc-domain-password") == 30
    assert policy.interval_for("field-encryption") == 90
    assert policy.interval_for("guacamole-json-auth") == 30
    assert policy.interval_for("guacamole-db") == 30
    assert policy.interval_for("openfga-preshared") == 30
    assert policy.interval_for("redis") == NEVER
    assert policy.as_full_target_dict() == DEFAULT_ROTATION_DAYS


def test_accepts_never_and_bounded_ints():
    raw = json.dumps({"database": 14, "cognito": NEVER, "django": 365, "dc-domain-password": 1})
    policy = load_policy_json(raw)
    assert policy.interval_for("database") == 14
    assert policy.interval_for("cognito") == NEVER
    assert policy.interval_for("django") == 365
    assert policy.interval_for("dc-domain-password") == 1
    assert json.loads(dump_policy_json(policy))["dc-domain-password"] == 1


@pytest.mark.parametrize("raw", ["", "   ", "{bad", "[]"])
def test_rejects_blank_or_malformed_json(raw: str):
    with pytest.raises(SecretRotationPolicyError):
        load_policy_json(raw)


@pytest.mark.parametrize(
    "payload",
    [
        {"database": 0},
        {"database": 366},
        {"database": True},
        {"database": "30"},
        {"database": 7.5},
        {"cognito": "always"},
        {"cognito": 1},
        {"django": 1},
        {"field-encryption": 1},
        {"guacamole-json-auth": 1},
        {"guacamole-db": 1},
        {"openfga-preshared": 1},
        {"unknown": 30},
    ],
)
def test_rejects_invalid_values_and_unknown_keys(payload: dict):
    with pytest.raises(ValidationError):
        SecretRotationPolicy.model_validate(payload)
