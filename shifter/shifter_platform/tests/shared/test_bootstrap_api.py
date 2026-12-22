"""Tests for the SPA session bootstrap endpoint (#1300)."""

from __future__ import annotations

import pytest
from rest_framework.test import APIClient

from tests.factories import UserFactory

pytestmark = pytest.mark.django_db

BOOTSTRAP_URL = "/api/v1/bootstrap/"
DENIED_POLICY = {
    "can_administer_accounts": False,
    "can_administer_platform": False,
    "can_read_audit": False,
    "can_read_usage": False,
    "can_inspect_operations": False,
    "can_manage_lease_policy": False,
    "can_manage_secret_rotation": False,
    "can_manage_adapters": False,
}


@pytest.fixture(autouse=True)
def _policy_decisions(monkeypatch):
    """Keep endpoint tests independent of a released OpenFGA process."""
    monkeypatch.setattr("config.api_bootstrap._policy_permissions", lambda _request: DENIED_POLICY)


@pytest.fixture
def staff_user(db):
    return UserFactory(username="alice", is_staff=True)


def test_anonymous_is_401():
    assert APIClient().get(BOOTSTRAP_URL).status_code == 401


def test_authenticated_returns_principal(staff_user):
    client = APIClient()
    client.force_authenticate(user=staff_user)
    body = client.get(BOOTSTRAP_URL).json()

    principal = body["principal"]
    assert principal["id"] == staff_user.id
    assert principal["username"] == "alice"
    assert principal["is_authenticated"] is True
    assert principal["is_staff"] is True
    assert principal["is_superuser"] is False


def test_bootstrap_has_no_rollout_feature_flags(staff_user):
    client = APIClient()
    client.force_authenticate(user=staff_user)
    body = client.get(BOOTSTRAP_URL).json()
    assert "feature_flags" not in body


def test_user_admin_capabilities_false_without_model_permissions(staff_user):
    # A staff user without the auth model permissions gets no advisory admin caps.
    client = APIClient()
    client.force_authenticate(user=staff_user)
    permissions = client.get(BOOTSTRAP_URL).json()["permissions"]
    assert permissions["can_view_users"] is False
    assert permissions["can_change_users"] is False
    assert permissions["can_delete_users"] is False
    assert permissions["can_manage_secret_rotation"] is False
    assert permissions["can_manage_adapters"] is False


def test_administer_flags_are_returned_from_policy_decisions_without_staff(staff_user, monkeypatch):
    staff_user.is_staff = False
    staff_user.save(update_fields=["is_staff"])
    monkeypatch.setattr(
        "config.api_bootstrap._policy_permissions",
        lambda _request: {
            **DENIED_POLICY,
            "can_administer_accounts": True,
            "can_manage_secret_rotation": True,
            "can_manage_adapters": True,
        },
    )
    client = APIClient()
    client.force_authenticate(user=staff_user)
    permissions = client.get(BOOTSTRAP_URL).json()["permissions"]
    assert permissions["can_administer_accounts"] is True
    assert permissions["can_manage_secret_rotation"] is True
    assert permissions["can_manage_adapters"] is True


def test_user_admin_capabilities_reflect_model_permissions(django_user_model):
    # A superuser implicitly holds every model permission, so all caps are True.
    superuser = UserFactory(username="root", email="root@example.com", password="pw", is_staff=True, is_superuser=True)
    client = APIClient()
    client.force_authenticate(user=superuser)
    permissions = client.get(BOOTSTRAP_URL).json()["permissions"]
    assert permissions["can_view_users"] is True
    assert permissions["can_change_users"] is True
    assert permissions["can_delete_users"] is True


def test_modes_default_operator_for_non_participant(staff_user):
    client = APIClient()
    client.force_authenticate(user=staff_user)
    modes = client.get(BOOTSTRAP_URL).json()["modes"]
    # A staff user who is not a CTF-participant-only account is operator-eligible
    # and defaults to operator mode. Mode is advisory UX, not authorization.
    assert modes["operator"] is True
    assert modes["participant"] is False
    assert modes["default"] == "operator"


def test_permissions_include_advisory_ctf_flags(staff_user):
    client = APIClient()
    client.force_authenticate(user=staff_user)
    permissions = client.get(BOOTSTRAP_URL).json()["permissions"]
    assert permissions["is_ctf_organizer"] is False
    assert permissions["is_ctf_participant"] is False


def test_modes_participant_for_ctf_participant_only(staff_user, monkeypatch):
    # Exercise the participant/true side: a CTF-participant-only account is
    # participant-eligible, not operator-eligible, and defaults to participant.
    monkeypatch.setattr("config.api_bootstrap.is_ctf_participant", lambda _u: True)
    monkeypatch.setattr("config.api_bootstrap.is_ctf_participant_only", lambda _u: True)
    client = APIClient()
    client.force_authenticate(user=staff_user)
    body = client.get(BOOTSTRAP_URL).json()
    assert body["modes"] == {"participant": True, "operator": False, "default": "participant"}
    assert body["permissions"]["is_ctf_participant"] is True


def test_permissions_ctf_organizer_true(staff_user, monkeypatch):
    monkeypatch.setattr("config.api_bootstrap.is_ctf_organizer", lambda _u: True)
    client = APIClient()
    client.force_authenticate(user=staff_user)
    body = client.get(BOOTSTRAP_URL).json()
    assert body["permissions"]["is_ctf_organizer"] is True
