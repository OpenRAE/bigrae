"""Tests for GCP secret rotation adapter, executor, Pub/Sub consumer, and SDK types (#3066)."""

from __future__ import annotations

import ast
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from cryptography.fernet import Fernet
from django.test import override_settings
from google.cloud.secretmanager_v1.types import Rotation, Secret, SecretVersion
from google.protobuf import duration_pb2, timestamp_pb2

from shared.cloud import get_secret_rotation_adapter
from shared.cloud.gcp.secret_rotation import GcpSecretRotationAdapter
from shared.cloud.secret_rotation import RotationOutcomeUncertainError, SecretRotationAdapterError
from shared.cloud.secret_rotation_executor import (
    FIELD_ENCRYPTION_KEY_FALLBACKS_MAX,
    SECRET_KEY_FALLBACKS_MAX,
    RotationExecutorError,
    parse_rotation_notification,
    retire_django_fallbacks,
    retire_field_encryption_fallbacks,
    retire_openfga_previous_keys,
    rotate_django_payload,
    rotate_field_encryption_payload,
    rotate_hex_key,
    rotate_openfga_preshared_keys,
    rotate_sql_password,
)

APP_SECRET = "projects/synthetic-proj/secrets/shifter-dev-app"
FIELD_SECRET = "projects/synthetic-proj/secrets/shifter-dev-field-encryption"
GUAC_SECRET = "projects/synthetic-proj/secrets/shifter-dev-guacamole-json-auth"
OPENFGA_RUNTIME_SECRET = "projects/synthetic-proj/secrets/shifter-dev-openfga-runtime"
OPENFGA_ADMIN_SECRET = "projects/synthetic-proj/secrets/shifter-dev-openfga-admin"
SUBSCRIPTION = "projects/synthetic-proj/subscriptions/shifter-dev-secret-rotation-worker"
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def _sdk_secret(days: int | None, *, name: str = APP_SECRET) -> Secret:
    """Build a real Google Secret Manager SDK ``Secret`` message (core-F7)."""
    if days is None:
        return Secret(name=name)
    return Secret(
        name=name,
        rotation=Rotation(
            rotation_period=duration_pb2.Duration(seconds=days * 86400),
        ),
    )


def _sdk_version(
    num: str, *, secret_name: str = APP_SECRET, state: SecretVersion.State = SecretVersion.State.ENABLED
) -> SecretVersion:
    ts = timestamp_pb2.Timestamp()
    ts.FromDatetime(NOW)
    return SecretVersion(
        name=f"{secret_name}/versions/{num}",
        state=state,
        create_time=ts,
    )


def test_shared_secret_rotation_modules_have_no_toplevel_boto3_import():
    for rel_path in (
        "shared/cloud/secret_rotation.py",
        "shared/cloud/gcp/secret_rotation.py",
        "shared/cloud/secret_rotation_executor.py",
    ):
        tree = ast.parse(Path(rel_path).read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Import):
                assert all(not alias.name.startswith(("boto3", "botocore")) for alias in node.names), rel_path
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("boto3", "botocore")), rel_path


def test_adapter_factory_returns_gcp_adapter_on_gcp_backend():
    with override_settings(CLOUD_PROVIDER="gcp"):
        assert isinstance(get_secret_rotation_adapter(), GcpSecretRotationAdapter)


def test_gcp_capabilities_match_approved_policy():
    adapter = GcpSecretRotationAdapter(client=MagicMock())
    assert adapter.capability_for("django").status == "supported"
    assert adapter.capability_for("field-encryption").status == "supported"
    assert adapter.capability_for("guacamole-json-auth").status == "supported"
    assert adapter.capability_for("guacamole-db").status == "supported"
    assert adapter.capability_for("openfga-preshared").status == "supported"
    assert adapter.capability_for("redis").status == "unsupported"
    assert adapter.capability_for("dc-domain-password").status == "unsupported"
    assert adapter.capability_for("database").status == "not_applicable"
    assert adapter.capability_for("cognito").status == "not_applicable"


