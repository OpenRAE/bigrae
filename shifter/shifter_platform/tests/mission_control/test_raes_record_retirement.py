"""HTTP behavior of the participant-runtime record retirement (ADR-073, #3044)."""

import json

import pytest
from django.db import connection
from django.urls import Resolver404, resolve

from shared.api import contract
from tests._mission_control_fixtures import native_range_for_user

# Retired by ADR-073. The API contract gate rejects their return to OpenAPI.
RETIRED_PATHS = (
    "/api/v1/mission-control/range/{request_id}/raes/participant-implementations/",
    "/api/v1/mission-control/range/{request_id}/raes/participant-runtimes/",
)
RETIRED_PROPERTY = "raes_participant_runtime"


def test_retirement_entry_matches_retired_surface():
    metadata = json.loads(contract.retirement_path().read_text(encoding="utf-8"))
    entries = [item for item in metadata["retirements"] if item["issue"] == 3044]

    assert entries == [
        {
            "adr": "ADR-073",
            "issue": 3044,
            "paths": list(RETIRED_PATHS),
            "response_schema_properties": [{"schema": "CurrentRangeResponse", "property": RETIRED_PROPERTY}],
        }
    ]


@pytest.mark.django_db
@pytest.mark.usefixtures("principal_owner_policy")
@pytest.mark.parametrize("path_template", RETIRED_PATHS, ids=["implementations", "runtimes"])
def test_retired_record_list_is_unroutable_for_owner(authenticated_client, path_template):
    client, user = authenticated_client()
    request_id = native_range_for_user(user)
    path = path_template.format(request_id=request_id)

    response = client.get(path)

    assert response.status_code == 404
    with pytest.raises(Resolver404):
        resolve(path)


@pytest.mark.django_db
def test_migrations_drop_the_retired_table_and_keep_operation_records():
    tables = connection.introspection.table_names()

    assert "shared_raes_participant_runtime_record" not in tables
    assert "shared_raes_operation_record" in tables
