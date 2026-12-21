"""Database contract tests use synthetic host, database, PKI, and bucket identities."""

from __future__ import annotations

import copy
import json

import jsonschema
import pytest
import yaml

from installation.errors import InstallationConfigError
from installation.loader import validate_root_config_data
from installation.onprem_release import parse_release_manifest
from installation.publication import PUBLISHED_CONTRACT_DIR, build_contract_artifact, check_publication
from installation.registry import get_backend_bundle


@pytest.fixture
def database_config(examples_dir):
    value = yaml.safe_load((examples_dir / "onprem.yaml").read_text())
    for index, host in enumerate(value["settings"]["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface="enp2s0")
    value["settings"]["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }
    value["settings"]["storage"] = {
        "rgw_hostname": "objects.example.invalid",
        "rgw_tls_cert_ref": "file:trust/rgw-cert.pem",
        "rgw_tls_key_ref": "file:trust/rgw-key.pem",
        "block_pool_quota_gib": 256,
        "object_pool_quota_gib": 128,
        "nearfull_percent": 80,
        "backfillfull_percent": 85,
        "full_percent": 90,
        "buckets": [
            {"duty": "database-backups", "name": "synthetic-db-backups", "max_size_gib": 64, "max_objects": 50000},
        ],
    }
    value["settings"]["openbao"] = {
        "data_size_gib": 8,
        "audit_size_gib": 4,
        "jwt_audience": "openbao.bigrae.internal",
        "token_ttl_seconds": 300,
        "token_max_ttl_seconds": 1800,
        "kv_max_versions": 4,
        "pki": {
            "intermediate_common_name": "Synthetic Intermediate CA",
            "intermediate_ttl_hours": 8760,
            "leaf_ttl_hours": 168,
            "leaf_max_ttl_hours": 720,
            "renew_before_hours": 48,
            "overlap_hours": 24,
            "roles": [
                {
                    "name": "postgres-server",
                    "allowed_dns_names": [
                        "bigrae-postgres-rw.bigrae-database.svc",
                        "bigrae-postgres-rw.bigrae-database.svc.cluster.local",
                        "bigrae-postgres-ro.bigrae-database.svc",
                        "bigrae-postgres-ro.bigrae-database.svc.cluster.local",
                    ],
                    "server_flag": True,
                    "client_flag": False,
                },
                {
                    "name": "postgres-replication",
                    "allowed_dns_names": ["streaming-replica.bigrae-database.svc"],
                    "server_flag": False,
                    "client_flag": True,
                },
            ],
        },
        "jwt_roles": [
            {
                "name": "portal-secrets",
                "namespace": "bigrae-app",
                "service_account": "portal",
                "kv_read_duties": ["database"],
                "pki_issue_roles": [],
            }
        ],
    }
    value["settings"]["database"] = {
        "storage_size_gib": 40,
        "wal_size_gib": 10,
        "instances": 3,
        "synchronous_min": 1,
        "synchronous_max": 2,
        "max_connections": 200,
        "backup_bucket": "synthetic-db-backups",
        "backup_prefix": "postgres/v1",
        "backup_retention_days": 30,
        "application_database": "bigrae",
        "policy_database": "openfga",
        "identity_database": "keycloak",
        "remote_access_database": "guacamole",
        "server_pki_role": "postgres-server",
        "client_pki_role": "postgres-replication",
        "workload_bindings": [
            {
                "duty": "portal_runtime",
                "login": "portal_app_login",
                "database": "bigrae",
                "namespace": "bigrae-app",
                "service_account": "portal",
            },
            {
                "duty": "provisioner_lambda",
                "login": "provisioner_app_login",
                "database": "bigrae",
                "namespace": "bigrae-jobs",
                "service_account": "provisioner",
            },
            {
                "duty": "application_migrator",
                "login": "bigrae_migrator_login",
                "database": "bigrae",
                "namespace": "bigrae-app",
                "service_account": "migrator",
            },
            {
                "duty": "openfga_runtime",
                "login": "openfga_rt_login",
                "database": "openfga",
                "namespace": "bigrae-policy",
                "service_account": "openfga-runtime",
            },
            {
                "duty": "keycloak_runtime",
                "login": "keycloak_rt_login",
                "database": "keycloak",
                "namespace": "bigrae-identity",
                "service_account": "keycloak",
            },
            {
                "duty": "backup_recovery",
                "login": "backup_agent_login",
                "database": "bigrae",
                "namespace": "bigrae-backup",
                "service_account": "backup-agent",
            },
        ],
    }
    return value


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
