"""Tests for installation.secret_rotation and render_secret_rotation_env (#3032)."""

from __future__ import annotations

import json

from installation.render import render_secret_rotation_env
from installation.secret_rotation import SETTINGS_KEY, validate_settings_block


class _DummyConfig:
    def __init__(self, settings: dict) -> None:
        self.settings = settings


def test_absent_block_returns_no_issues():
    normalized, issues = validate_settings_block({})
    assert normalized == {}
    assert issues == []


def test_null_block_is_rejected():
    _, issues = validate_settings_block({SETTINGS_KEY: None})
    assert len(issues) == 1
    assert "must not be null" in issues[0].message


def test_non_mapping_block_is_rejected():
    _, issues = validate_settings_block({SETTINGS_KEY: 30})
    assert len(issues) == 1
    assert "mapping" in issues[0].message


def test_valid_block_normalizes_with_aliases():
    normalized, issues = validate_settings_block({SETTINGS_KEY: {"cognito": "never", "dc-domain-password": 15}})
    assert issues == []
    assert normalized[SETTINGS_KEY] == {
        "database": 7,
        "cognito": "never",
        "django": 30,
        "dc-domain-password": 15,
    }


def test_render_secret_rotation_env_defaults_and_override():
    default_line = render_secret_rotation_env(_DummyConfig({}))
    assert default_line.startswith("SECRET_ROTATION_POLICY_JSON=")
    default_payload = json.loads(default_line.split("=", 1)[1])
    assert default_payload == {"database": 7, "cognito": 30, "django": 30, "dc-domain-password": 30}

    override_line = render_secret_rotation_env(_DummyConfig({SETTINGS_KEY: {"database": "never", "django": 60}}))
    override_payload = json.loads(override_line.split("=", 1)[1])
    assert override_payload == {"database": "never", "cognito": 30, "django": 60, "dc-domain-password": 30}
