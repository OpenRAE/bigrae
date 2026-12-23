"""Compatibility and schema-parity proofs for the squashed migration graph (#3053)."""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from django.db import connections
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder

FIRST_PARTY_APPS = (
    "shared",
    "management",
    "mission_control",
    "workspaces",
    "cms",
    "ctf",
    "engine",
)


class _OriginalHistoryLoader(MigrationLoader):
    """Load only the un-squashed original migrations (ignoring squashed files)."""

    def load_disk(self):
        super().load_disk()
        for key, migration in list(self.disk_migrations.items()):
            if key[0] in FIRST_PARTY_APPS and migration.replaces:
                self.disk_migrations.pop(key, None)


@contextmanager
def _temp_default_sqlite(db_path: Path):
    """Temporarily bind the ``default`` connection to an isolated SQLite file."""
    orig_cfg = dict(connections.settings["default"])
    connections["default"].close()
    connections.settings["default"] = {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": str(db_path),
        "ATOMIC_REQUESTS": False,
        "AUTOCOMMIT": True,
        "CONN_MAX_AGE": 0,
        "CONN_HEALTH_CHECKS": False,
        "OPTIONS": {},
        "TIME_ZONE": "UTC",
        "USER": "",
        "PASSWORD": "",
        "HOST": "",
        "PORT": "",
    }
    if hasattr(connections._connections, "default"):
        delattr(connections._connections, "default")
    try:
        conn = connections["default"]
        conn.connect()
        yield conn
    finally:
        connections["default"].close()
        if hasattr(connections._connections, "default"):
            delattr(connections._connections, "default")
        connections.settings["default"] = orig_cfg


def _migrate_original_history(conn) -> None:
    """Apply the un-squashed 456-migration history."""
    executor = MigrationExecutor(conn)
    executor.loader = _OriginalHistoryLoader(conn, replace_migrations=False)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _introspect_sqlite_schema(db_path: Path) -> tuple[dict[str, dict[str, tuple]], set[str], set[str]]:
    with closing(sqlite3.connect(db_path)) as raw:
        tables = {
            row[0]
            for row in raw.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        columns_by_table = {
            table: {row[1]: row[2:] for row in raw.execute(f'PRAGMA table_info("{table}")').fetchall()}
            for table in sorted(tables)
        }
        indexes = {
            row[0]
            for row in raw.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_autoindex_%'"
            ).fetchall()
        }
        triggers = {row[0] for row in raw.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()}
    return columns_by_table, indexes, triggers


def test_squashed_graph_has_single_leaf_and_replacements_per_app():
    loader = MigrationLoader(None, ignore_no_migrations=True)
    for app in FIRST_PARTY_APPS:
        leaves = loader.graph.leaf_nodes(app)
        assert len(leaves) == 1, f"{app} expected 1 leaf, got {leaves}"
        replacements = [key for key in loader.replacements if key[0] == app]
        assert replacements, f"{app} has no squashed replacement migrations"


def test_fresh_install_uses_squashed_migrations_and_matches_original_schema(tmp_path: Path, django_db_blocker):
    squashed_db = tmp_path / "squashed.sqlite3"
    original_db = tmp_path / "original.sqlite3"

    with django_db_blocker.unblock():
        with _temp_default_sqlite(squashed_db) as sq_conn:
            sq_executor = MigrationExecutor(sq_conn)
            plan = sq_executor.migration_plan(sq_executor.loader.graph.leaf_nodes())
            planned_first_party = [m for m, _ in plan if m.app_label in FIRST_PARTY_APPS]
            assert sum(bool(m.replaces) for m in planned_first_party) == 15
            assert {(m.app_label, m.name) for m in planned_first_party if not m.replaces} == {
                ("cms", "0083_agent_installer_version"),
                ("cms", "0084_secret_rotation_policy_state"),
                ("cms", "0085_alter_secretrotationpolicystate_target"),
                ("ctf", "0095_remove_legacy_ctf_notifications"),
                ("engine", "0131_usage_interval"),
            }

            sq_executor.migrate(sq_executor.loader.graph.leaf_nodes())

            with sq_conn.cursor() as cursor:
                applied_shared = {
                    row[0]
                    for row in cursor.execute("SELECT name FROM django_migrations WHERE app = 'shared'").fetchall()
                }
                assert "0001_squashed_0034_delete_raesparticipantruntimerecord" in applied_shared
                head_row = cursor.execute(
                    "SELECT canonicalization_version, last_sequence FROM shared_audit_chain_head WHERE singleton = 1"
                ).fetchone()
                assert head_row == (2, 0)

        with _temp_default_sqlite(original_db) as orig_conn:
            _migrate_original_history(orig_conn)

    sq_cols, sq_indexes, sq_triggers = _introspect_sqlite_schema(squashed_db)
    orig_cols, orig_indexes, orig_triggers = _introspect_sqlite_schema(original_db)

    assert "object_version" in sq_cols["cms_agentconfig"]
    assert set(sq_cols) == set(orig_cols)
    for table in sorted(sq_cols):
        assert sq_cols[table] == orig_cols[table], f"Column mismatch on {table}"
    assert sq_indexes == orig_indexes
    assert sq_triggers == orig_triggers


