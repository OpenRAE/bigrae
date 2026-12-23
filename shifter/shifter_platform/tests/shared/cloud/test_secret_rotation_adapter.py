"""Tests for the AWS secret rotation cloud adapter (#3032)."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError
from django.test import override_settings

from shared.cloud import get_secret_rotation_adapter
from shared.cloud.aws.secret_rotation import AwsSecretRotationAdapter
from shared.cloud.exceptions import CloudProviderNotImplementedError
from shared.cloud.secret_rotation import (
    RotationOutcomeUncertainError,
    SecretRotationAdapterError,
)

ARN = "arn:aws:secretsmanager:us-east-2:123456789012:secret:synthetic-cognito"
LAMBDA = "arn:aws:lambda:us-east-2:123456789012:function:synthetic-cognito-rotation"


def _sm_client(rotated_at: datetime | None = None) -> MagicMock:
    sm = MagicMock()
    sm.describe_secret.return_value = {
        "RotationEnabled": True,
        "RotationRules": {"AutomaticallyAfterDays": 14},
        "LastRotatedDate": rotated_at or datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
    }
    return sm


def test_update_schedule_days_calls_rotate_secret():
    sm = _sm_client()
    adapter = AwsSecretRotationAdapter(client=sm)
    env = {"COGNITO_CLIENT_SECRET_ARN": ARN, "COGNITO_ROTATION_LAMBDA_ARN": LAMBDA}
    with patch.dict(os.environ, env, clear=True):
        obs = adapter.update_schedule("cognito", 14)
    sm.rotate_secret.assert_called_once_with(
        SecretId=ARN,
        RotateImmediately=False,
        RotationRules={"AutomaticallyAfterDays": 14},
        RotationLambdaARN=LAMBDA,
    )
    assert obs.interval_days == 14


def test_update_schedule_never_cancels_automatic_rotation():
    sm = _sm_client()
    sm.describe_secret.return_value = {"RotationEnabled": False, "RotationRules": {}}
    adapter = AwsSecretRotationAdapter(client=sm)
    env = {"COGNITO_CLIENT_SECRET_ARN": ARN, "COGNITO_ROTATION_LAMBDA_ARN": LAMBDA}
    with patch.dict(os.environ, env, clear=True):
        obs = adapter.update_schedule("cognito", "never")
    sm.cancel_rotate_secret.assert_called_once_with(SecretId=ARN)
    assert obs.rotation_enabled is False


def test_update_schedule_never_rejects_contradictory_enabled_state():
    sm = _sm_client()
    adapter = AwsSecretRotationAdapter(client=sm)
    env = {"COGNITO_CLIENT_SECRET_ARN": ARN, "COGNITO_ROTATION_LAMBDA_ARN": LAMBDA}
    with patch.dict(os.environ, env, clear=True), pytest.raises(SecretRotationAdapterError) as exc:
        adapter.update_schedule("cognito", "never")
    assert exc.value.code == "schedule_not_preserved"


def test_rotate_now_under_never_omits_rotation_rules():
    sm = _sm_client()
    sm.describe_secret.return_value = {
        "RotationEnabled": False,
        "RotationRules": {},
        "VersionIdsToStages": {"v1": ["AWSCURRENT"], "v2": ["AWSPENDING"]},
    }
    sm.rotate_secret.return_value = {"VersionId": "v2"}
    adapter = AwsSecretRotationAdapter(client=sm)
    env = {"COGNITO_CLIENT_SECRET_ARN": ARN, "COGNITO_ROTATION_LAMBDA_ARN": LAMBDA}
    with patch.dict(os.environ, env, clear=True):
        obs = adapter.rotate_now("cognito", "never")
    sm.rotate_secret.assert_called_once_with(
        SecretId=ARN,
        RotateImmediately=True,
        RotationLambdaARN=LAMBDA,
    )
    assert obs.rotation_enabled is False
    assert obs.pending_version_id == "v2"


def test_rotate_now_under_never_rejects_reenabled_schedule():
    sm = _sm_client()
    sm.describe_secret.return_value = {
        "RotationEnabled": True,
        "RotationRules": {"AutomaticallyAfterDays": 30},
        "VersionIdsToStages": {"v1": ["AWSCURRENT"]},
    }
    sm.rotate_secret.return_value = {"VersionId": "v1"}
    adapter = AwsSecretRotationAdapter(client=sm)
    env = {"COGNITO_CLIENT_SECRET_ARN": ARN, "COGNITO_ROTATION_LAMBDA_ARN": LAMBDA}
    with patch.dict(os.environ, env, clear=True), pytest.raises(SecretRotationAdapterError) as exc:
        adapter.rotate_now("cognito", "never")
    assert exc.value.code == "schedule_not_preserved"
    sm.cancel_rotate_secret.assert_called_once_with(SecretId=ARN)


def test_rotate_now_under_never_returns_pending_without_canceling_in_progress_rotation():
    sm = _sm_client()
    sm.describe_secret.return_value = {
        "RotationEnabled": True,
        "RotationRules": {"AutomaticallyAfterDays": 30},
        "VersionIdsToStages": {"v1": ["AWSCURRENT"], "v2": ["AWSPENDING"]},
    }
    sm.rotate_secret.return_value = {"VersionId": "v2"}
    adapter = AwsSecretRotationAdapter(client=sm)
    env = {"COGNITO_CLIENT_SECRET_ARN": ARN, "COGNITO_ROTATION_LAMBDA_ARN": LAMBDA}
    with patch.dict(os.environ, env, clear=True):
        obs = adapter.rotate_now("cognito", "never")
    assert obs.rotation_enabled is True
    assert obs.pending_version_id == "v2"
    assert obs.requested_version_id == "v2"
    sm.cancel_rotate_secret.assert_not_called()


def test_database_rotate_now_refuses_pending_rds_modifications():
    sm = _sm_client()
    rds = MagicMock()
    rds.describe_db_instances.return_value = {
        "DBInstances": [{"PendingModifiedValues": {"DBInstanceClass": "db.r6g.large"}}]
    }
    adapter = AwsSecretRotationAdapter(client=sm, rds_client=rds)
    env = {"DB_MASTER_SECRET_ARN": ARN, "DB_INSTANCE_IDENTIFIER": "synthetic-db"}
    with patch.dict(os.environ, env, clear=True), pytest.raises(SecretRotationAdapterError) as exc:
        adapter.rotate_now("database", 7)
    assert exc.value.code == "rds_pending_modifications"
    sm.rotate_secret.assert_not_called()
    rds.modify_db_instance.assert_not_called()


def test_database_rotate_now_uses_secrets_manager_and_detects_fast_promotion():
    sm = _sm_client()
    sm.describe_secret.side_effect = [
        {
            "RotationEnabled": True,
            "RotationRules": {"AutomaticallyAfterDays": 7},
            "VersionIdsToStages": {"v1": ["AWSCURRENT"]},
        },
        {
            "RotationEnabled": True,
            "RotationRules": {"AutomaticallyAfterDays": 7},
            "VersionIdsToStages": {"v2": ["AWSCURRENT"]},
        },
    ]
    sm.rotate_secret.return_value = {}
    rds = MagicMock()
    rds.describe_db_instances.return_value = {"DBInstances": [{"PendingModifiedValues": {}}]}
    adapter = AwsSecretRotationAdapter(client=sm, rds_client=rds)
    env = {"DB_MASTER_SECRET_ARN": ARN, "DB_INSTANCE_IDENTIFIER": "synthetic-db"}
    with patch.dict(os.environ, env, clear=True):
        obs = adapter.rotate_now("database", 7)
    sm.rotate_secret.assert_called_once_with(
        SecretId=ARN,
        RotateImmediately=True,
        RotationRules={"AutomaticallyAfterDays": 7},
    )
    rds.modify_db_instance.assert_not_called()
    assert obs.requested_version_id == "v2"
    assert obs.current_version_id == "v2"


def test_adapter_factory_refuses_unsupported_backend():
    with override_settings(CLOUD_PROVIDER="onprem"), pytest.raises(CloudProviderNotImplementedError):
        get_secret_rotation_adapter()


def test_adapter_factory_returns_aws_adapter_on_aws_backend():
    with override_settings(CLOUD_PROVIDER="aws"):
        assert isinstance(get_secret_rotation_adapter(), AwsSecretRotationAdapter)


def test_update_schedule_raises_uncertain_when_post_update_observe_fails():
    sm = MagicMock()
    sm.rotate_secret.return_value = {}
    sm.describe_secret.side_effect = ClientError(
        {"Error": {"Code": "InternalServiceError", "Message": "transient"}},
        "DescribeSecret",
    )
    adapter = AwsSecretRotationAdapter(client=sm)
    env = {"COGNITO_CLIENT_SECRET_ARN": ARN, "COGNITO_ROTATION_LAMBDA_ARN": LAMBDA}
    with patch.dict(os.environ, env, clear=True), pytest.raises(RotationOutcomeUncertainError):
        adapter.update_schedule("cognito", 30)


def test_rotate_now_raises_uncertain_with_requested_version_id():
    sm = MagicMock()
    sm.rotate_secret.return_value = {"VersionId": "v2"}
    sm.describe_secret.side_effect = ClientError(
        {"Error": {"Code": "InternalServiceError", "Message": "transient"}},
        "DescribeSecret",
    )
    adapter = AwsSecretRotationAdapter(client=sm)
    env = {"COGNITO_CLIENT_SECRET_ARN": ARN, "COGNITO_ROTATION_LAMBDA_ARN": LAMBDA}
    with patch.dict(os.environ, env, clear=True), pytest.raises(RotationOutcomeUncertainError) as exc:
        adapter.rotate_now("cognito", 30)
    assert exc.value.requested_version_id == "v2"


def test_missing_binding_raises_safe_error():
    adapter = AwsSecretRotationAdapter(client=_sm_client())
    with patch.dict(os.environ, {}, clear=True), pytest.raises(SecretRotationAdapterError) as exc:
        adapter.update_schedule("cognito", 30)
    assert exc.value.code == "rotation_binding_missing"


def test_provider_error_suppresses_raw_details():
    sm = _sm_client()
    sm.rotate_secret.side_effect = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "secret-detail"}},
        "RotateSecret",
    )
    adapter = AwsSecretRotationAdapter(client=sm)
    env = {"COGNITO_CLIENT_SECRET_ARN": ARN, "COGNITO_ROTATION_LAMBDA_ARN": LAMBDA}
    with patch.dict(os.environ, env, clear=True), pytest.raises(SecretRotationAdapterError) as exc:
        adapter.rotate_now("cognito", 30)
    assert exc.value.code == "rotation_provider_error"
    assert "secret-detail" not in str(exc.value)


def test_mutation_timeout_raises_uncertain_outcome():
    from botocore.exceptions import ReadTimeoutError

    sm = _sm_client()
    sm.rotate_secret.side_effect = ReadTimeoutError(endpoint_url="https://example.invalid")
    adapter = AwsSecretRotationAdapter(client=sm)
    env = {"COGNITO_CLIENT_SECRET_ARN": ARN, "COGNITO_ROTATION_LAMBDA_ARN": LAMBDA}
    with patch.dict(os.environ, env, clear=True), pytest.raises(RotationOutcomeUncertainError):
        adapter.update_schedule("cognito", 30)
    with patch.dict(os.environ, env, clear=True), pytest.raises(RotationOutcomeUncertainError):
        adapter.rotate_now("cognito", 30)


def test_ambiguous_client_error_on_mutation_raises_uncertain_outcome():
    sm = _sm_client()
    sm.rotate_secret.side_effect = ClientError(
        {"Error": {"Code": "InternalServiceError", "Message": "transient"}},
        "RotateSecret",
    )
    adapter = AwsSecretRotationAdapter(client=sm)
    env = {"COGNITO_CLIENT_SECRET_ARN": ARN, "COGNITO_ROTATION_LAMBDA_ARN": LAMBDA}
    with patch.dict(os.environ, env, clear=True), pytest.raises(RotationOutcomeUncertainError):
        adapter.rotate_now("cognito", 30)
