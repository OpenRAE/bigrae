"""Unit tests for the generated-secret rotation function (#3032)."""

from __future__ import annotations

import json
import os
from unittest.mock import MagicMock, patch

import pytest

import secret_rotation
from secret_rotation import RotationError, handler

ARN = "arn:aws:secretsmanager:us-east-2:123456789012:secret:synthetic"


class _NotFound(Exception):
    """Stand-in for the Secrets Manager ResourceNotFoundException."""


def _client(stages: dict[str, list[str]], current: str, *, pending: str | None = None) -> MagicMock:
    client = MagicMock()
    client.exceptions.ResourceNotFoundException = _NotFound
    client.describe_secret.return_value = {"RotationEnabled": True, "VersionIdsToStages": stages}

    def get_secret_value(**kwargs):
        if kwargs.get("VersionStage") == "AWSPENDING":
            if pending is None:
                raise _NotFound()
            return {"SecretString": pending}
        return {"SecretString": current}

    client.get_secret_value.side_effect = get_secret_value
    client.get_random_password.return_value = {"RandomPassword": "Synthetic-Password-0123456789!"}
    return client


def _run(client: MagicMock, strategy: str, step: str, token: str = "v2") -> None:
    with (
        patch.dict(os.environ, {"SECRET_STRATEGIES": json.dumps({ARN: strategy})}, clear=True),
        patch("boto3.client", return_value=client),
    ):
        handler({"SecretId": ARN, "ClientRequestToken": token, "Step": step}, None)


def _django(signing: str, fallbacks: list[str]) -> str:
    return json.dumps(
        {"django_secret_key": signing, "django_secret_key_fallbacks": fallbacks, "field_encryption_key": "fek="}
    )


def test_django_rotation_promotes_the_staged_key_and_keeps_the_old_one():
    client = _client({"v1": ["AWSCURRENT"], "v2": ["AWSPENDING"]}, _django("current", ["staged", "older"]))
    _run(client, "django-staged", "createSecret")
    written = json.loads(client.put_secret_value.call_args.kwargs["SecretString"])
    assert written["django_secret_key"] == "staged"
    assert written["django_secret_key_fallbacks"][1:] == ["current", "older"]
    assert written["django_secret_key_fallbacks"][0] not in {"staged", "current", "older"}
    assert written["field_encryption_key"] == "fek="
    assert client.put_secret_value.call_args.kwargs["VersionStages"] == ["AWSPENDING"]


def test_django_fallbacks_stay_bounded():
    fallbacks = ["staged", "a", "b", "c", "d"]
    rotated = secret_rotation._next_django(json.loads(_django("current", fallbacks)))
    assert len(rotated["django_secret_key_fallbacks"]) == secret_rotation._MAX_FALLBACKS


def test_django_without_staged_key_is_refused():
    with pytest.raises(RotationError, match="staged"):
        secret_rotation._next_django(json.loads(_django("current", [])))


def test_hex_rotation_keeps_the_value_length():
    client = _client({"v1": ["AWSCURRENT"], "v2": ["AWSPENDING"]}, "ab" * 32)
    _run(client, "hex", "createSecret")
    value = client.put_secret_value.call_args.kwargs["SecretString"]
    assert len(value) == 64
    int(value, 16)


def test_password_rotation_excludes_shell_characters():
    client = _client({"v1": ["AWSCURRENT"], "v2": ["AWSPENDING"]}, "Old-Password-0123456789!")
    _run(client, "password", "createSecret")
    request = client.get_random_password.call_args.kwargs
    assert '"' in request["ExcludeCharacters"]
    assert "$" in request["ExcludeCharacters"]
    assert "`" in request["ExcludeCharacters"]
    assert request["RequireEachIncludedType"] is True


def test_existing_pending_version_is_not_replaced():
    client = _client({"v1": ["AWSCURRENT"], "v2": ["AWSPENDING"]}, "ab" * 32, pending="cd" * 32)
    _run(client, "hex", "createSecret")
    client.put_secret_value.assert_not_called()


def test_test_step_refuses_a_bad_django_payload():
    client = _client(
        {"v1": ["AWSCURRENT"], "v2": ["AWSPENDING"]},
        _django("current", ["staged"]),
        pending=json.dumps({"django_secret_key": "x", "django_secret_key_fallbacks": []}),
    )
    with pytest.raises(RotationError):
        _run(client, "django-staged", "testSecret")


def test_finish_moves_the_current_stage():
    client = _client({"v1": ["AWSCURRENT"], "v2": ["AWSPENDING"]}, "ab" * 32)
    _run(client, "hex", "finishSecret")
    client.update_secret_version_stage.assert_called_once_with(
        SecretId=ARN, VersionStage="AWSCURRENT", MoveToVersionId="v2", RemoveFromVersionId="v1"
    )


def test_unconfigured_secret_is_refused():
    client = _client({"v2": ["AWSPENDING"]}, "ab" * 32)
    with (
        patch.dict(os.environ, {"SECRET_STRATEGIES": json.dumps({"other": "hex"})}, clear=True),
        patch("boto3.client", return_value=client),
        pytest.raises(RotationError, match="strategy"),
    ):
        handler({"SecretId": ARN, "ClientRequestToken": "v2", "Step": "createSecret"}, None)


def test_immediate_rotation_runs_when_schedule_is_disabled():
    client = _client({"v1": ["AWSCURRENT"], "v2": ["AWSPENDING"]}, "ab" * 32)
    client.describe_secret.return_value = {
        "RotationEnabled": False,
        "VersionIdsToStages": {"v1": ["AWSCURRENT"], "v2": ["AWSPENDING"]},
    }
    _run(client, "hex", "createSecret")
    client.put_secret_value.assert_called_once()