def test_gcp_observe_decodes_real_sdk_timedelta_and_reads_metadata_only():
    sm = MagicMock()
    secret_msg = _sdk_secret(30)
    # Confirm the real SDK represents 30 days as timedelta(days=30, seconds=0).
    assert isinstance(secret_msg.rotation.rotation_period, timedelta)
    assert secret_msg.rotation.rotation_period.seconds == 0
    sm.get_secret.return_value = secret_msg
    sm.list_secret_versions.return_value = [
        _sdk_version("3", state=SecretVersion.State.ENABLED),
        _sdk_version("2", state=SecretVersion.State.DISABLED),
    ]
    adapter = GcpSecretRotationAdapter(client=sm, now_fn=lambda: NOW)
    with patch.dict(os.environ, {"APP_SECRET_ID": APP_SECRET}, clear=True):
        obs = adapter.observe("django")
    assert obs.rotation_enabled is True
    assert obs.interval_days == 30
    assert obs.current_version_id == "3"
    sm.access_secret_version.assert_not_called()


def test_django_and_field_encryption_use_independent_secrets():
    sm = MagicMock()
    sm.get_secret.side_effect = [_sdk_secret(30, name=APP_SECRET), _sdk_secret(90, name=FIELD_SECRET)]
    sm.list_secret_versions.side_effect = [
        [_sdk_version("1", secret_name=APP_SECRET)],
        [_sdk_version("2", secret_name=FIELD_SECRET)],
    ]
    adapter = GcpSecretRotationAdapter(client=sm, now_fn=lambda: NOW)
    env = {"APP_SECRET_ID": APP_SECRET, "FIELD_ENCRYPTION_SECRET_ID": FIELD_SECRET}
    with patch.dict(os.environ, env, clear=True):
        django_obs = adapter.update_schedule("django", 30)
        field_obs = adapter.update_schedule("field-encryption", 90)
    assert django_obs.interval_days == 30
    assert field_obs.interval_days == 90
    first_secret = sm.update_secret.call_args_list[0].kwargs["request"]["secret"]["name"]
    second_secret = sm.update_secret.call_args_list[1].kwargs["request"]["secret"]["name"]
    assert first_secret == APP_SECRET
    assert second_secret == FIELD_SECRET


def test_gcp_update_schedule_never_clears_rotation_block():
    sm = MagicMock()
    sm.get_secret.return_value = _sdk_secret(None, name=GUAC_SECRET)
    sm.list_secret_versions.return_value = [_sdk_version("1", secret_name=GUAC_SECRET)]
    adapter = GcpSecretRotationAdapter(client=sm, now_fn=lambda: NOW)
    with patch.dict(os.environ, {"GUACAMOLE_SECRET_ID": GUAC_SECRET}, clear=True):
        obs = adapter.update_schedule("guacamole-json-auth", "never")
    call_kwargs = sm.update_secret.call_args.kwargs["request"]
    assert call_kwargs["secret"] == {"name": GUAC_SECRET}
    assert call_kwargs["update_mask"] == {"paths": ["rotation"]}
    assert obs.rotation_enabled is False


def test_gcp_update_schedule_refuses_unsupported_target_without_api_call():
    sm = MagicMock()
    adapter = GcpSecretRotationAdapter(client=sm)
    with pytest.raises(SecretRotationAdapterError) as exc:
        adapter.update_schedule("redis", 30)
    assert exc.value.code == "rotation_target_unsupported"
    sm.update_secret.assert_not_called()


def test_gcp_provider_error_suppresses_raw_details():
    sm = MagicMock()
    sm.get_secret.side_effect = RuntimeError("sensitive-project-detail")
    adapter = GcpSecretRotationAdapter(client=sm)
    with (
        patch.dict(os.environ, {"APP_SECRET_ID": APP_SECRET}, clear=True),
        pytest.raises(SecretRotationAdapterError) as exc,
    ):
        adapter.observe("django")
    assert exc.value.code == "rotation_provider_error"
    assert "sensitive-project-detail" not in str(exc.value)


def test_gcp_transient_update_error_raises_uncertain():
    from google.api_core import exceptions as api_exceptions

    sm = MagicMock()
    sm.update_secret.side_effect = api_exceptions.ServiceUnavailable("transient")
    adapter = GcpSecretRotationAdapter(client=sm, now_fn=lambda: NOW)
    with (
        patch.dict(os.environ, {"APP_SECRET_ID": APP_SECRET}, clear=True),
        pytest.raises(RotationOutcomeUncertainError),
    ):
        adapter.update_schedule("django", 30)


