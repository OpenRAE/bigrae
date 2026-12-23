"""Six-category PostgreSQL duty reconciliation, pg_hba TLS rules, and privilege verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from installation.settings_onprem import DatabaseDuty, DatabaseSettings

AUTHORITY_CATEGORIES = (
    "application",
    "provisioner",
    "policy",
    "identity",
    "migration",
    "recovery",
)

DUTY_CATEGORY: dict[DatabaseDuty, str] = {
    "portal_runtime": "application",
    "provisioner_lambda": "provisioner",
    "openfga_runtime": "policy",
    "openfga_admin": "policy",
    "openfga_migrator": "migration",
    "keycloak_runtime": "identity",
    "keycloak_migrator": "migration",
    "guacamole_admin": "identity",
    "application_migrator": "migration",
    "backup_recovery": "recovery",
}

NON_MIGRATION_DUTIES = frozenset(
    {
        "portal_runtime",
        "provisioner_lambda",
        "openfga_runtime",
        "openfga_admin",
        "keycloak_runtime",
        "backup_recovery",
    }
)

_SAFE_PG_IDENT = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_SAFE_SCRAM_VERIFIER = re.compile(r"^SCRAM-SHA-256\$[A-Za-z0-9+/=:$]+$")
_GROUP_ROLES = (
    "portal_runtime",
    "provisioner_lambda",
    "mcp_user",
    "shifter_app_owner",
    "shifter_openfga_owner",
    "shifter_openfga_runtime",
    "shifter_openfga_admin",
    "shifter_keycloak_owner",
    "shifter_keycloak_runtime",
)


def _quote_ident(name: str) -> str:
    """Validate and double-quote a strict PostgreSQL identifier without importing psycopg."""
    if _SAFE_PG_IDENT.fullmatch(name) is None:
        raise ValueError("database identifier is not a valid lowercase SQL identifier")
    return f'"{name}"'


class DutyCursor(Protocol):
    """Minimal cursor surface shared by psycopg cursors and test recording doubles."""

    def execute(self, query: str, params: Sequence[str] | None = None, /) -> object:
        """Execute one parameterized SQL statement against the PostgreSQL session."""

    def fetchone(self) -> tuple[object, ...] | None:
        """Return the next result row from the most recent query, or None."""


class PgEncryptConn(Protocol):
    """Minimal libpq surface for client-side SCRAM-SHA-256 verifier computation."""

    def encrypt_password(self, password: bytes, user: bytes, algorithm: bytes | None = None) -> bytes:
        """Return an encrypted PostgreSQL password verifier for the supplied login."""


def compute_scram_sha256_verifier(password: str, *, iterations: int = 4096, salt: bytes | None = None) -> str:
    """Compute a PostgreSQL SCRAM-SHA-256 verifier using Python stdlib only."""
    if len(password) < 16:
        raise ValueError("workload database password must be at least 16 characters")
    if iterations < 4096:
        raise ValueError("SCRAM-SHA-256 iterations must be at least 4096")
    raw_salt = secrets.token_bytes(16) if salt is None else salt
    if len(raw_salt) < 16:
        raise ValueError("SCRAM-SHA-256 salt must be at least 16 bytes")
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), raw_salt, iterations, dklen=32)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    salt_b64 = base64.b64encode(raw_salt).decode("ascii")
    stored_b64 = base64.b64encode(stored_key).decode("ascii")
    server_b64 = base64.b64encode(server_key).decode("ascii")
    return f"SCRAM-SHA-256${iterations}:{salt_b64}${stored_b64}:{server_b64}"


def scram_verifier(pgconn: PgEncryptConn, login: str, password: str) -> str:
    """Compute a SCRAM-SHA-256 verifier on the client so plaintext passwords never enter SQL logs."""
    return pgconn.encrypt_password(password.encode("utf-8"), login.encode("utf-8"), b"scram-sha-256").decode("ascii")


def build_pg_hba_rules(settings: DatabaseSettings) -> list[str]:
    """Build declarative pg_hba.conf lines requiring TLS + SCRAM-SHA-256 and rejecting plaintext."""
    rules = [
        "local all postgres peer",
        "hostssl replication streaming_replica 10.0.0.0/8 cert",
        "hostssl replication streaming_replica 172.16.0.0/12 cert",
        "hostssl replication streaming_replica 192.168.0.0/16 cert",
    ]
    for binding in sorted(settings.workload_bindings, key=lambda item: (item.database, item.login)):
        rules.append(f"hostssl {binding.database} {binding.login} 0.0.0.0/0 scram-sha-256")
    rules.extend(
        [
            "hostnossl all all 0.0.0.0/0 reject",
            "hostnossl all all ::/0 reject",
        ]
    )
    return rules


def _revoke_direct_object_grants(settings: DatabaseSettings) -> list[str]:
    """Revoke direct table, sequence, and function privileges from non-migration logins."""
    statements: list[str] = []
    for binding in sorted(settings.workload_bindings, key=lambda item: (item.duty, item.login)):
        if binding.duty in NON_MIGRATION_DUTIES:
            login_role = _quote_ident(binding.login)
            statements.extend(
                [
                    f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {login_role};",
                    f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {login_role};",
                    f"REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM {login_role};",
                ]
            )
    return statements


def _identity_runtime_grants() -> list[str]:
    """Grant the runtime group data access to present and future objects of the identity owner."""
    owner = _quote_ident("shifter_keycloak_owner")
    runtime = _quote_ident("shifter_keycloak_runtime")
    defaults = f"ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA public"
    return [
        f"GRANT USAGE ON SCHEMA public TO {runtime};",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {runtime};",
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {runtime};",
        f"{defaults} GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {runtime};",
        f"{defaults} GRANT USAGE, SELECT ON SEQUENCES TO {runtime};",
    ]


def _append_database_ownership_statements(
    statements: list[str],
    settings: DatabaseSettings,
    guacamole_logins: list[str],
) -> None:
    """Append per-database ownership transfers, PUBLIC revocations, and direct ACL revocations."""
    direct_revokes = _revoke_direct_object_grants(settings)
    common_revokes = (
        "REVOKE ALL ON SCHEMA public FROM PUBLIC;",
        "REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;",
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;",
    )
    app_db = _quote_ident(settings.application_database)
    statements.extend(
        [
            f"\\connect {settings.application_database}",
            f"ALTER DATABASE {app_db} OWNER TO {_quote_ident('shifter_app_owner')};",
            f"ALTER SCHEMA public OWNER TO {_quote_ident('shifter_app_owner')};",
            *common_revokes,
            f"REVOKE CONNECT, TEMPORARY ON DATABASE {app_db} FROM PUBLIC;",
            *direct_revokes,
        ]
    )
    policy_db = _quote_ident(settings.policy_database)
    statements.extend(
        [
            f"\\connect {settings.policy_database}",
            f"ALTER DATABASE {policy_db} OWNER TO {_quote_ident('shifter_openfga_owner')};",
            f"ALTER SCHEMA public OWNER TO {_quote_ident('shifter_openfga_owner')};",
            *common_revokes,
            f"REVOKE CONNECT, TEMPORARY ON DATABASE {policy_db} FROM PUBLIC;",
            *direct_revokes,
        ]
    )
    identity_db = _quote_ident(settings.identity_database)
    statements.extend(
        [
            f"\\connect {settings.identity_database}",
            f"ALTER DATABASE {identity_db} OWNER TO {_quote_ident('shifter_keycloak_owner')};",
            f"ALTER SCHEMA public OWNER TO {_quote_ident('shifter_keycloak_owner')};",
            *common_revokes,
            f"REVOKE CONNECT, TEMPORARY ON DATABASE {identity_db} FROM PUBLIC;",
            *direct_revokes,
            *_identity_runtime_grants(),
        ]
    )
    remote_db = _quote_ident(settings.remote_access_database)
    statements.append(f"\\connect {settings.remote_access_database}")
    if guacamole_logins:
        guac_role = _quote_ident(guacamole_logins[0])
        statements.append(f"ALTER DATABASE {remote_db} OWNER TO {guac_role};")
        statements.append(f"ALTER SCHEMA public OWNER TO {guac_role};")
    statements.extend(
        [
            *common_revokes,
            f"REVOKE CONNECT, TEMPORARY ON DATABASE {remote_db} FROM PUBLIC;",
            *direct_revokes,
        ]
    )


_SINGLE_GROUP_GRANTS: dict[str, str] = {
    "portal_runtime": "portal_runtime",
    "provisioner_lambda": "provisioner_lambda",
    "application_migrator": "shifter_app_owner",
    "openfga_runtime": "shifter_openfga_runtime",
    "openfga_admin": "shifter_openfga_admin",
    "keycloak_runtime": "shifter_keycloak_runtime",
    "keycloak_migrator": "shifter_keycloak_owner",
}


def _append_binding_statements(
    statements: list[str],
    binding: object,
    databases: tuple[str, ...],
    scram_verifiers: Mapping[str, str] | None,
    guacamole_logins: list[str],
) -> None:
    """Emit idempotent login creation, SCRAM verifier, membership reset, and grant SQL for one duty."""
    login = str(binding.login)  # type: ignore[attr-defined]
    duty = str(binding.duty)  # type: ignore[attr-defined]
    database = str(binding.database)  # type: ignore[attr-defined]
    role = _quote_ident(login)
    target_db = _quote_ident(database)
    statements.append(
        f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{login}') "  # nosec B608
        f"THEN CREATE ROLE {role} LOGIN; END IF; END $$;"
    )
    statements.append(f"ALTER ROLE {role} NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS;")
    if scram_verifiers is not None and login in scram_verifiers:
        verifier = scram_verifiers[login]
        if _SAFE_SCRAM_VERIFIER.fullmatch(verifier) is None:
            raise ValueError("SCRAM verifier must be a valid SCRAM-SHA-256 verifier string")
        statements.append(f"ALTER ROLE {role} WITH PASSWORD '{verifier}';")
    statements.append(
        f"DO $$ DECLARE r record; BEGIN "  # noqa: S608  # nosec B608
        f"FOR r IN SELECT g.rolname FROM pg_auth_members m "
        f"JOIN pg_roles g ON g.oid = m.roleid "
        f"JOIN pg_roles u ON u.oid = m.member "
        f"WHERE u.rolname = '{login}' LOOP "
        f"EXECUTE format('REVOKE %I FROM %I', r.rolname, '{login}'); "
        f"END LOOP; END $$;"
    )
    if duty in _SINGLE_GROUP_GRANTS:
        statements.append(f"GRANT {_quote_ident(_SINGLE_GROUP_GRANTS[duty])} TO {role};")
        if duty == "keycloak_migrator":
            # The pinned server creates its schema objects as the owner, never as the login.
            statements.append(f"ALTER ROLE {role} IN DATABASE {target_db} SET role = 'shifter_keycloak_owner';")
    elif duty == "openfga_migrator":
        statements.extend(
            [
                f"GRANT {_quote_ident('shifter_openfga_owner')} TO {role};",
                f"GRANT {_quote_ident('shifter_openfga_runtime')} TO {role} WITH ADMIN OPTION;",
                f"GRANT {_quote_ident('shifter_openfga_admin')} TO {role} WITH ADMIN OPTION;",
            ]
        )
    elif duty == "guacamole_admin":
        guacamole_logins.append(login)
    statements.append(f"GRANT CONNECT ON DATABASE {target_db} TO {role};")
    for other_db in databases:
        if other_db != database:
            statements.append(f"REVOKE ALL ON DATABASE {_quote_ident(other_db)} FROM {role};")


def build_duty_reconciliation_statements(
    settings: DatabaseSettings,
    *,
    scram_verifiers: Mapping[str, str] | None = None,
) -> list[str]:
    """Build an executable psql script creating databases, group roles, logins, ownership, and strict revocations."""
    databases = (
        settings.application_database,
        settings.policy_database,
        settings.identity_database,
        settings.remote_access_database,
    )
    statements: list[str] = []
    for db in databases:
        quoted = _quote_ident(db)
        # `_quote_ident` enforces strict `^[a-z][a-z0-9_]{0,62}$` grammar before interpolation.
        statements.append(
            f"SELECT 'CREATE DATABASE {quoted}' "  # noqa: S608  # nosec B608
            f"WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '{db}') \\gexec"
        )
        statements.append(f"REVOKE ALL ON DATABASE {quoted} FROM PUBLIC;")
    for group in _GROUP_ROLES:
        quoted = _quote_ident(group)
        statements.append(
            f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{group}') "  # nosec B608
            f"THEN CREATE ROLE {quoted} NOLOGIN; END IF; END $$;"
        )
    guacamole_logins: list[str] = []
    for binding in sorted(settings.workload_bindings, key=lambda item: (item.duty, item.login)):
        _append_binding_statements(statements, binding, databases, scram_verifiers, guacamole_logins)

    _append_database_ownership_statements(statements, settings, guacamole_logins)
    return statements


@dataclass(frozen=True)
class PrivilegeViolation:
    """One sanitized privilege-boundary violation without secret values."""

    login: str
    database: str
    reason: str


def _query_flagged(cursor: DutyCursor, query: str, params: Sequence[str] | None = None) -> bool:
    """Execute one boolean security query and fail closed when no row is returned."""
    cursor.execute(query, params)
    row = cursor.fetchone()
    return row is None or bool(row[0])


def _check_non_migration_and_dml(cursor: DutyCursor, login: str, duty: str, database: str) -> list[PrivilegeViolation]:
    """Check schema CREATE, provisioner DML, and SECURITY DEFINER ownership for one login."""
    found: list[PrivilegeViolation] = []
    if duty in NON_MIGRATION_DUTIES and _query_flagged(
        cursor, "SELECT has_schema_privilege(%s, 'public', 'CREATE')", [login]
    ):
        found.append(PrivilegeViolation(login, database, "non-migration login holds CREATE on public schema"))
    if duty == "provisioner_lambda" and _query_flagged(
        cursor,
        "SELECT has_table_privilege(%s, 'django_migrations', 'INSERT,UPDATE,DELETE,TRUNCATE')",
        [login],
    ):
        found.append(
            PrivilegeViolation(login, database, "provisioner login holds unexpected application DML privilege")
        )
    if duty in NON_MIGRATION_DUTIES and _query_flagged(
        cursor,
        """SELECT EXISTS (
            SELECT FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner
            WHERE r.rolname = %s AND p.prosecdef
        )""",
        [login],
    ):
        found.append(PrivilegeViolation(login, database, "non-migration login owns a SECURITY DEFINER function"))
    return found


def _check_binding_privileges(
    cursor: DutyCursor,
    binding: object,
    databases: tuple[str, ...],
) -> list[PrivilegeViolation]:
    """Check inherited admin, schema CREATE, cross-DB, DML, and SECURITY DEFINER invariants for one login."""
    login = str(binding.login)  # type: ignore[attr-defined]
    duty = str(binding.duty)  # type: ignore[attr-defined]
    database = str(binding.database)  # type: ignore[attr-defined]
    found: list[PrivilegeViolation] = []
    if _query_flagged(
        cursor,
        """SELECT EXISTS (
            SELECT FROM pg_roles r WHERE pg_has_role(%s, r.oid, 'MEMBER')
            AND (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls)
        )""",
        [login],
    ):
        found.append(PrivilegeViolation(login, database, "unexpected inherited administrative role attribute"))
    for other_db in databases:
        if other_db != database and _query_flagged(
            cursor, "SELECT has_database_privilege(%s, %s, 'CONNECT,CREATE,TEMPORARY')", [login, other_db]
        ):
            found.append(PrivilegeViolation(login, other_db, "cross-database privilege is not denied"))
    found.extend(_check_non_migration_and_dml(cursor, login, duty, database))
    return found


def verify_effective_privileges(cursor: DutyCursor, settings: DatabaseSettings) -> list[PrivilegeViolation]:
    """Check effective PostgreSQL privileges across every workload login and sibling database."""
    databases = (
        settings.application_database,
        settings.policy_database,
        settings.identity_database,
        settings.remote_access_database,
    )
    violations: list[PrivilegeViolation] = []
    for binding in sorted(settings.workload_bindings, key=lambda item: (item.duty, item.login)):
        violations.extend(_check_binding_privileges(cursor, binding, databases))
    if _query_flagged(cursor, "SELECT has_schema_privilege('public', 'public', 'CREATE')"):
        violations.append(PrivilegeViolation("PUBLIC", "*", "PUBLIC retains CREATE privilege on public schema"))
    return violations


def _db_privilege_checks_sql(db: str, settings: DatabaseSettings) -> list[str]:
    """Build per-database PUBLIC and workload-login effective-privilege SQL assertions."""
    _quote_ident(db)
    lines = [
        f"\\connect {db}",
        f"SELECT 'PUBLIC:{db}:schema_create' WHERE has_schema_privilege('public', 'public', 'CREATE');",
        (
            f"SELECT 'PUBLIC:{db}:func_exec' WHERE EXISTS ("  # noqa: S608  # nosec B608
            "SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND has_function_privilege('public', p.oid, 'EXECUTE'));"
        ),
        (
            f"SELECT 'PUBLIC:{db}:default_acl' WHERE EXISTS ("  # noqa: S608  # nosec B608
            "SELECT FROM pg_default_acl d, unnest(d.defaclacl) AS acl "
            "WHERE acl::text LIKE '=%');"
        ),
    ]
    for binding in sorted(settings.workload_bindings, key=lambda item: (item.duty, item.login)):
        if binding.duty in NON_MIGRATION_DUTIES:
            lines.extend(
                [
                    (
                        f"SELECT '{binding.login}:{db}:schema_create' WHERE "
                        f"has_schema_privilege('{binding.login}', 'public', 'CREATE');"
                    ),
                    (
                        f"SELECT '{binding.login}:{db}:secdef_owner' WHERE EXISTS ("  # noqa: S608  # nosec B608
                        "SELECT FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner "
                        f"WHERE r.rolname = '{binding.login}' AND p.prosecdef);"
                    ),
                ]
            )
        if binding.duty == "provisioner_lambda" and db == settings.application_database:
            lines.append(
                f"SELECT '{binding.login}:{db}:app_dml' WHERE "
                "to_regclass('public.django_migrations') IS NOT NULL AND "
                f"has_table_privilege('{binding.login}', 'django_migrations', 'INSERT,UPDATE,DELETE,TRUNCATE');"
            )
    return lines


def build_privilege_verification_sql(settings: DatabaseSettings) -> str:
    """Build a read-only psql script emitting one line per effective-privilege violation."""
    databases = (
        settings.application_database,
        settings.policy_database,
        settings.identity_database,
        settings.remote_access_database,
    )
    lines: list[str] = []
    for binding in sorted(settings.workload_bindings, key=lambda item: (item.duty, item.login)):
        _quote_ident(binding.login)
        _quote_ident(binding.database)
        lines.append(
            f"SELECT '{binding.login}:admin_attr' WHERE EXISTS ("  # noqa: S608  # nosec B608
            f"SELECT FROM pg_roles r WHERE pg_has_role('{binding.login}', r.oid, 'MEMBER') "
            "AND (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls));"
        )
        for other_db in databases:
            if other_db == binding.database:
                continue
            _quote_ident(other_db)
            lines.append(
                f"SELECT '{binding.login}:cross_db:{other_db}' WHERE "
                f"has_database_privilege('{binding.login}', '{other_db}', 'CONNECT,CREATE,TEMPORARY');"
            )
    for db in databases:
        lines.extend(_db_privilege_checks_sql(db, settings))
    return "\n".join(lines) + "\n"
