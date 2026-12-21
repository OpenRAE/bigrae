"""API tests for the secret rotation administration endpoints (#3032)."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from rest_framework import serializers
from rest_framework.test import APIClient

from cms.services.secret_rotation import (
    SecretRotationAdminError,
    SecretRotationTargetStatus,
)
from config.api_secret_rotation import RotationIntervalField

pytestmark = pytest.mark.django_db

User = get_user_model()
_BASE_URL = "/api/v1/administer/secret-rotation/"
_TARGET_URL = f"{_BASE_URL}database/"
_RESET_URL = f"{_TARGET_URL}reset/"
_ROTATE_URL = f"{_TARGET_URL}rotate/"
_RECONCILE_URL = f"{_TARGET_URL}reconcile/"
_SERVICE = "config.api_secret_rotation"


def _status(**overrides: object) -> SecretRotationTargetStatus:
    """Build a synthetic target status payload."""
    base: dict[str, object] = {
        "target": "database",
        "baseline": 7,
        "override": 14,
        "effective": 14,
        "effective_source": "runtime",
        "revision": 2,
        "pending_operation": "",
        "pending_version_id": "",
        "last_rotated_at": "2026-12-01T00:00:00+00:00",
        "last_rotation_status": "succeeded",
        "last_rotation_error_code": "",
    }
    base.update(overrides)
    return SecretRotationTargetStatus(**base)  # type: ignore[arg-type]


@pytest.fixture
def auth_client() -> APIClient:
    """Return a session-authenticated APIClient."""
    user = User.objects.create_superuser(username="sr-api-admin", email="sr-api-admin@example.com", password="pw")
    client = APIClient()
    client.force_login(user)
    return client


def test_rotation_interval_field_validates_strictly() -> None:
    """Accept integers 1..365 and 'never'; reject booleans, strings, and out-of-range values."""
    field = RotationIntervalField()
    assert field.to_internal_value("never") == "never"
    assert field.to_internal_value(30) == 30
    assert field.to_representation("never") == "never"
    assert field.to_representation(7) == 7
    for bad in (True, False, "7", 0, 366, None):
        with pytest.raises(serializers.ValidationError):
            field.to_internal_value(bad)


def test_get_settings_returns_targets_and_maps_errors(auth_client: APIClient) -> None:
    """GET returns serialized targets on success and maps admin errors to HTTP statuses."""
    with patch(f"{_SERVICE}.get_secret_rotation_settings", return_value=[_status()]):
        response = auth_client.get(_BASE_URL)
    assert response.status_code == 200
    assert response.json()["targets"][0]["target"] == "database"
    assert response.json()["targets"][0]["effective"] == 14

    err = SecretRotationAdminError(SecretRotationAdminError.Kind.FORBIDDEN, "Not allowed")
    with patch(f"{_SERVICE}.get_secret_rotation_settings", side_effect=err):
        denied = auth_client.get(_BASE_URL)
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "forbidden"


def test_put_update_validates_and_dispatches(auth_client: APIClient) -> None:
    """PUT updates a target interval and maps conflict errors to 409."""
    body = {"expected_revision": 2, "interval": "never"}
    with patch(f"{_SERVICE}.update_secret_rotation_interval", return_value=_status(effective="never")) as mock_update:
        ok = auth_client.put(_TARGET_URL, body, format="json")
    assert ok.status_code == 200
    assert ok.json()["effective"] == "never"
    mock_update.assert_called_once()

    err = SecretRotationAdminError(SecretRotationAdminError.Kind.REVISION_CONFLICT, "Stale revision")
    with patch(f"{_SERVICE}.update_secret_rotation_interval", side_effect=err):
        conflict = auth_client.put(_TARGET_URL, body, format="json")
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "revision_conflict"


def test_post_reset_rotate_and_reconcile(auth_client: APIClient) -> None:
    """POST reset, rotate, and reconcile dispatch to the service and map errors cleanly."""
    with patch(f"{_SERVICE}.reset_secret_rotation_interval", return_value=_status(override=None, effective=7)):
        reset_ok = auth_client.post(_RESET_URL, {"expected_revision": 2}, format="json")
    assert reset_ok.status_code == 200
    assert reset_ok.json()["override"] is None

    err_pending = SecretRotationAdminError(SecretRotationAdminError.Kind.ROTATION_PENDING, "Already rotating")
    with patch(f"{_SERVICE}.reset_secret_rotation_interval", side_effect=err_pending):
        reset_conflict = auth_client.post(_RESET_URL, {"expected_revision": 2}, format="json")
    assert reset_conflict.status_code == 409

    with patch(f"{_SERVICE}.trigger_immediate_rotation", return_value=_status(last_rotation_status="pending")):
        rotate_ok = auth_client.post(_ROTATE_URL, {}, format="json")
    assert rotate_ok.status_code == 200
    assert rotate_ok.json()["last_rotation_status"] == "pending"

    err_unsupported = SecretRotationAdminError(SecretRotationAdminError.Kind.UNSUPPORTED_BACKEND, "Unsupported")
    with patch(f"{_SERVICE}.trigger_immediate_rotation", side_effect=err_unsupported):
        rotate_err = auth_client.post(_ROTATE_URL, {}, format="json")
    assert rotate_err.status_code == 501

    with patch(f"{_SERVICE}.reconcile_secret_rotation_baseline", return_value=_status()):
        reconcile_ok = auth_client.post(_RECONCILE_URL, {}, format="json")
    assert reconcile_ok.status_code == 200

    err_provider = SecretRotationAdminError(SecretRotationAdminError.Kind.PROVIDER_ERROR, "Provider down")
    with patch(f"{_SERVICE}.reconcile_secret_rotation_baseline", side_effect=err_provider):
        reconcile_err = auth_client.post(_RECONCILE_URL, {}, format="json")
    assert reconcile_err.status_code == 502