def test_gcp_production_default_executor_rotates_and_preserves_never():
    sm = MagicMock()
    initial_payload = json.dumps({"django_secret_key": "old-signing-key", "field_encryption_key": "keep"})
    sm.access_secret_version.return_value = SimpleNamespace(
        payload=SimpleNamespace(data=initial_payload.encode("utf-8"))
    )
    sm.add_secret_version.return_value = _sdk_version("4")
    sm.get_secret.return_value = _sdk_secret(None)
    sm.list_secret_versions.return_value = [_sdk_version("4")]

    # No custom mock executor injected — exercises the real production _default_execute path!
    adapter = GcpSecretRotationAdapter(client=sm, now_fn=lambda: NOW)
    with patch.dict(os.environ, {"APP_SECRET_ID": APP_SECRET}, clear=True):
        obs = adapter.rotate_now("django", "never")
    assert obs.current_version_id == "4"
    assert obs.rotation_enabled is False
    published = json.loads(sm.add_secret_version.call_args.kwargs["request"]["payload"]["data"].decode("utf-8"))
    assert published["django_secret_key"] != "old-signing-key"
    assert published["django_secret_key_fallbacks"] == ["old-signing-key"]
    assert published["field_encryption_key"] == "keep"


def test_gcp_retire_superseded_keys_is_idempotent_for_django_and_openfga():
    from installation.openfga_bundles import validate_policy_bundles

    sm = MagicMock()
    sm.access_secret_version.side_effect = [
        SimpleNamespace(
            payload=SimpleNamespace(
                data=json.dumps({"django_secret_key": "active", "django_secret_key_fallbacks": ["old"]}).encode("utf-8")
            )
        ),
        SimpleNamespace(
            payload=SimpleNamespace(
                data=json.dumps({"django_secret_key": "active", "django_secret_key_fallbacks": []}).encode("utf-8")
            )
        ),
    ]
    sm.add_secret_version.return_value = _sdk_version("5")
    adapter = GcpSecretRotationAdapter(client=sm, now_fn=lambda: NOW)
    with patch.dict(os.environ, {"APP_SECRET_ID": APP_SECRET}, clear=True):
        assert adapter.retire_superseded_keys("django") == "5"
        # Second pass is a no-op because fallbacks are already empty (core-F9).
        assert adapter.retire_superseded_keys("django") is None
    assert sm.add_secret_version.call_count == 1

    # Native OpenFGA bundle rotation + retirement passes validate_policy_bundles (core-F7).
    rt_bundle = {
        "server-preshared-keys": "r" * 40,
        "api-token": "r" * 40,
        "tls.crt": "cert-rt",
        "tls.key": "key-rt",
    }
    ad_bundle = {
        "server-preshared-keys": "a" * 40,
        "api-token": "a" * 40,
        "tls.crt": "cert-ad",
        "tls.key": "key-ad",
    }
    ca_bundle = {"ca.crt": "ca-cert"}
    sm2 = MagicMock()
    sm2.access_secret_version.side_effect = [
        SimpleNamespace(payload=SimpleNamespace(data=json.dumps(rt_bundle).encode("utf-8"))),
        SimpleNamespace(payload=SimpleNamespace(data=json.dumps(ad_bundle).encode("utf-8"))),
    ]
    sm2.add_secret_version.return_value = _sdk_version("2", secret_name=OPENFGA_RUNTIME_SECRET)
    sm2.get_secret.return_value = _sdk_secret(30, name=OPENFGA_RUNTIME_SECRET)
    sm2.list_secret_versions.return_value = [_sdk_version("2", secret_name=OPENFGA_RUNTIME_SECRET)]
    adapter2 = GcpSecretRotationAdapter(client=sm2, now_fn=lambda: NOW)
    env = {"OPENFGA_RUNTIME_SECRET_ID": OPENFGA_RUNTIME_SECRET, "OPENFGA_ADMIN_SECRET_ID": OPENFGA_ADMIN_SECRET}
    with patch.dict(os.environ, env, clear=True):
        adapter2.rotate_now("openfga-preshared", 30)
    new_rt = json.loads(sm2.add_secret_version.call_args_list[0].kwargs["request"]["payload"]["data"].decode("utf-8"))
    new_ad = json.loads(sm2.add_secret_version.call_args_list[1].kwargs["request"]["payload"]["data"].decode("utf-8"))
    validate_policy_bundles(new_rt, new_ad, ca_bundle)
    assert len(new_rt["server-preshared-keys"].split(",")) == 2
    assert new_rt["api-token"] == new_rt["server-preshared-keys"].split(",")[0]


