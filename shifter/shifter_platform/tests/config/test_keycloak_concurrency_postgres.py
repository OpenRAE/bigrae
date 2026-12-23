"""Concurrent first Keycloak logins against real PostgreSQL constraints."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection

from config import keycloak, keycloak_verification
from shared.verified_identity import VerifiedIdentity

ISSUER = "https://id.example.test/realms/bigrae"
SUBJECT = "2f0d3f5e-6f43-4df4-8f0f-0c9f2a5c1a10"

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]


@pytest.mark.parametrize("same_subject", [True, False])
def test_concurrent_first_logins_create_one_account(same_subject):
    subjects = [SUBJECT if same_subject else str(uuid.uuid4()) for _ in range(6)]
    start = threading.Barrier(len(subjects))

    def bind(subject):
        close_old_connections()
        try:
            identity = VerifiedIdentity(ISSUER, subject, "person@example.test", True)
            start.wait(timeout=30)
            return keycloak.KeycloakBackend()._resolve_or_create(identity).pk
        except keycloak_verification.KeycloakDenied:
            return None
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=len(subjects)) as executor:
        results = list(executor.map(bind, subjects))
    created = {item for item in results if item is not None}
    assert len(created) == 1
    # Another subject with the same address is refused; the same subject always signs in.
    assert results.count(None) == (0 if same_subject else len(subjects) - 1)
    assert get_user_model().objects.filter(email="person@example.test").count() == 1
