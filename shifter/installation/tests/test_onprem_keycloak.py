"""Dedicated Keycloak identity contract tests use synthetic names only."""

from __future__ import annotations

import copy
import json

import jsonschema
import pytest

from installation.errors import InstallationConfigError
from installation.loader import validate_root_config_data
from installation.onprem_release import parse_release_manifest
from installation.publication import PUBLISHED_CONTRACT_DIR, build_contract_artifact, check_publication
from installation.registry import get_backend_bundle


@pytest.fixture
def identity_config(database_config):
    value = copy.deepcopy(database_config)
    settings = value["settings"]
    settings["openbao"]["pki"]["roles"].append(
        {
            "name": "keycloak-server",
            "allowed_dns_names": [
                "id.example.invalid",
                "keycloak.bigrae-identity.svc",
                "keycloak.bigrae-identity.svc.cluster.local",
            ],
            "server_flag": True,
            "client_flag": False,
        }
    )
    settings["openbao"]["jwt_roles"][0]["kv_read_duties"].append("identity-application")
    settings["openbao"]["jwt_roles"].append(
        {
            "name": "gateway-secrets",
            "namespace": "bigrae-gateway",
            "service_account": "gateway",
            "kv_read_duties": ["identity-service-gateway"],
            "pki_issue_roles": [],
        }
    )
    settings["database"]["workload_bindings"].append(
        {
            "duty": "keycloak_migrator",
            "login": "keycloak_mig_login",
            "database": "keycloak",
            "namespace": "bigrae-identity",
            "service_account": "keycloak-migrator",
        }
    )
    settings["identity"] = {
        "realm": "bigrae",
        "public_hostname": "id.example.invalid",
        "server_pki_role": "keycloak-server",
        "realm_administrator": {"username": "realm-admin", "email": "realm-admin@example.invalid"},
        "application_administrator": {"username": "first-admin", "email": "first-admin@example.invalid"},
        "service_clients": ["gateway"],
    }
    return value


def test_keycloak_binds_typed_settings_and_published_schema(identity_config):
    config = validate_root_config_data(identity_config)
    identity = config.settings["identity"]
    assert identity["access_token_seconds"] == 300
    assert identity["rotation_overlap_seconds"] == 3600
    assert identity["replicas"] == 2
    schema = build_contract_artifact()["backends"]["onprem"]["settings_schema"]
    jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(config.settings)
    assert not check_publication()


def test_unset_identity_keeps_the_earlier_configuration_binding(database_config):
    assert "identity" not in validate_root_config_data(database_config).model_dump(mode="json")["settings"]


@pytest.mark.parametrize("missing", ["foundation", "storage", "openbao", "database"])
def test_keycloak_requires_the_earlier_stages(identity_config, missing):
    del identity_config["settings"][missing]
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(identity_config)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("realm", "master"),
        ("realm", "../master"),
        ("realm", "bigrae?x=1"),
        ("public_hostname", "https://id.example.invalid"),
        ("public_hostname", "user@id.example.invalid"),
        ("public_hostname", "other.example.invalid"),
        ("server_pki_role", "postgres-replication"),
        ("server_pki_role", "postgres-server"),
        ("server_pki_role", "missing"),
        ("access_token_seconds", 59),
        ("access_token_seconds", 601),
        ("access_token_seconds", "300"),
        ("rotation_overlap_seconds", 0),
        ("replicas", 1),
        ("service_clients", ["gateway", "gateway"]),
        ("service_clients", ["undeclared"]),
        ("service_clients", ["--flag"]),
        ("service_clients", ["browser"]),
        ("service_clients", ["status"]),
        ("realm_administrator", {"username": "first-admin", "email": "x@example.invalid"}),
        ("realm_administrator", {"username": "x-admin", "email": "first-admin@example.invalid"}),
        ("application_administrator", {"username": "a b", "email": "a@example.invalid"}),
        ("application_administrator", {"username": "first-admin", "email": "not-an-email"}),
        ("extra_server_options", ["--features=preview"]),
    ],
)
def test_keycloak_rejects_unsafe_or_undeclared_inputs(identity_config, field, value):
    validate_root_config_data(copy.deepcopy(identity_config))
    identity_config["settings"]["identity"][field] = value
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(identity_config)