def test_existing_production_state_migrates_to_squashed_state_without_data_loss(tmp_path: Path, django_db_blocker):
    db_path = tmp_path / "upgrade.sqlite3"
    with django_db_blocker.unblock():
        with _temp_default_sqlite(db_path) as orig_conn:
            _migrate_original_history(orig_conn)
            with orig_conn.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO auth_user (password, is_superuser, username, first_name, last_name, "
                    "email, is_staff, is_active, date_joined) VALUES ('x', 0, 'squash_probe', '', '', "
                    "'probe@example.com', 0, 1, '2026-01-01 00:00:00')"
                )

        with _temp_default_sqlite(db_path) as sq_conn:
            executor = MigrationExecutor(sq_conn)
            executor.migrate(executor.loader.graph.leaf_nodes())

            second_executor = MigrationExecutor(sq_conn)
            assert second_executor.migration_plan(second_executor.loader.graph.leaf_nodes()) == []

            with sq_conn.cursor() as cursor:
                user_row = cursor.execute(
                    "SELECT username, email FROM auth_user WHERE username = 'squash_probe'"
                ).fetchone()
                assert user_row == ("squash_probe", "probe@example.com")


def test_rollback_guards_refuse_discarding_committed_audit_and_principal_records(tmp_path: Path, django_db_blocker):
    db_path = tmp_path / "rollback_guard.sqlite3"
    with django_db_blocker.unblock(), _temp_default_sqlite(db_path) as conn:
        executor = MigrationExecutor(conn)
        targets = executor.loader.graph.leaf_nodes()
        executor.migrate(targets)

        with conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO shared_auditlog (entity_type, entity_id, action, actor_type, actor_id, "
                "timestamp, previous_state, new_state, context, user_agent, request_id, "
                "canonicalization_version, chain_generation, deployment_scope, entity_ref, "
                "event_id, previous_digest, record_digest, sequence) "
                "VALUES ('range', 1, 'create', 'system', NULL, '2026-01-01 00:00:00', '{}', '{}', '', '', '', "
                "2, 1, 'test', '', '00000000-0000-0000-0000-000000000001', '', 'abc', 1)"
            )

        state = executor.loader.project_state(targets)
        shared_mig = executor.loader.get_migration("shared", "0001_squashed_0034_delete_raesparticipantruntimerecord")
        with pytest.raises(IrreversibleError, match="v2 audit evidence"), conn.schema_editor(atomic=True) as editor:
            shared_mig.unapply(state, editor)

        with conn.cursor() as cursor:
            assert cursor.execute("SELECT COUNT(*) FROM shared_auditlog").fetchone()[0] == 1


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_postgres_squashed_graph_applies_cleanly_and_recognizes_applied_originals():
    conn = connections["default"]
    executor = MigrationExecutor(conn)
    assert executor.migration_plan(executor.loader.graph.leaf_nodes()) == []

    recorder = MigrationRecorder(conn)
    applied_shared = {name for app, name in recorder.applied_migrations() if app == "shared"}
    assert "0001_squashed_0034_delete_raesparticipantruntimerecord" in applied_shared
