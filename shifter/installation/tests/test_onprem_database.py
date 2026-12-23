"""Database contract tests use synthetic host, database, PKI, and bucket identities."""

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


def test_database_binds_typed_settings_and_published_schema(database_config):
    config = validate_root_config_data(database_config)
    assert config.settings["database"]["instances"] == 3
    assert len(config.settings["database"]["workload_bindings"]) == 6
    bundle = get_backend_bundle("onprem")
    assert bundle is not None
    normalized = bundle.validate_settings(database_config["settings"])
    schema = build_contract_artifact()["backends"]["onprem"]["settings_schema"]
    jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(normalized)
    assert not check_publication()


@pytest.mark.parametrize("missing", ["foundation", "storage", "openbao"])
def test_database_requires_p02_p03_p04_prerequisites(database_config, missing):
    del database_config["settings"][missing]
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(database_config)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("instances", 1),
        ("instances", 2),
        ("synchronous_min", 0),
        ("synchronous_min", 3),
        ("synchronous_max", 0),
        ("backup_bucket", "undeclared-bucket"),
        ("backup_prefix", "../escape"),
        ("backup_prefix", "a//b"),
        ("server_pki_role", "missing-role"),
        ("client_pki_role", "postgres-server"),
        ("policy_database", "bigrae"),
        ("storage_size_gib", 5),
        ("wal_size_gib", 1),
        ("unknown_field", True),
    ],
)
def test_database_refuses_invalid_or_cross_referenced_inputs(database_config, field, value):
    database_config["settings"]["database"][field] = value
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(database_config)


@pytest.mark.parametrize(
    "bad_binding",
    [
        {
            "duty": "portal_runtime",
            "login": "postgres",
            "database": "bigrae",
            "namespace": "bigrae-app",
            "service_account": "portal-2",
        },
        {
            "duty": "portal_runtime",
            "login": "cnpg_admin",
            "database": "bigrae",
            "namespace": "bigrae-app",
            "service_account": "portal-2",
        },
        {
            "duty": "portal_runtime",
            "login": "good_login_2",
            "database": "bigrae",
            "namespace": "bigrae-database",
            "service_account": "portal-2",
        },
        {
            "duty": "portal_runtime",
            "login": "good_login_2",
            "database": "bigrae",
            "namespace": "bigrae-app",
            "service_account": "default",
        },
        {
            "duty": "openfga_runtime",
            "login": "openfga_wrong_db",
            "database": "bigrae",
            "namespace": "bigrae-policy",
            "service_account": "openfga-2",
        },
        {
            "duty": "keycloak_runtime",
            "login": "portal_app_login",
            "database": "keycloak",
            "namespace": "bigrae-identity",
            "service_account": "keycloak-2",
        },
    ],
)
def test_database_refuses_reserved_logins_system_namespaces_and_wrong_db(database_config, bad_binding):
    candidate = copy.deepcopy(database_config)
    candidate["settings"]["database"]["workload_bindings"].append(bad_binding)
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(candidate)


def test_release_manifest_accepts_database_artifacts_and_matches_schema(examples_dir):
    manifest = json.loads((examples_dir / "onprem-release.json").read_text())
    digest = "sha256:" + "a" * 64
    manifest["database"] = {
        "cnpg_chart": {
            "version": "0.24.0",
            "origin": "https://cloudnative-pg.github.io/charts/cloudnative-pg-0.24.0.tgz",
            "architecture": "amd64",
            "digest": digest,
        },
        "database_images": {
            "version": "1.26.0",
            "origin": "oci://registry.example.invalid/database/images",
            "architecture": "amd64",
            "digest": digest,
        },
        "database_configuration": {
            "version": "1.0.0",
            "origin": "https://releases.example.invalid/database-configuration.json",
            "architecture": "amd64",
            "digest": digest,
        },
    }
    parsed = parse_release_manifest(json.dumps(manifest))
    assert parsed.database is not None
    schema = json.loads((PUBLISHED_CONTRACT_DIR / "onprem-release.schema.json").read_text())
    jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(manifest)
