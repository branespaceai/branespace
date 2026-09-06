from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    MIGRATION_TABLE,
    applied_migrations,
    connect_database,
    database_path,
    initialize_database,
    load_migrations,
    run_migrations,
)
from tests.support.substrate.database import (
    expected_migration_versions,
)


class DatabaseSchemaTests(unittest.TestCase):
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
                    "agent_run_function_tool_preset_bindings",
                    "agent_run_model_only_composition_preset_default",
                    "agent_run_model_only_composition_presets",
                    "agent_run_sequential_composition_preset_default",
                    "agent_run_sequential_composition_presets",
                    "agent_run_sequential_computer_operation_approvals",
                    "agent_run_sequential_computer_operations",
                    "agent_run_sequential_delegations",
                    "agent_run_sequential_move_prefixes",
                    "agent_run_sequential_supervised_challenges",
                    "agent_tool_operation_approvals",
                    "branes",
                    "connection_defaults",
                    "connections",
                    "conversation_agent_session_content_deletions",
                    "conversation_agent_sessions",
                    "conversation_agent_turn_attachments",
                    "conversation_agent_turns",
                    "computer_execution_operations",
                    "computer_execution_physical_resource_reservations",
                    "computer_supervised_authorities",
                    "computer_supervised_challenges",
                    "events",
                    "jobs",
                    "local_shell_browser_bindings",
                    "memory_revectorization_job_authorizations",
                    "model_embedding_target_preset_default",
                    "model_embedding_target_presets",
                    "moves",
                    "permission_grants",
                    "plugin_domain_record_corpus_events",
                    "plugin_domain_record_corpus_revision",
                    "plugin_domain_record_current",
                    "plugin_lifecycle",
                    "plugin_registry_source_trusted_keys",
                    "plugin_registry_sources",
                    "command_idempotency",
                    "relation_adjacency",
                    "relation_participants",
                    "relations",
                    "relevance_host_projection_coordination",
                    "relevance_query_operations",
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

    def test_relevance_query_operations_separate_readiness_and_query_custody(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(relevance_query_operations)")
                }
                indexes = {
                    row["name"]
                    for row in connection.execute("PRAGMA index_list(relevance_query_operations)")
                }

            self.assertIn("operation_kind", columns)
            self.assertIn("route_key_digest", columns)
            self.assertIn("operation_nonce", columns)
            self.assertIn("relevance_query_operations_active_route_idx", indexes)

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


if __name__ == "__main__":
    unittest.main()
