"""Shared fixtures for the installation package tests."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = PACKAGE_ROOT / "examples"


def _minimal_config() -> dict[str, Any]:
    """The smallest *schema-valid* root config (no ``secrets`` / ``settings``).

    This is enough for the root-schema tests, but it is not a complete config that
    :func:`installation.loader.load_root_config` accepts for ``aws`` — that backend
    requires secret entries (see :func:`aws_config`).
    """
    return {
        "backend": "aws",
        "deployment": {
            "name": "shifter",
            "domain": "shifter.example.com",
        },
    }


@pytest.fixture
def minimal_config() -> dict[str, Any]:
    return _minimal_config()


@pytest.fixture
def aws_config() -> dict[str, Any]:
    """A complete root config for the ``aws`` backend.

    Declares the secrets aws requires and the ``region`` its closed settings model requires
    (#728). ``region`` is not optional for AWS, so a complete config carries it.
    """
    return {
        "backend": "aws",
        "deployment": {"name": "shifter", "domain": "shifter.example.com"},
        "secrets": {"django_secret_key": "prompt", "db_password": "prompt"},
        "settings": {"region": "us-east-2"},
    }


@pytest.fixture
def gcp_config() -> dict[str, Any]:
    """A complete root config for the ``gcp`` backend (declares the secret gcp requires)."""
    return {
        "backend": "gcp",
        "deployment": {"name": "shifter", "domain": "shifter.example.com"},
        "secrets": {"django_secret_key": "prompt"},
    }


@pytest.fixture
def full_config() -> dict[str, Any]:
    return {
        "version": 1,
        "backend": "gcp",
        "deployment": {
            "name": "acme-range",
            "domain": "range.acme.example.com",
            "profile": "prod",
        },
        "secrets": {
            "django_secret_key": "shifter/prod/django-secret-key",
            "oidc_client_secret": "projects/acme/secrets/oidc-client-secret",
        },
        "settings": {
            "region": "us-central1",
            "project_id": "acme-shifter",
            "dynamic_secret_project_id": "acme-range-secrets",
        },
    }


@pytest.fixture
def examples_dir() -> Path:
    return EXAMPLES_DIR


@pytest.fixture
def write_config(tmp_path: Path) -> Callable[..., Path]:
    """Return a factory that serialises a mapping to ``shifter.yaml`` under tmp_path.

    Pass ``raw=<str>`` to write arbitrary file content instead of YAML-dumping a mapping
    (used to exercise the YAML-parse error path).
    """

    def _write(data: Any | None = None, *, name: str = "shifter.yaml", raw: str | None = None) -> Path:
        path = tmp_path / name
        if raw is not None:
            path.write_text(raw, encoding="utf-8")
        else:
            path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        return path

    return _write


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
