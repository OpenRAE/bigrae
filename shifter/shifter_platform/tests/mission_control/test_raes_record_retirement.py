"""Regression checks for the record retirement (ADR-073, #3044)."""

from uuid import uuid4

import pytest
from django.db import connection
from django.urls import Resolver404, resolve


@pytest.mark.parametrize("endpoint", ["participant-implementations", "participant-runtimes"])
def test_retired_record_list_is_unroutable(endpoint):
    with pytest.raises(Resolver404):
        resolve(f"/api/v1/mission-control/range/{uuid4()}/raes/{endpoint}/")


@pytest.mark.postgres
@pytest.mark.django_db
def test_migrations_drop_the_retired_table_and_keep_operation_records():
    tables = connection.introspection.table_names()

    assert "shared_raes_participant_runtime_record" not in tables
    assert "shared_raes_operation_record" in tables
