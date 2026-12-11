"""Behavior tests for the RAES-backed CMS scenario service entrypoints."""

import pytest
from django.contrib.auth import get_user_model

from cms import services
from cms.exceptions import CMSError

pytestmark = pytest.mark.django_db

User = get_user_model()


@pytest.fixture
def user(db):
    return User.objects.create_user(username="svc-scenarios@example.com", email="svc-scenarios@example.com")


class TestListScenarios:
    def test_lists_registered_raes_sources(self, user, hydratable_scenario, allow_all_policy):
        from uuid import uuid4

        from shared.authorization import CredentialCeiling
        from shared.credentials import CredentialContext
        from shared.identity_scope import PrincipalRef, ResourceScope
        from tests._credential_helpers import persisted_credential

        hydratable_scenario.owner_principal_uuid = user.identity_principal.uuid
        hydratable_scenario.is_operator_published = True
        hydratable_scenario.save(update_fields=["owner_principal_uuid", "is_operator_published"])
        credential = persisted_credential(
            CredentialContext(
                PrincipalRef(user.identity_principal.uuid, "human"),
                "session",
                uuid4(),
                CredentialCeiling(frozenset({"installation.read_content"})),
                frozenset(),
            )
        )
        result = services.list_scenarios(credential, scope=ResourceScope("installation"))

        assert [entry["id"] for entry in result] == [hydratable_scenario.scenario_id]
        assert result[0]["scenario_type"] == "raes"
        assert result[0]["contract_kind"] == "raes"
        assert result[0]["contract_profile"] == "shifter"
        assert result[0]["launchable"] is True

    def test_raises_typeerror_for_none_user(self):
        with pytest.raises(TypeError, match="CredentialContext"):
            services.list_scenarios(None)

    def test_raises_typeerror_for_invalid_user(self):
        with pytest.raises(TypeError, match="CredentialContext"):
            services.list_scenarios("not_a_user")


class TestGetScenario:
    def test_returns_registered_raes_source(self, hydratable_scenario):
        result = services.get_scenario(hydratable_scenario.scenario_id)

        assert result["id"] == hydratable_scenario.scenario_id
        assert result["scenario_type"] == "raes"
        assert result["launchable"] is True

    def test_raises_for_unknown_scenario(self):
        with pytest.raises(CMSError, match="not found"):
            services.get_scenario("nonexistent")


class TestValidateScenarioRequirements:
    def test_accepts_launchable_raes_source_without_agent(self, hydratable_scenario):
        services.validate_scenario_requirements(hydratable_scenario.scenario_id, None)

    def test_accepts_launchable_raes_source_with_ignored_legacy_agent_shape(
        self, user, make_agent, hydratable_scenario
    ):
        services.validate_scenario_requirements(hydratable_scenario.scenario_id, make_agent(user))

    def test_raises_for_unknown_scenario(self):
        with pytest.raises(CMSError, match="not available for launch"):
            services.validate_scenario_requirements("nonexistent", None)
