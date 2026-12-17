"""Tests for the AWS platform credential refresh (#3032)."""

from __future__ import annotations

import json

import pytest

from shared.cloud import platform_credential_refresh as refresh_module
from shared.cloud.platform_credential_refresh import RefreshError

DB_ARN = "arn:aws:secretsmanager:us-east-2:123456789012:secret:shifter/example/eks/guacamole-db"
KEY_ARN = "arn:aws:secretsmanager:us-east-2:123456789012:secret:shifter/example/eks/guacamole-json-auth"
SYNTHETIC_PASSWORD = "synthetic-password"
SYNTHETIC_KEY = "ab" * 32


class _Secrets:
    def __init__(self, values: dict[str, str]) -> None:
        self.values = values

    def get_secret_value(self, **request: str):
        return {"SecretString": self.values[request["SecretId"]]}


class _ApiError(Exception):
    pass


class _Core:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.fail = fail

    def patch_namespaced_secret(self, name, namespace, body):
        if self.fail:
            raise _ApiError("synthetic api failure")
        self.calls.append((name, namespace, body))


class _Apps:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []

    def patch_namespaced_deployment(self, name, namespace, body):
        self.calls.append((name, namespace, body))


def _secrets(login: object = None, key: str = SYNTHETIC_KEY) -> _Secrets:
    login = login if login is not None else {"username": "guacamole_admin_clone", "password": SYNTHETIC_PASSWORD}
    return _Secrets({DB_ARN: json.dumps(login), KEY_ARN: key})


def _refresh(secrets, core, apps, deployments=("portal-web", "guacamole-client")):
    refresh_module.refresh(
        secrets,
        core,
        apps,
        refresh_module.RefreshTarget(database_arn=DB_ARN, json_auth_arn=KEY_ARN, deployments=list(deployments)),
        now="2026-11-29T03:00:00Z",
        api_errors=(_ApiError,),
    )


def test_refresh_copies_the_current_values_and_restarts_each_consumer():
    core, apps = _Core(), _Apps()
    _refresh(_secrets(), core, apps)
    assert core.calls == [
        (
            "guacamole-runtime",
            "shifter-platform",
            {
                "stringData": {
                    "POSTGRESQL_USER": "guacamole_admin_clone",
                    "POSTGRESQL_PASSWORD": SYNTHETIC_PASSWORD,
                    "JSON_SECRET_KEY": SYNTHETIC_KEY,
                }
            },
        )
    ]
    assert [name for name, _, _ in apps.calls] == ["portal-web", "guacamole-client"]
    annotations = apps.calls[0][2]["spec"]["template"]["metadata"]["annotations"]
    assert annotations == {refresh_module.RESTART_ANNOTATION: "2026-11-29T03:00:00Z"}


@pytest.mark.parametrize(
    "login",
    [{"username": "Bad Name", "password": "x"}, {"username": "guacamole_admin", "password": ""}, ["not", "a", "map"]],
)
def test_invalid_login_is_refused_before_any_patch(login):
    core, apps = _Core(), _Apps()
    with pytest.raises(RefreshError):
        _refresh(_secrets(login=login), core, apps)
    assert core.calls == [] and apps.calls == []


def test_invalid_json_key_is_refused_before_any_patch():
    core, apps = _Core(), _Apps()
    with pytest.raises(RefreshError, match="JSON-auth"):
        _refresh(_secrets(key="not-hex"), core, apps)
    assert core.calls == [] and apps.calls == []


def test_api_failure_is_bounded_and_holds_no_value():
    with pytest.raises(RefreshError) as raised:
        _refresh(_secrets(), _Core(fail=True), _Apps())
    assert SYNTHETIC_PASSWORD not in str(raised.value)
    assert raised.value.__cause__ is None


@pytest.mark.parametrize("raw", ["", "[]", '["Bad_Name"]', '["a","a"]', '{"a": 1}'])
def test_invalid_deployment_lists_are_refused(raw):
    with pytest.raises(RefreshError):
        refresh_module.parse_deployments(raw)


def test_invalid_arn_is_refused():
    with pytest.raises(RefreshError):
        refresh_module.parse_arn("arn:aws:s3:::bucket")