def test_gcp_pull_rotation_notifications_filters_and_maps_targets():
    sub = MagicMock()
    sub.pull.return_value = SimpleNamespace(
        received_messages=[
            SimpleNamespace(
                ack_id="ack-1",
                message=SimpleNamespace(
                    message_id="msg-1",
                    attributes={"eventType": "SECRET_ROTATE", "secretId": APP_SECRET},
                ),
            ),
            SimpleNamespace(
                ack_id="ack-2",
                message=SimpleNamespace(
                    message_id="msg-2",
                    attributes={"eventType": "SECRET_VERSION_ADD", "secretId": APP_SECRET},
                ),
            ),
        ]
    )
    adapter = GcpSecretRotationAdapter(client=MagicMock(), subscriber_client=sub)
    env = {
        "GCP_PROJECT_ID": "synthetic-proj",
        "APP_SECRET_ID": APP_SECRET,
        "SECRET_ROTATION_SUBSCRIPTION_ID": SUBSCRIPTION,
    }
    with patch.dict(os.environ, env, clear=True):
        items = adapter.pull_rotation_notifications()
        adapter.acknowledge_notifications(["ack-1", "ack-2"])
    assert items == [("ack-1", "msg-1", "django"), ("ack-2", "msg-2", None)]
    sub.acknowledge.assert_called_once_with(request={"subscription": SUBSCRIPTION, "ack_ids": ["ack-1", "ack-2"]})


def test_rotate_django_and_retire_helpers():
    field_key = Fernet.generate_key().decode("ascii")
    payload = json.dumps(
        {
            "django_secret_key": "old-current",
            "django_secret_key_fallbacks": [f"f{i}" for i in range(SECRET_KEY_FALLBACKS_MAX + 2)],
            "field_encryption_key": field_key,
        }
    )
    rotated = json.loads(rotate_django_payload(payload, new_key="new-key"))
    assert rotated["django_secret_key"] == "new-key"
    assert rotated["django_secret_key_fallbacks"][0] == "old-current"
    assert len(rotated["django_secret_key_fallbacks"]) == SECRET_KEY_FALLBACKS_MAX
    assert rotated["field_encryption_key"] == field_key

    retired = json.loads(retire_django_fallbacks(json.dumps(rotated)))
    assert retired["django_secret_key_fallbacks"] == []


def test_rotate_field_encryption_payload_fails_closed_at_capacity_and_retires():
    old_key = Fernet.generate_key().decode("ascii")
    new_key = Fernet.generate_key().decode("ascii")
    payload = json.dumps(
        {
            "field_encryption_key": old_key,
            "field_encryption_key_fallbacks": [Fernet.generate_key().decode("ascii")],
        }
    )
    rotated = json.loads(rotate_field_encryption_payload(payload, new_key=new_key))
    assert rotated["field_encryption_key"] == new_key
    assert rotated["field_encryption_key_fallbacks"][0] == old_key

    # Full fallback ring refuses silent key drop.
    full_payload = json.dumps(
        {
            "field_encryption_key": old_key,
            "field_encryption_key_fallbacks": [
                Fernet.generate_key().decode("ascii") for _ in range(FIELD_ENCRYPTION_KEY_FALLBACKS_MAX)
            ],
        }
    )
    with pytest.raises(RotationExecutorError, match="maximum capacity"):
        rotate_field_encryption_payload(full_payload, new_key=new_key)

    retired = json.loads(retire_field_encryption_fallbacks(json.dumps(rotated)))
    assert retired["field_encryption_key_fallbacks"] == []


def test_rotate_hex_sql_and_openfga_helpers():
    hex_key = rotate_hex_key()
    assert len(hex_key) == 64
    int(hex_key, 16)

    password = rotate_sql_password()
    assert len(password) >= 32
    assert any(ch.isupper() for ch in password)
    assert any(ch.islower() for ch in password)
    assert any(ch.isdigit() for ch in password)

    keys = rotate_openfga_preshared_keys(["old-1", "old-2"], new_key="new-key")
    assert keys == ["new-key", "old-1"]
    assert retire_openfga_previous_keys(keys) == ["new-key"]


