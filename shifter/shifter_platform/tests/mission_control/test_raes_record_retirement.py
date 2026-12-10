"""HTTP behavior of the participant-runtime record retirement (ADR-073, #3044)."""

import pytest
from django.urls import Resolver404, resolve, reverse

from tests._mission_control_fixtures import native_range_for_user

# Retired by ADR-073. The API contract gate rejects their return to OpenAPI.
RETIRED_PATHS = (
    "/api/v1/mission-control/range/{request_id}/raes/participant-implementations/",
    "/api/v1/mission-control/range/{request_id}/raes/participant-runtimes/",
)
RETIRED_PROPERTY = "raes_participant_runtime"


@pytest.mark.django_db
@pytest.mark.usefixtures("principal_owner_policy")
@pytest.mark.parametrize("has_range", [False, True], ids=["no-active-range", "active-range"])
def test_current_range_omits_retired_property(authenticated_client, has_range):
    client, user = authenticated_client()
    request_id = native_range_for_user(user) if has_range else None

    response = client.get(reverse("v1:mission_control:range-current"))

    assert response.status_code == 200
    body = response.json()
    assert body["has_range"] is has_range
    if has_range:
        assert body["range"]["request_id"] == str(request_id)
    assert RETIRED_PROPERTY not in body, f"Current range still returns {RETIRED_PROPERTY}"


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