def test_built_in_client_names_and_shared_readers_are_refused(identity_config):
    """Each refused input differs from an accepted input only in the tested value."""

    def named(name):
        value = copy.deepcopy(identity_config)
        value["settings"]["identity"]["service_clients"] = [name]
        value["settings"]["openbao"]["jwt_roles"][-1]["kv_read_duties"] = [f"identity-service-{name}"]
        return value

    validate_root_config_data(named("proxy"))
    for name in ("browser", "status"):
        with pytest.raises(InstallationConfigError):
            validate_root_config_data(named(name))

    shared = copy.deepcopy(identity_config)
    roles = shared["settings"]["openbao"]["jwt_roles"]
    duty = roles[-1]["kv_read_duties"].pop()
    roles[-1]["kv_read_duties"].append("messaging")
    separate = copy.deepcopy(shared)
    separate["settings"]["openbao"]["jwt_roles"].append(
        {**roles[-1], "name": "second-gateway", "service_account": "second", "kv_read_duties": [duty]}
    )
    validate_root_config_data(separate)
    roles[0]["kv_read_duties"].append(duty)
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(shared)


def test_keycloak_hostname_must_differ_from_the_application(identity_config):
    validate_root_config_data(copy.deepcopy(identity_config))
    identity_config["deployment"]["domain"] = "id.example.invalid"
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(identity_config)


@pytest.mark.parametrize("duty", ["keycloak_runtime", "keycloak_migrator"])
def test_keycloak_requires_separate_database_duties(identity_config, duty):
    validate_root_config_data(copy.deepcopy(identity_config))
    bindings = identity_config["settings"]["database"]["workload_bindings"]
    bindings[:] = [item for item in bindings if item["duty"] != duty]
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(identity_config)


@pytest.mark.parametrize(
    "change",
    [{"namespace": "bigrae-other"}, {"service_account": "keycloak"}],
)
def test_keycloak_migrator_shares_the_namespace_but_not_the_account(identity_config, change):
    validate_root_config_data(copy.deepcopy(identity_config))
    identity_config["settings"]["database"]["workload_bindings"][-1].update(change)
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(identity_config)


def test_keycloak_credentials_have_one_reader_each(identity_config):
    validate_root_config_data(copy.deepcopy(identity_config))
    identity_config["settings"]["openbao"]["jwt_roles"][0]["kv_read_duties"].append("identity-service-gateway")
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(identity_config)


def _pin():
    return {
        "version": "1.0.0",
        "origin": "https://releases.example.invalid/synthetic",
        "architecture": "amd64",
        "digest": "sha256:" + "a" * 64,
    }


def test_release_manifest_accepts_identity_artifacts_and_older_manifests(examples_dir):
    manifest = json.loads((examples_dir / "onprem-release.json").read_text())
    manifest.pop("identity", None)
    assert parse_release_manifest(json.dumps(manifest)).identity is None
    manifest["identity"] = {"keycloak_images": _pin()}
    assert parse_release_manifest(json.dumps(manifest)).identity is not None
    schema = json.loads((PUBLISHED_CONTRACT_DIR / "onprem-release.schema.json").read_text())
    jsonschema.Draft202012Validator(schema).validate(manifest)
    del manifest["identity"]["keycloak_images"]
    with pytest.raises(InstallationConfigError):
        parse_release_manifest(json.dumps(manifest))


def test_keycloak_does_not_activate_dedicated_support(identity_config):
    validate_root_config_data(identity_config)
    bundle = get_backend_bundle("onprem")
    assert bundle is not None
    assert not bundle.capabilities