def test_parse_rotation_notification_filters_and_validates():
    allowed = frozenset({APP_SECRET})
    assert (
        parse_rotation_notification(
            {"eventType": "SECRET_VERSION_ADD", "secretId": APP_SECRET},
            expected_project="synthetic-proj",
            allowed_secret_ids=allowed,
        )
        is None
    )
    note = parse_rotation_notification(
        {"eventType": "SECRET_ROTATE", "secretId": APP_SECRET},
        expected_project="synthetic-proj",
        allowed_secret_ids=allowed,
    )
    assert note is not None
    assert note.secret_id == APP_SECRET
    with pytest.raises(RotationExecutorError):
        parse_rotation_notification(
            {"eventType": "SECRET_ROTATE", "secretId": "projects/other-proj/secrets/x"},
            expected_project="synthetic-proj",
            allowed_secret_ids=allowed,
        )


def test_gcp_timestamp_and_period_decoders():
    from shared.cloud.gcp.secret_rotation import _interval_days_from_period, _iso_from_timestamp, _period_to_seconds

    assert _iso_from_timestamp(None) is None
    assert _iso_from_timestamp(datetime(2026, 12, 1, 0, 0)).startswith("2026-12-01T00:00:00")
    assert _iso_from_timestamp(SimpleNamespace(seconds=1764547200)).startswith("2025-12-01")

    assert _period_to_seconds("2592000s") == 2592000
    assert _period_to_seconds("bad-s") is None
    assert _period_to_seconds(SimpleNamespace(seconds=86400)) == 86400
    assert _interval_days_from_period(SimpleNamespace(rotation_period="2592000s")) == 30
    assert _interval_days_from_period(SimpleNamespace(rotation_period="3600s")) is None


def test_gcp_default_execute_and_retire_for_all_supported_targets():
    old_fernet = Fernet.generate_key().decode("ascii")
    field_secret = "projects/synthetic-proj/secrets/shifter-field-encryption"
    guac_secret = "projects/synthetic-proj/secrets/shifter-guac"
    guac_db_secret = "projects/synthetic-proj/secrets/shifter-guac-db"
    payloads = {
        APP_SECRET: json.dumps(
            {
                "django_secret_key": "old-django-key",
                "django_secret_key_fallbacks": ["older-key"],
                "field_encryption_key": old_fernet,
            }
        ),
        field_secret: json.dumps(
            {
                "field_encryption_key": old_fernet,
                "field_encryption_key_fallbacks": [Fernet.generate_key().decode("ascii")],
            }
        ),
        guac_secret: "a" * 64,
        guac_db_secret: json.dumps({"username": "guacamole", "password": "old-guac-db-password"}),
    }

    sm = MagicMock()
    sm.get_secret.return_value = SimpleNamespace(rotation=SimpleNamespace(rotation_period=timedelta(days=30)))
    sm.list_secret_versions.return_value = [
        SimpleNamespace(name=f"{APP_SECRET}/versions/3", state=SimpleNamespace(name="ENABLED"), create_time=None)
    ]
    sm.access_secret_version.side_effect = lambda *, request: SimpleNamespace(
        payload=SimpleNamespace(data=payloads[request["name"].rsplit("/versions/", 1)[0]].encode("utf-8"))
    )
    sm.add_secret_version.side_effect = lambda *, request: SimpleNamespace(name=f"{request['parent']}/versions/4")

    sql_calls: list[tuple[str, str]] = []
    refreshes: list[tuple[str, str]] = []
    adapter = GcpSecretRotationAdapter(
        client=sm,
        sql_password_updater=lambda target, pwd: sql_calls.append((target, pwd)),
        consumer_refresher=lambda target, ver: refreshes.append((target, ver)),
    )
    env = {
        "APP_SECRET_ID": APP_SECRET,
        "FIELD_ENCRYPTION_SECRET_ID": field_secret,
        "GUACAMOLE_SECRET_ID": guac_secret,
        "GUACAMOLE_DB_SECRET_ID": guac_db_secret,
    }
    with patch.dict(os.environ, env, clear=True):
        assert adapter.rotate_now("django", 30).requested_version_id == "4"
        assert adapter.rotate_now("field-encryption", 90).requested_version_id == "4"
        assert adapter.rotate_now("guacamole-json-auth", 30).requested_version_id == "4"
        assert adapter.rotate_now("guacamole-db", 30).requested_version_id == "4"
        assert adapter.retire_superseded_keys("django") == "4"
        assert adapter.retire_superseded_keys("field-encryption") == "4"
        assert adapter.retire_superseded_keys("guacamole-json-auth") is None

    assert len(sql_calls) == 1 and sql_calls[0][0] == "guacamole"
    assert len(refreshes) == 4
