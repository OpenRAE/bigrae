"""Unit tests for the Cognito client-secret rotation (#159, #3032)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

import cognito_rotation
from cognito_rotation import RotationError, handler

ARN = "arn:aws:secretsmanager:us-east-2:123456789012:secret:synthetic-cognito"
BUNDLE = {
    "client_id": "client-1",
    "client_secret": "synthetic-current",
    "user_pool_id": "us-east-2_synthetic",
    "domain": "https://synthetic.auth.us-east-2.amazoncognito.com",
    "issuer_url": "https://cognito-idp.us-east-2.amazonaws.com/us-east-2_synthetic",
}


class _NotFound(Exception):
    """Stand-in for the Secrets Manager ResourceNotFoundException."""


def _clients(current: dict, *, pending: dict | None = None, secret_ids: list[str] | None = None):
    sm = MagicMock()
    sm.exceptions.ResourceNotFoundException = _NotFound
    sm.describe_secret.return_value = {
        "RotationEnabled": True,
        "VersionIdsToStages": {"v1": ["AWSCURRENT"], "v2": ["AWSPENDING"]},
    }

    def get_secret_value(**kwargs):
        if kwargs.get("VersionStage") == "AWSPENDING":
            if pending is None:
                raise _NotFound()
            return {"SecretString": json.dumps(pending)}
        return {"SecretString": json.dumps(current)}

    sm.get_secret_value.side_effect = get_secret_value
    cognito = MagicMock()
    cognito.list_user_pool_client_secrets.return_value = {
        "ClientSecrets": [{"ClientSecretId": secret_id} for secret_id in (secret_ids or ["s0"])]
    }
    cognito.add_user_pool_client_secret.return_value = {
        "ClientSecretDescriptor": {"ClientSecretId": "s-new", "ClientSecretValue": "synthetic-new"}
    }
    return sm, cognito


def _run(sm, cognito, step: str) -> None:
    def client(name: str):
        return sm if name == "secretsmanager" else cognito

    with patch("boto3.client", side_effect=client):
        handler({"SecretId": ARN, "ClientRequestToken": "v2", "Step": step}, None)


def test_first_rotation_adds_a_secret_and_keeps_the_client():
    sm, cognito = _clients(BUNDLE)
    _run(sm, cognito, "createSecret")
    cognito.delete_user_pool_client_secret.assert_not_called()
    staged = json.loads(sm.put_secret_value.call_args.kwargs["SecretString"])
    assert staged["client_id"] == "client-1"
    assert staged["client_secret"] == "synthetic-new"
    assert staged["client_secret_id"] == "s-new"
    assert sm.put_secret_value.call_args.kwargs["VersionStages"] == ["AWSPENDING"]


def test_later_rotation_retires_only_the_unused_secret():
    current = {**BUNDLE, "client_secret_id": "s1"}
    sm, cognito = _clients(current, secret_ids=["s0", "s1"])
    _run(sm, cognito, "createSecret")
    cognito.delete_user_pool_client_secret.assert_called_once_with(
        UserPoolId="us-east-2_synthetic", ClientId="client-1", ClientSecretId="s0"
    )


def test_two_secrets_without_a_current_id_are_refused():
    sm, cognito = _clients(BUNDLE, secret_ids=["s0", "s1"])
    with pytest.raises(RotationError, match="current one"):
        _run(sm, cognito, "createSecret")
    cognito.delete_user_pool_client_secret.assert_not_called()


def test_existing_pending_version_is_not_replaced():
    sm, cognito = _clients(BUNDLE, pending={**BUNDLE, "client_secret_id": "s-new"})
    _run(sm, cognito, "createSecret")
    cognito.add_user_pool_client_secret.assert_not_called()


def test_test_step_requires_the_client_to_hold_the_staged_secret():
    sm, cognito = _clients(BUNDLE, pending={**BUNDLE, "client_secret_id": "s-missing"})
    with pytest.raises(RotationError, match="does not hold"):
        _run(sm, cognito, "testSecret")


def test_test_step_refuses_a_changed_client():
    sm, cognito = _clients(BUNDLE, pending={**BUNDLE, "client_id": "client-2", "client_secret_id": "s0"})
    with pytest.raises(RotationError, match="changes the client"):
        _run(sm, cognito, "testSecret")


def test_finish_moves_the_current_stage():
    sm, cognito = _clients(BUNDLE)
    _run(sm, cognito, "finishSecret")
    sm.update_secret_version_stage.assert_called_once_with(
        SecretId=ARN, VersionStage="AWSCURRENT", MoveToVersionId="v2", RemoveFromVersionId="v1"
    )


def test_malformed_bundle_is_refused():
    sm, cognito = _clients({"client_id": "client-1"})
    with pytest.raises(RotationError, match="unexpected structure"):
        _run(sm, cognito, "createSecret")


def test_two_secrets_with_missing_current_id_are_refused():
    current = {**BUNDLE, "client_secret_id": "s-missing"}
    sm, cognito = _clients(current, secret_ids=["s0", "s1"])
    with pytest.raises(RotationError, match="not present"):
        _run(sm, cognito, "createSecret")
    cognito.delete_user_pool_client_secret.assert_not_called()


def test_immediate_rotation_runs_when_schedule_is_disabled():
    sm, cognito = _clients(BUNDLE)
    sm.describe_secret.return_value = {
        "RotationEnabled": False,
        "VersionIdsToStages": {"v1": ["AWSCURRENT"], "v2": ["AWSPENDING"]},
    }
    _run(sm, cognito, "createSecret")
    sm.put_secret_value.assert_called_once()


def test_module_logs_no_secret_value():
    source = open(cognito_rotation.__file__, encoding="utf-8").read()
    assert "logger.info(" in source
    assert "client_secret\"]" not in source.split("logger.info(")[1]
