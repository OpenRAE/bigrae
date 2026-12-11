from __future__ import annotations

import pytest

import engine.services._operation_apply.domain as operation_apply_domain

pytestmark = pytest.mark.django_db


def test_failure_test_passes_even_if_operation_id_never_cleared(monkeypatch):
    # If clear_provisioner_operation_after_failure were broken to a no-op, the
    # existing failure test should still pass, because it never asserts on
    # provisioner_operation_id. Patch the name used by the applier.
    monkeypatch.setattr(operation_apply_domain, "clear_provisioner_operation_after_failure", lambda row: [])
    from tests.engine.services.test_operation_apply_domain import TestTerminalTransition

    TestTerminalTransition().test_failure_carries_only_the_authored_reason_code()
