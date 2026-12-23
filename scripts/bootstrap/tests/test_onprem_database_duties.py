"""Tests for six-category PostgreSQL duty separation, pg_hba TLS rules, and privilege checks."""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from installation.settings_onprem import DatabaseSettings

from onprem_database_duties import (
    AUTHORITY_CATEGORIES,
    DUTY_CATEGORY,
    _quote_ident,
    build_duty_reconciliation_statements,
    build_pg_hba_rules,
    build_privilege_verification_sql,
    scram_verifier,
    verify_effective_privileges,
)


def _sample_settings() -> DatabaseSettings:
    return DatabaseSettings.model_validate(
        {
            "storage_size_gib": 40,
            "wal_size_gib": 10,
            "instances": 3,
            "backup_bucket": "synthetic-db-backups",
            "backup_prefix": "postgres/v1",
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
    )


class _FakeEncryptConn:
    def encrypt_password(self, password: bytes, user: bytes, algorithm: bytes | None = None) -> bytes:
        assert algorithm == b"scram-sha-256"
        return b"SCRAM-SHA-256$4096:synthetic$stored:server"


class _RecordingCursor:
    def __init__(self, responses: list[tuple[object, ...] | None] | None = None) -> None:
        self.queries: list[tuple[str, Sequence[str] | None]] = []
        self._responses = list(responses or [])

    def execute(self, query: str, params: Sequence[str] | None = None, /) -> object:
        self.queries.append((query, params))
        return None

    def fetchone(self) -> tuple[object, ...] | None:
        if self._responses:
            return self._responses.pop(0)
        return (False,)


def test_six_authority_categories_are_covered():
    assert set(DUTY_CATEGORY.values()) == set(AUTHORITY_CATEGORIES)


def test_quote_ident_rejects_unsafe_sql_identifiers():
    assert _quote_ident("portal_app_login") == '"portal_app_login"'
    with pytest.raises(ValueError):
        _quote_ident('bad"; DROP TABLE users; --')


def test_scram_verifier_uses_client_side_scram_sha256():
    from onprem_database_duties import compute_scram_sha256_verifier

    verifier = scram_verifier(_FakeEncryptConn(), "portal_app_login", "synthetic-secret")
    assert verifier.startswith("SCRAM-SHA-256$")
    assert "synthetic-secret" not in verifier

    stdlib_verifier = compute_scram_sha256_verifier("synthetic-strong-password-1234", salt=b"0123456789abcdef")
    assert stdlib_verifier.startswith("SCRAM-SHA-256$4096:")
    assert "synthetic-strong-password-1234" not in stdlib_verifier
    with pytest.raises(ValueError, match="16 characters"):
        compute_scram_sha256_verifier("too-short")


def test_pg_hba_requires_tls_scram_and_rejects_plaintext():
    rules = build_pg_hba_rules(_sample_settings())
    assert "hostnossl all all 0.0.0.0/0 reject" in rules
    assert "hostnossl all all ::/0 reject" in rules
    assert "hostssl bigrae portal_app_login 0.0.0.0/0 scram-sha-256" in rules
    assert "hostssl openfga openfga_rt_login 0.0.0.0/0 scram-sha-256" in rules
    assert all("trust" not in r for r in rules)


def test_reconciliation_statements_create_dbs_groups_logins_and_strip_admin_attrs():
    settings = _sample_settings()
    statements = build_duty_reconciliation_statements(settings)
    for stmt in statements:
        assert stmt.endswith(";") or stmt.endswith("\\gexec") or stmt.startswith("\\connect "), stmt
    joined = "\n".join(statements)
    assert "CREATE DATABASE" in joined
    assert "REVOKE ALL ON DATABASE" in joined
    assert "FROM PUBLIC;" in joined
    assert 'CREATE ROLE "portal_runtime" NOLOGIN;' in joined
    assert 'CREATE ROLE "mcp_user" NOLOGIN;' in joined
    assert 'CREATE ROLE "shifter_app_owner" NOLOGIN;' in joined
    assert "REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;" in joined
    assert "ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;" in joined
    assert 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM "portal_app_login";' in joined
    assert 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM "portal_app_login";' in joined
    assert 'REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM "portal_app_login";' in joined

    verifier = "SCRAM-SHA-256$4096:synthetic$stored:server"
    with_pw = "\n".join(build_duty_reconciliation_statements(settings, scram_verifiers={"portal_app_login": verifier}))
    assert f"ALTER ROLE \"portal_app_login\" WITH PASSWORD '{verifier}';" in with_pw
    with pytest.raises(ValueError, match="SCRAM-SHA-256"):
        build_duty_reconciliation_statements(settings, scram_verifiers={"portal_app_login": "plaintext-password"})
    assert 'CREATE ROLE "shifter_openfga_owner" NOLOGIN;' in joined
    assert "NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS;" in joined
    assert "pg_auth_members" in joined
    assert 'GRANT "shifter_app_owner" TO "bigrae_migrator_login";' in joined
    assert 'GRANT "shifter_openfga_runtime" TO "openfga_rt_login";' in joined
    assert 'GRANT "provisioner_lambda" TO "provisioner_app_login";' in joined
    assert 'GRANT CONNECT ON DATABASE "bigrae" TO "portal_app_login";' in joined
    assert "\\connect bigrae" in joined
    assert 'ALTER SCHEMA public OWNER TO "shifter_app_owner";' in joined
    assert "\\connect openfga" in joined
    assert 'ALTER SCHEMA public OWNER TO "shifter_openfga_owner";' in joined


def test_verify_effective_privileges_checks_all_logins_public_create_and_cross_db():
    settings = _sample_settings()
    clean_cursor = _RecordingCursor()
    assert verify_effective_privileges(clean_cursor, settings) == []
    assert any("django_migrations" in q for q, _ in clean_cursor.queries)
    assert any("has_schema_privilege" in q for q, _ in clean_cursor.queries)
    assert any("prosecdef" in q for q, _ in clean_cursor.queries)
    assert any("CONNECT,CREATE,TEMPORARY" in q for q, _ in clean_cursor.queries)
    assert any("has_schema_privilege('public', 'public', 'CREATE')" in q for q, _ in clean_cursor.queries)

    bad_cursor = _RecordingCursor([(True,)])
    violations = verify_effective_privileges(bad_cursor, settings)
    assert len(violations) == 1
    assert violations[0].reason == "unexpected inherited administrative role attribute"

    sql_script = build_privilege_verification_sql(settings)
    assert "admin_attr" in sql_script
    assert "cross_db" in sql_script
    assert "schema_create" in sql_script
    assert "secdef_owner" in sql_script
    assert "func_exec" in sql_script
    assert "default_acl" in sql_script
    assert "app_dml" in sql_script


def _identity_settings() -> DatabaseSettings:
    value = _sample_settings().model_dump(mode="json")
    value["workload_bindings"].append(
        {
            "duty": "keycloak_migrator",
            "login": "keycloak_mig_login",
            "database": "keycloak",
            "namespace": "bigrae-identity",
            "service_account": "keycloak-migrator",
        }
    )
    return DatabaseSettings.model_validate(value)


def test_keycloak_migration_owns_objects_and_runtime_receives_data_access_only():
    statements = build_duty_reconciliation_statements(_identity_settings())
    joined = "\n".join(statements)
    assert 'GRANT "shifter_keycloak_owner" TO "keycloak_mig_login";' in statements
    assert 'GRANT "shifter_keycloak_runtime" TO "keycloak_rt_login";' in statements
    assert 'GRANT "shifter_keycloak_owner" TO "keycloak_rt_login";' not in joined
    assert 'ALTER ROLE "keycloak_mig_login" IN DATABASE "keycloak" SET role = \'shifter_keycloak_owner\';' in joined
    identity = joined.split("\\connect keycloak", 1)[1].split("\\connect guacamole", 1)[0]
    assert 'ALTER DATABASE "keycloak" OWNER TO "shifter_keycloak_owner";' in identity
    assert 'ALTER SCHEMA public OWNER TO "shifter_keycloak_owner";' in identity
    assert 'GRANT USAGE ON SCHEMA public TO "shifter_keycloak_runtime";' in identity
    assert (
        'ALTER DEFAULT PRIVILEGES FOR ROLE "shifter_keycloak_owner" IN SCHEMA public '
        'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "shifter_keycloak_runtime";'
    ) in identity
    assert "GRANT CREATE" not in identity


def test_keycloak_owner_is_never_a_login_or_an_administrator():
    joined = "\n".join(build_duty_reconciliation_statements(_identity_settings()))
    assert 'CREATE ROLE "shifter_keycloak_owner" NOLOGIN;' in joined
    assert 'CREATE ROLE "shifter_keycloak_runtime" NOLOGIN;' in joined
    assert 'ALTER ROLE "keycloak_mig_login" NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS;' in joined
