"""A preparation result needs the signed credential of its exact current attempt."""

import pytest

from engine.models import PreparationAttempt, PreparationOperation
from engine.services import record_preparation_worker_result
from engine.services._preparation.operations import new_preparation_attempt
from engine.services._preparation.worker import attempt_token
from shared.exceptions import ValidationError
from tests.engine.services.test_preparation_operations import administrator, grant, installed, operator
from tests.engine.services.test_preparation_worker_boundary import attempt, result_for

pytestmark = pytest.mark.django_db
__all__ = ["administrator", "attempt", "grant", "installed", "operator"]


def _operation_state(operation_id):
    row = PreparationOperation.objects.get(pk=operation_id)
    return row.state, row.current_attempt_id, row.updated_at


@pytest.mark.parametrize("token", ["unsigned", "forged", "another-attempt"])
def test_result_without_the_attempt_credential_is_denied(attempt, token):
    other = new_preparation_attempt(attempt.operation, attempt.phase)
    before = _operation_state(attempt.operation_id)
    presented = {
        "unsigned": str(attempt.id),
        "forged": f"{attempt.id}.synthetic-forged-signature",
        "another-attempt": attempt_token(other),
    }[token]

    with pytest.raises(ValidationError):
        record_preparation_worker_result(attempt.operation_id, presented, result_for(attempt))

    assert _operation_state(attempt.operation_id) == before
    assert PreparationAttempt.objects.get(pk=attempt.id).result is None
    assert PreparationAttempt.objects.get(pk=other.id).result is None


def test_superseded_attempt_result_is_received_stale_and_changes_nothing(attempt):
    token = attempt_token(attempt)
    current = new_preparation_attempt(attempt.operation, attempt.phase)
    before = _operation_state(attempt.operation_id)
    assert before[1] == current.id

    assert record_preparation_worker_result(attempt.operation_id, token, result_for(attempt)) == "received"

    superseded = PreparationAttempt.objects.get(pk=attempt.id)
    assert superseded.disposition == "received-stale"
    assert superseded.result == result_for(attempt)
    assert _operation_state(attempt.operation_id) == before
    assert PreparationAttempt.objects.get(pk=current.id).result is None
