"""A preparation worker endpoint accepts only its scoped attempt credential."""

from uuid import uuid4

import pytest
from rest_framework.test import APIClient

from engine.models import PreparationAttempt
from engine.services._preparation.worker import attempt_token
from tests.engine.services._preparation_fixtures import request_artifact_preparation
from tests.engine.services.test_preparation_operations import administrator, grant, installed, operator, package_input
from tests.engine.services.test_preparation_worker_boundary import result_for

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("personal_token_use_grant")]
__all__ = ["administrator", "grant", "installed", "operator"]


@pytest.fixture
def attempt(operator, installed):
    operation = request_artifact_preparation(operator, installed.id, package_input())
    return PreparationAttempt.objects.get(operation_id=operation.id)


def endpoint(attempt):
    return f"/api/v1/cms/artifact-preparation/workers/{attempt.operation_id}/"


def test_worker_credential_reads_own_input_and_records_only_receipt(attempt):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {attempt_token(attempt)}")
    response = client.get(endpoint(attempt))
    assert response.status_code == 200
    assert response.json()["input_digest"] == attempt.input_digest
    result = client.post(endpoint(attempt), result_for(attempt), format="json")
    assert result.status_code == 202
    assert result.json() == {"status": "received"}
    assert attempt.operation.state == "queued"


def test_opaque_id_and_platform_session_do_not_confer_worker_authority(attempt, operator):
    client = APIClient()
    assert client.get(endpoint(attempt)).status_code == 401
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {attempt.id}")
    assert client.get(endpoint(attempt)).status_code == 401
    client.force_authenticate(user=operator)
    assert client.get(endpoint(attempt)).status_code == 403


def test_worker_credential_cannot_administer_adapters(attempt):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {attempt_token(attempt)}")
    assert client.get("/api/v1/cms/preparation-adapters/").status_code in {401, 403}


def worker(token=None):
    client = APIClient()
    if token is not None:
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


def test_revoked_initiator_session_denies_worker_input(attempt, operator):
    from management.models import PrincipalSession

    client = worker(attempt_token(attempt))
    assert client.get(endpoint(attempt)).status_code == 200
    PrincipalSession.objects.filter(credential_uuid=operator.credential_uuid).delete()
    response = client.get(endpoint(attempt))
    assert response.status_code == 401
    assert attempt.input_digest not in response.content.decode()


@pytest.mark.parametrize(
    ("credential", "status"),
    [("missing", 401), ("forged", 401), ("superseded", 401), ("other-attempt", 400)],
)
def test_unbound_worker_result_is_denied_and_not_stored(attempt, credential, status):
    from engine.services._preparation.operations import new_preparation_attempt

    result = result_for(attempt)
    token = {"missing": None, "forged": f"{attempt.id}.forged-signature"}.get(credential, attempt_token(attempt))
    if credential == "superseded":
        new_preparation_attempt(attempt.operation, "verify-inputs")
    if credential == "other-attempt":
        result["attempt_id"] = str(uuid4())
    response = worker(token).post(endpoint(attempt), result, format="json")
    assert response.status_code == status
    assert not PreparationAttempt.objects.exclude(result_digest="").exists()
