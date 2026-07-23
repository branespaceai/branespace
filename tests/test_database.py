from __future__ import annotations

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_BUSY_TIMEOUT_MS,
    DEFAULT_DB_FILENAME,
    MIGRATION_TABLE,
    Migration,
    MigrationError,
    applied_migrations,
    configure_writable_database_connection,
    connect_database,
    connect_existing_database,
    connect_readonly_database,
    database_path,
    initialize_database,
    load_migrations,
    run_migrations,
)


class DatabaseInitializationTests(unittest.TestCase):
    def test_initialize_database_creates_sqlite_file_with_pragmas(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            db_path = initialize_database(app_home)

            self.assertEqual(db_path, app_home / "data" / DEFAULT_DB_FILENAME)
            self.assertTrue(db_path.is_file())
            with closing(connect_database(db_path)) as connection:
                foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()[0]
                journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]

            self.assertEqual(foreign_keys, 1)
            self.assertEqual(journal_mode.lower(), "delete")

    def test_database_connection_sets_busy_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"

            with closing(connect_database(db_path)) as connection:
                busy_timeout = connection.execute("PRAGMA busy_timeout").fetchone()[0]

            self.assertEqual(busy_timeout, DATABASE_BUSY_TIMEOUT_MS)

    def test_connect_existing_database_does_not_create_missing_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "missing.sqlite3"

            with self.assertRaises(sqlite3.Error):
                connect_existing_database(db_path)

            self.assertFalse(db_path.exists())

    def test_connect_existing_database_converts_recoverable_wal_without_data_loss(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "existing.sqlite3"
            wal_writer = (
                "import os, sqlite3, sys\n"
                "connection = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
                "connection.execute('PRAGMA journal_mode = WAL')\n"
                "connection.execute('PRAGMA wal_autocheckpoint = 0')\n"
                "connection.execute('CREATE TABLE records (value TEXT NOT NULL)')\n"
                "connection.execute(\"INSERT INTO records (value) VALUES ('preserved')\")\n"
                "os._exit(0)\n"
            )
            subprocess.run(
                [sys.executable, "-c", wal_writer, str(db_path)],
                check=True,
            )

            self.assertTrue(Path(f"{db_path}-wal").exists())
            self.assertTrue(Path(f"{db_path}-shm").exists())

            with closing(connect_existing_database(db_path)) as connection:
                converted_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
                rows = connection.execute("SELECT value FROM records").fetchall()

            self.assertEqual(converted_mode.lower(), "delete")
            self.assertEqual([row["value"] for row in rows], ["preserved"])
            self.assertFalse(Path(f"{db_path}-wal").exists())
            self.assertFalse(Path(f"{db_path}-shm").exists())

    def test_connect_database_fails_closed_when_wal_transition_is_locked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "locked.sqlite3"
            with closing(sqlite3.connect(db_path, isolation_level=None)) as writer:
                writer.execute("PRAGMA journal_mode = WAL")
                writer.execute("CREATE TABLE records (value TEXT NOT NULL)")
                writer.execute("INSERT INTO records (value) VALUES ('committed')")
                writer.execute("BEGIN IMMEDIATE")
                writer.execute("INSERT INTO records (value) VALUES ('uncommitted')")

                with (
                    patch(
                        "branespace.data_layer.sqlite.database.manager.DATABASE_BUSY_TIMEOUT_MS",
                        20,
                    ),
                    self.assertRaisesRegex(sqlite3.OperationalError, "locked"),
                ):
                    connect_database(db_path)

                writer.execute("ROLLBACK")

            with closing(connect_database(db_path)) as connection:
                journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
                rows = connection.execute("SELECT value FROM records").fetchall()

            self.assertEqual(journal_mode.lower(), "delete")
            self.assertEqual([row["value"] for row in rows], ["committed"])

    def test_readonly_database_connection_uses_sqlite_locking(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "readonly.sqlite3"
            with closing(connect_database(db_path)) as connection:
                connection.execute("CREATE TABLE records (value TEXT NOT NULL)")

            sqlite_connect = sqlite3.connect
            with (
                patch(
                    "branespace.data_layer.sqlite.database.manager.sqlite3.connect",
                    wraps=sqlite_connect,
                ) as connect,
                closing(connect_readonly_database(db_path)) as connection,
            ):
                connection.execute("SELECT value FROM records").fetchall()
                busy_timeout = connection.execute("PRAGMA busy_timeout").fetchone()[0]

            uri = connect.call_args.args[0]
            self.assertEqual(uri, f"{db_path.resolve().as_uri()}?mode=ro")
            self.assertNotIn("immutable=1", uri)
            self.assertEqual(busy_timeout, DATABASE_BUSY_TIMEOUT_MS)

    def test_readonly_database_connection_honors_exclusive_writer_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "locked-read.sqlite3"
            with closing(connect_database(db_path)) as writer:
                writer.execute("CREATE TABLE records (value TEXT NOT NULL)")
                writer.execute("INSERT INTO records (value) VALUES ('committed')")
                writer.execute("BEGIN EXCLUSIVE")
                writer.execute("INSERT INTO records (value) VALUES ('uncommitted')")

                with (
                    patch(
                        "branespace.data_layer.sqlite.database.manager.DATABASE_BUSY_TIMEOUT_MS",
                        20,
                    ),
                    closing(connect_readonly_database(db_path)) as reader,
                    self.assertRaisesRegex(
                        sqlite3.OperationalError,
                        "locked",
                    ),
                ):
                    reader.execute("SELECT value FROM records").fetchall()

                writer.execute("ROLLBACK")

            with closing(connect_readonly_database(db_path)) as reader:
                rows = reader.execute("SELECT value FROM records").fetchall()

            self.assertEqual([row["value"] for row in rows], ["committed"])

    def test_writable_configuration_rejects_unexpected_journal_mode(self) -> None:
        connection = Mock(spec=sqlite3.Connection)
        busy_timeout_result = Mock()
        foreign_keys_result = Mock()
        journal_mode_result = Mock()
        journal_mode_result.fetchone.return_value = ("wal",)
        connection.execute.side_effect = (
            busy_timeout_result,
            foreign_keys_result,
            journal_mode_result,
        )

        with self.assertRaisesRegex(
            sqlite3.DatabaseError,
            "required journal mode DELETE.*reported 'WAL'",
        ):
            configure_writable_database_connection(connection)

    def test_initialize_database_creates_kernel_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                migrations = applied_migrations(connection)

            self.assertEqual(
                tables,
                {
                    MIGRATION_TABLE,
                    "branes",
                    "connection_defaults",
                    "connections",
                    "computer_execution_operations",
                    "computer_supervised_authorities",
                    "computer_supervised_challenges",
                    "events",
                    "jobs",
                    "memory_revectorization_job_authorizations",
                    "moves",
                    "permission_grants",
                    "plugin_lifecycle",
                    "command_idempotency",
                    "relation_adjacency",
                    "relation_participants",
                    "relations",
                    "runs",
                    "scoped_permission_grants",
                    "settings",
                },
            )
            self.assertEqual(
                [migration.version for migration in migrations],
                expected_migration_versions(),
            )

    def test_relation_schema_supports_weighted_versioned_generic_targets(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                relation_columns = {
                    row["name"]: row
                    for row in connection.execute("PRAGMA table_info(relations)").fetchall()
                }
                participant_columns = {
                    row["name"]: row
                    for row in connection.execute(
                        "PRAGMA table_info(relation_participants)"
                    ).fetchall()
                }

            self.assertIn("weight", relation_columns)
            self.assertIn("schema_version", relation_columns)
            self.assertIn("target_type", participant_columns)
            self.assertIn("target_id", participant_columns)
            self.assertNotIn("brane_id", participant_columns)

    def test_relation_adjacency_schema_supports_cursor_windows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                adjacency_columns = {
                    row["name"]: row
                    for row in connection.execute("PRAGMA table_info(relation_adjacency)")
                }
                adjacency_indexes = {
                    row["name"]
                    for row in connection.execute("PRAGMA index_list(relation_adjacency)")
                }

            self.assertEqual(
                set(adjacency_columns),
                {
                    "anchor_target_type",
                    "anchor_target_id",
                    "relation_type",
                    "source_event_sequence",
                    "relation_id",
                    "peer_role",
                    "peer_target_type",
                    "peer_target_id",
                    "relation_created_at",
                    "source_event_id",
                },
            )
            self.assertIn("relation_adjacency_anchor_cursor_idx", adjacency_indexes)

    def test_relation_adjacency_migration_backfills_existing_relations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "branespace.sqlite3"
            migrations = load_migrations()

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, migrations[:7])
                connection.execute(
                    """
                    INSERT INTO events (sequence, id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (1, "event-relation-1", "kernel.relation.created", "user", "test", "{}"),
                )
                connection.execute(
                    """
                    INSERT INTO relations (id, relation_type, source_event_id, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        "relation-1",
                        "core.test.related",
                        "event-relation-1",
                        "2026-07-08T12:00:00Z",
                    ),
                )
                connection.executemany(
                    """
                    INSERT INTO relation_participants (
                        relation_id,
                        position,
                        role,
                        target_type,
                        target_id
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        ("relation-1", 1, "source", "event", "event-source"),
                        ("relation-1", 2, "target", "event", "event-target"),
                    ),
                )
                connection.commit()

                run_migrations(connection, migrations[:8])
                rows = connection.execute(
                    """
                    SELECT
                        anchor_target_id,
                        peer_role,
                        peer_target_id,
                        source_event_sequence,
                        relation_id
                    FROM relation_adjacency
                    ORDER BY anchor_target_id, peer_target_id
                    """
                ).fetchall()

            self.assertEqual(len(rows), 2)
            self.assertEqual(
                {
                    (row["anchor_target_id"], row["peer_role"], row["peer_target_id"])
                    for row in rows
                },
                {
                    ("event-source", "target", "event-target"),
                    ("event-target", "source", "event-source"),
                },
            )
            self.assertEqual({row["source_event_sequence"] for row in rows}, {1})
            self.assertEqual({row["relation_id"] for row in rows}, {"relation-1"})

    def test_initialize_database_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            initialize_database(app_home)
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                migrations = applied_migrations(connection)

            self.assertEqual(len(migrations), len(expected_migration_versions()))
            self.assertEqual(
                [migration.version for migration in migrations],
                expected_migration_versions(),
            )

    def test_command_idempotency_schema_rejects_invalid_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                valid_values = {
                    "command_name": "kernel.capability_invocations.invoke",
                    "command_origin": "local.http",
                    "authority_scope": "app_home:/tmp/branespace",
                    "profile_namespace": "",
                    "caller_plugin_id": "",
                    "capability_name": "",
                    "requested_provider_id": "",
                    "idempotency_key": "request-1",
                    "request_digest": f"sha256:{'a' * 64}",
                    "state": "in_progress",
                    "selected_provider_id": "",
                    "invocation_id": "",
                    "trace_event_id": "",
                    "trace_event_sequence": None,
                    "failure_category": "",
                    "failure_reason": "",
                    "created_at": "2026-06-24T10:00:00Z",
                    "updated_at": "2026-06-24T10:00:00Z",
                    "expires_at": "2026-06-25T10:00:00Z",
                }
                insert_sql = """
                    INSERT INTO command_idempotency (
                        command_name,
                        command_origin,
                        authority_scope,
                        profile_namespace,
                        caller_plugin_id,
                        capability_name,
                        requested_provider_id,
                        idempotency_key,
                        request_digest,
                        state,
                        selected_provider_id,
                        invocation_id,
                        trace_event_id,
                        trace_event_sequence,
                        failure_category,
                        failure_reason,
                        created_at,
                        updated_at,
                        expires_at
                    )
                    VALUES (
                        :command_name,
                        :command_origin,
                        :authority_scope,
                        :profile_namespace,
                        :caller_plugin_id,
                        :capability_name,
                        :requested_provider_id,
                        :idempotency_key,
                        :request_digest,
                        :state,
                        :selected_provider_id,
                        :invocation_id,
                        :trace_event_id,
                        :trace_event_sequence,
                        :failure_category,
                        :failure_reason,
                        :created_at,
                        :updated_at,
                        :expires_at
                    )
                """
                invalid_writes = (
                    ("command name must not be padded", {"command_name": " padded.command "}),
                    (
                        "profile namespace must be a lowercase dotted identifier",
                        {"profile_namespace": "Agent.run.v1"},
                    ),
                    (
                        "profile namespace segments must start with a letter",
                        {"profile_namespace": "agent.1run.v1"},
                    ),
                    (
                        "profile namespace must be bounded",
                        {"profile_namespace": "a" * 256},
                    ),
                    (
                        "profile namespace must not contain an embedded NUL",
                        {"profile_namespace": "agent.run\x00PRIVATE.v1"},
                    ),
                    ("state must be supported", {"state": "unknown"}),
                    ("idempotency key must not be blank", {"idempotency_key": "   "}),
                    ("digest must not be short", {"request_digest": f"sha256:{'a' * 63}"}),
                    ("digest must be lowercase", {"request_digest": f"sha256:{'A' * 64}"}),
                    ("digest must be hex", {"request_digest": f"sha256:{'g' * 64}"}),
                    (
                        "trace event sequence must be positive",
                        {"trace_event_id": "event-1", "trace_event_sequence": 0},
                    ),
                    (
                        "trace event sequence must reject real values",
                        {"trace_event_id": "event-1", "trace_event_sequence": 1.5},
                    ),
                    (
                        "trace event sequence must reject numeric text values",
                        {"trace_event_id": "event-1", "trace_event_sequence": "1.5"},
                    ),
                    (
                        "trace event sequence must reject integer text values",
                        {"trace_event_id": "event-1", "trace_event_sequence": "1"},
                    ),
                    (
                        "trace event sequence must reject text values",
                        {"trace_event_id": "event-1", "trace_event_sequence": "abc"},
                    ),
                    (
                        "trace event id requires sequence",
                        {"trace_event_id": "event-1", "trace_event_sequence": None},
                    ),
                    (
                        "trace event sequence requires id",
                        {"trace_event_id": "", "trace_event_sequence": 1},
                    ),
                    (
                        "failure category must be bounded",
                        {"failure_category": "c" * 65},
                    ),
                    (
                        "failure category must reject spaces",
                        {"failure_category": "provider error"},
                    ),
                    (
                        "failure category must reject uppercase",
                        {"failure_category": "ProviderError"},
                    ),
                    (
                        "failure category must reject source paths",
                        {"failure_category": "/tmp/plugin.py"},
                    ),
                    (
                        "failure category must reject secret-shaped text",
                        {"failure_category": "secret=abc"},
                    ),
                    (
                        "failure category must reject leading dot",
                        {"failure_category": ".hidden"},
                    ),
                    (
                        "failure category must reject numeric text",
                        {"failure_category": "123"},
                    ),
                    (
                        "failure category must reject direct numeric values",
                        {"failure_category": 123},
                    ),
                    (
                        "failure reason must be bounded",
                        {"failure_reason": "r" * 257},
                    ),
                    (
                        "failure reason must reject spaces",
                        {"failure_reason": "provider error"},
                    ),
                    (
                        "failure reason must reject uppercase",
                        {"failure_reason": "ProviderError"},
                    ),
                    (
                        "failure reason must reject source paths",
                        {"failure_reason": "/tmp/plugin.py"},
                    ),
                    (
                        "failure reason must reject secret-shaped text",
                        {"failure_reason": "secret=abc"},
                    ),
                    (
                        "failure reason must reject leading dot",
                        {"failure_reason": ".hidden"},
                    ),
                    (
                        "failure reason must reject numeric text",
                        {"failure_reason": "123"},
                    ),
                    (
                        "failure reason must reject direct numeric values",
                        {"failure_reason": 123},
                    ),
                )

                for index, (label, overrides) in enumerate(invalid_writes, start=1):
                    values = valid_values | {"idempotency_key": f"request-{index}"} | overrides
                    with self.subTest(label=label), self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(insert_sql, values)

    def test_old_pre_squash_migration_history_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            retired_migration = Migration(
                version="9000",
                name="events",
                sql="SELECT 1;",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [retired_migration])
                with self.assertRaisesRegex(MigrationError, "unexpected migration 9000"):
                    run_migrations(connection, load_migrations())

                migrations = applied_migrations(connection)

            self.assertEqual([migration.version for migration in migrations], ["9000"])

    def test_brane_relation_schema_rejects_invalid_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                event_id = seed_event(connection)
                connection.execute(
                    """
                    INSERT INTO branes (id, brane_type, source_event_id)
                    VALUES (?, ?, ?)
                    """,
                    ("brane-1", "core.message", event_id),
                )
                connection.execute(
                    """
                    INSERT INTO relations (id, relation_type, source_event_id)
                    VALUES (?, ?, ?)
                    """,
                    ("relation-1", "derived_from", event_id),
                )

                invalid_writes = (
                    (
                        "brane id must not be null",
                        """
                        INSERT INTO branes (id, brane_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        (None, "core.message", event_id),
                    ),
                    (
                        "brane id must not be blank",
                        """
                        INSERT INTO branes (id, brane_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        ("   ", "core.message", event_id),
                    ),
                    (
                        "brane id must not be padded",
                        """
                        INSERT INTO branes (id, brane_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        (" brane-padded-id ", "core.message", event_id),
                    ),
                    (
                        "brane type must not be blank",
                        """
                        INSERT INTO branes (id, brane_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        ("brane-blank-type", "   ", event_id),
                    ),
                    (
                        "brane type must not be padded",
                        """
                        INSERT INTO branes (id, brane_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        ("brane-padded-type", " core.message ", event_id),
                    ),
                    (
                        "relation id must not be null",
                        """
                        INSERT INTO relations (id, relation_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        (None, "derived_from", event_id),
                    ),
                    (
                        "relation id must not be blank",
                        """
                        INSERT INTO relations (id, relation_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        ("   ", "derived_from", event_id),
                    ),
                    (
                        "relation id must not be padded",
                        """
                        INSERT INTO relations (id, relation_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        (" relation-padded-id ", "derived_from", event_id),
                    ),
                    (
                        "relation type must not be blank",
                        """
                        INSERT INTO relations (id, relation_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        ("relation-blank-type", "   ", event_id),
                    ),
                    (
                        "relation type must not be padded",
                        """
                        INSERT INTO relations (id, relation_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        ("relation-padded-type", " derived_from ", event_id),
                    ),
                    (
                        "participant role must not be blank",
                        """
                        INSERT INTO relation_participants (
                            relation_id,
                            position,
                            role,
                            target_type,
                            target_id
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        ("relation-1", 1, "   ", "brane", "brane-1"),
                    ),
                    (
                        "participant role must not be padded",
                        """
                        INSERT INTO relation_participants (
                            relation_id,
                            position,
                            role,
                            target_type,
                            target_id
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        ("relation-1", 1, " source ", "brane", "brane-1"),
                    ),
                    (
                        "participant target type must be supported",
                        """
                        INSERT INTO relation_participants (
                            relation_id,
                            position,
                            role,
                            target_type,
                            target_id
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        ("relation-1", 1, "source", "unsupported", "target-1"),
                    ),
                    (
                        "participant target id must not be padded",
                        """
                        INSERT INTO relation_participants (
                            relation_id,
                            position,
                            role,
                            target_type,
                            target_id
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        ("relation-1", 1, "source", "event", " event-1 "),
                    ),
                    (
                        "participant target id must not be blank",
                        """
                        INSERT INTO relation_participants (
                            relation_id,
                            position,
                            role,
                            target_type,
                            target_id
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        ("relation-1", 1, "source", "event", "   "),
                    ),
                )

                for label, sql, parameters in invalid_writes:
                    with self.subTest(label=label), self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(sql, parameters)

    def test_runtime_schema_rejects_invalid_direct_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO jobs (id, job_type, state, payload_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    ("job-1", "user.request", "queued", "{}"),
                )
                connection.execute(
                    """
                    INSERT INTO runs (id, job_id, state)
                    VALUES (?, ?, ?)
                    """,
                    ("run-1", "job-1", "queued"),
                )

                invalid_writes = (
                    (
                        "job id must not be null",
                        """
                        INSERT INTO jobs (id, job_type, state, payload_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        (None, "user.request", "queued", "{}"),
                    ),
                    (
                        "job id must not be blank",
                        """
                        INSERT INTO jobs (id, job_type, state, payload_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        ("   ", "user.request", "queued", "{}"),
                    ),
                    (
                        "job id must not be padded",
                        """
                        INSERT INTO jobs (id, job_type, state, payload_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        (" job-padded-id ", "user.request", "queued", "{}"),
                    ),
                    (
                        "job type must not be padded",
                        """
                        INSERT INTO jobs (id, job_type, state, payload_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        ("job-padded-type", " user.request ", "queued", "{}"),
                    ),
                    (
                        "run id must not be null",
                        """
                        INSERT INTO runs (id, job_id, state)
                        VALUES (?, ?, ?)
                        """,
                        (None, "job-1", "queued"),
                    ),
                    (
                        "run id must not be blank",
                        """
                        INSERT INTO runs (id, job_id, state)
                        VALUES (?, ?, ?)
                        """,
                        ("   ", "job-1", "queued"),
                    ),
                    (
                        "run id must not be padded",
                        """
                        INSERT INTO runs (id, job_id, state)
                        VALUES (?, ?, ?)
                        """,
                        (" run-padded-id ", "job-1", "queued"),
                    ),
                    (
                        "move id must not be null",
                        """
                        INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (None, "run-1", 1, "capability.request", "pending", "{}"),
                    ),
                    (
                        "move id must not be padded",
                        """
                        INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (" move-padded-id ", "run-1", 1, "capability.request", "pending", "{}"),
                    ),
                    (
                        "move type must not be padded",
                        """
                        INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        ("move-padded-type", "run-1", 1, " capability.request ", "pending", "{}"),
                    ),
                    (
                        "move id must not be blank",
                        """
                        INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        ("   ", "run-1", 1, "capability.request", "pending", "{}"),
                    ),
                )

                for label, sql, parameters in invalid_writes:
                    with self.subTest(label=label), self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(sql, parameters)

    def test_plugin_lifecycle_schema_rejects_invalid_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                valid_insert = """
                    INSERT INTO plugin_lifecycle (
                        plugin_id,
                        name,
                        version,
                        state,
                        source_root,
                        manifest_path
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                """
                connection.execute(
                    valid_insert,
                    (
                        "ai.branespace.fixture.valid",
                        "Fixture",
                        "0.1.0",
                        "installed",
                        "/fixture/plugins",
                        "/fixture/plugins/fixture/plugin.json",
                    ),
                )
                invalid_writes = (
                    (
                        "plugin id must not be null",
                        valid_insert,
                        (
                            None,
                            "Fixture",
                            "0.1.0",
                            "installed",
                            "/fixture/plugins",
                            "/fixture/plugins/fixture/plugin.json",
                        ),
                    ),
                    (
                        "plugin id must not be blank",
                        valid_insert,
                        (
                            "   ",
                            "Fixture",
                            "0.1.0",
                            "installed",
                            "/fixture/plugins",
                            "/fixture/plugins/fixture/plugin.json",
                        ),
                    ),
                    (
                        "plugin id must not be padded",
                        valid_insert,
                        (
                            " ai.branespace.fixture.padded ",
                            "Fixture",
                            "0.1.0",
                            "installed",
                            "/fixture/plugins",
                            "/fixture/plugins/fixture/plugin.json",
                        ),
                    ),
                    (
                        "plugin lifecycle state must be durable only",
                        valid_insert,
                        (
                            "ai.branespace.fixture.activated",
                            "Fixture",
                            "0.1.0",
                            "activated",
                            "/fixture/plugins",
                            "/fixture/plugins/fixture/plugin.json",
                        ),
                    ),
                    (
                        "plugin lifecycle state must not be source discovered",
                        valid_insert,
                        (
                            "ai.branespace.fixture.source",
                            "Fixture",
                            "0.1.0",
                            "source_discovered",
                            "/fixture/plugins",
                            "/fixture/plugins/fixture/plugin.json",
                        ),
                    ),
                    (
                        "manifest path must not be padded",
                        valid_insert,
                        (
                            "ai.branespace.fixture.path",
                            "Fixture",
                            "0.1.0",
                            "installed",
                            "/fixture/plugins",
                            " /fixture/plugins/fixture/plugin.json ",
                        ),
                    ),
                )

                for label, sql, parameters in invalid_writes:
                    with self.subTest(label=label), self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(sql, parameters)

    def test_json_columns_reject_invalid_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                invalid_writes = (
                    (
                        "event payload must be valid JSON object",
                        """
                        INSERT INTO events (id, event_type, source, payload_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        ("event-bad-json", "kernel.test", "test", "not-json"),
                    ),
                    (
                        "event payload must not be JSON array",
                        """
                        INSERT INTO events (id, event_type, source, payload_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        ("event-array", "kernel.test", "test", "[]"),
                    ),
                    (
                        "setting value must be valid JSON",
                        """
                        INSERT INTO settings (scope_type, scope_id, key, value_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        ("global", "default", "bad-json", "not-json"),
                    ),
                    (
                        "job payload must be valid JSON object",
                        """
                        INSERT INTO jobs (id, job_type, state, payload_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        ("job-bad-json", "user.request", "queued", "not-json"),
                    ),
                    (
                        "job payload must not be JSON scalar",
                        """
                        INSERT INTO jobs (id, job_type, state, payload_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        ("job-scalar", "user.request", "queued", "1"),
                    ),
                )

                connection.execute(
                    """
                    INSERT INTO jobs (id, job_type, state, payload_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    ("job-1", "user.request", "queued", "{}"),
                )
                connection.execute(
                    """
                    INSERT INTO runs (id, job_id, state)
                    VALUES (?, ?, ?)
                    """,
                    ("run-1", "job-1", "queued"),
                )

                invalid_writes += (
                    (
                        "move payload must be valid JSON object",
                        """
                        INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        ("move-bad-json", "run-1", 1, "capability.request", "pending", "not-json"),
                    ),
                    (
                        "move payload must not be JSON array",
                        """
                        INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        ("move-array", "run-1", 1, "capability.request", "pending", "[]"),
                    ),
                )

                for label, sql, parameters in invalid_writes:
                    with self.subTest(label=label), self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(sql, parameters)

    def test_event_sequence_must_be_positive_at_database_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                for sequence in (0, -1):
                    with self.subTest(sequence=sequence), self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(
                            """
                            INSERT INTO events (
                                sequence,
                                id,
                                event_type,
                                source,
                                payload_json
                            )
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (
                                sequence,
                                f"event-{sequence}",
                                "kernel.test",
                                "test",
                                "{}",
                            ),
                        )

    def test_migration_checksum_mismatch_fails_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            first = Migration(
                version="9999",
                name="custom",
                sql="CREATE TABLE custom_table (id INTEGER PRIMARY KEY);",
            )
            changed = Migration(
                version="9999",
                name="custom",
                sql="CREATE TABLE custom_table (id INTEGER PRIMARY KEY, value TEXT);",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [first])
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [changed])

    def test_migration_name_mismatch_fails_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            first = Migration(
                version="9999",
                name="custom",
                sql="CREATE TABLE custom_table (id INTEGER PRIMARY KEY);",
            )
            renamed = Migration(
                version="9999",
                name="renamed",
                sql="CREATE TABLE custom_table (id INTEGER PRIMARY KEY);",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [first])
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [renamed])

    def test_migration_versions_must_be_zero_padded_digits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            migration = Migration(
                version="1",
                name="unpadded",
                sql="CREATE TABLE unpadded_table (id INTEGER PRIMARY KEY);",
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [migration])

                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                migrations = applied_migrations(connection)

            self.assertEqual(tables, {MIGRATION_TABLE})
            self.assertEqual(migrations, ())

    def test_migrations_are_applied_in_version_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            first = Migration(
                version="0001",
                name="first",
                sql="CREATE TABLE order_log (value TEXT NOT NULL);",
            )
            second = Migration(
                version="0002",
                name="second",
                sql="INSERT INTO order_log (value) VALUES ('second');",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [second, first])
                versions = [migration.version for migration in applied_migrations(connection)]
                values = [row[0] for row in connection.execute("SELECT value FROM order_log")]

            self.assertEqual(versions, ["0001", "0002"])
            self.assertEqual(values, ["second"])

    def test_migration_versions_sort_numerically_after_four_digits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            before_rollover = Migration(
                version="9999",
                name="before_rollover",
                sql="CREATE TABLE high_version_order_log (value TEXT NOT NULL);",
            )
            after_rollover = Migration(
                version="10000",
                name="after_rollover",
                sql="INSERT INTO high_version_order_log (value) VALUES ('after');",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [after_rollover, before_rollover])
                versions = [migration.version for migration in applied_migrations(connection)]
                values = [
                    row[0] for row in connection.execute("SELECT value FROM high_version_order_log")
                ]

            self.assertEqual(versions, ["9999", "10000"])
            self.assertEqual(values, ["after"])

    def test_duplicate_migration_versions_fail_before_applying_anything(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            first = Migration(
                version="0001",
                name="first",
                sql="CREATE TABLE first_table (id INTEGER PRIMARY KEY);",
            )
            duplicate = Migration(
                version="0001",
                name="duplicate",
                sql="CREATE TABLE duplicate_table (id INTEGER PRIMARY KEY);",
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [first, duplicate])

                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                migrations = applied_migrations(connection)

            self.assertEqual(tables, {MIGRATION_TABLE})
            self.assertEqual(migrations, ())

    def test_failed_migration_rolls_back_schema_and_ledger_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            failing = Migration(
                version="0001",
                name="failing",
                sql="""
                CREATE TABLE should_not_survive (id INTEGER PRIMARY KEY);
                SELECT * FROM missing_table;
                """,
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [failing])

                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                migrations = applied_migrations(connection)

            self.assertEqual(tables, {MIGRATION_TABLE})
            self.assertEqual(migrations, ())

    def test_migration_sql_must_not_manage_transactions(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            migration = Migration(
                version="0001",
                name="transaction_control",
                sql="BEGIN; CREATE TABLE unsafe_table (id INTEGER PRIMARY KEY); COMMIT;",
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [migration])

                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }

            self.assertEqual(tables, {MIGRATION_TABLE})


def seed_event(connection) -> str:
    connection.execute(
        """
        INSERT INTO events (id, event_type, source, payload_json)
        VALUES (?, ?, ?, ?)
        """,
        ("event-1", "kernel.test", "test", "{}"),
    )
    return "event-1"


def expected_migration_versions() -> list[str]:
    return [migration.version for migration in load_migrations()]


if __name__ == "__main__":
    unittest.main()
