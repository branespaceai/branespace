from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    applied_migrations,
    connect_database,
    database_path,
    initialize_database,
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
                    "agent_tool_remote_sources",
                    "branes",
                    "captured_artifact_versions",
                    "captured_file_objects",
                    "captured_model_profile_revisions",
                    "captured_routing_profile_revisions",
                    "captured_sequential_profile_revisions",
                    "captured_tool_binding_references",
                    "command_idempotency",
                    "computer_execution_operations",
                    "computer_execution_physical_resource_reservations",
                    "computer_supervised_authorities",
                    "computer_supervised_challenges",
                    "connection_defaults",
                    "connections",
                    "conversation_agent_session_content_deletions",
                    "conversation_agent_sessions",
                    "conversation_agent_turn_attachments",
                    "conversation_agent_turns",
                    "conversation_input_controls",
                    "conversation_pending_inputs",
                    "conversation_relevance_changes",
                    "conversation_relevance_messages",
                    "conversation_routing_attempts",
                    "core_history_deletion_exclusions",
                    "core_storage_history_receipts",
                    "enrolled_node_credentials",
                    "enrolled_nodes",
                    "events",
                    "external_authorization_registration_slots",
                    "feedback_assessments",
                    "feedback_command_receipts",
                    "jobs",
                    "kernel_migrations",
                    "local_identity_bindings",
                    "local_managed_contexts",
                    "local_node_bindings",
                    "local_shell_browser_bindings",
                    "managed_identity_bindings",
                    "managed_input_attachments",
                    "managed_input_commands",
                    "managed_input_text_blocks",
                    "managed_memberships",
                    "managed_pending_input_origins",
                    "memory_corpus_active",
                    "memory_corpus_forget_actions",
                    "memory_corpus_generations",
                    "memory_corpus_items",
                    "memory_corpus_observations",
                    "memory_corpus_rebuilds",
                    "memory_corpus_retentions",
                    "memory_corpus_revisions",
                    "memory_corpus_scopes",
                    "memory_corpus_tombstones",
                    "memory_corpus_vectors",
                    "memory_corpus_write_fences",
                    "memory_revectorization_job_authorizations",
                    "model_embedding_target_preset_default",
                    "model_embedding_target_presets",
                    "moves",
                    "native_stat_metrics",
                    "native_stat_observations",
                    "native_stat_values",
                    "notification_attention",
                    "notification_projection",
                    "notifications",
                    "operational_failure_observations",
                    "operational_failure_projection",
                    "operational_failure_requests",
                    "operational_failures",
                    "origin_attempt_custody",
                    "permission_grants",
                    "personal_command_attachments",
                    "personal_command_kinds",
                    "personal_command_response_operators",
                    "personal_command_run_defaults",
                    "personal_command_text_blocks",
                    "personal_execution_controls",
                    "personal_execution_read_arguments",
                    "personal_execution_read_bindings",
                    "personal_execution_read_requests",
                    "personal_execution_response_operators",
                    "personal_ordinary_commands",
                    "personal_router_commands",
                    "personal_steering_commands",
                    "personal_tool_commands",
                    "plugin_domain_record_corpus_events",
                    "plugin_domain_record_corpus_revision",
                    "plugin_domain_record_current",
                    "plugin_lifecycle",
                    "plugin_record_field_layouts",
                    "plugin_record_field_objects",
                    "plugin_record_preparation_layouts",
                    "plugin_record_schema_preparations",
                    "plugin_registry_source_trusted_keys",
                    "plugin_registry_sources",
                    "prior_attempt_authorities",
                    "private_conversation_deletions",
                    "relation_adjacency",
                    "relation_participants",
                    "relations",
                    "relevance_host_projection_abandonments",
                    "relevance_host_projection_coordination",
                    "relevance_message_lexical_terms",
                    "relevance_message_vectors",
                    "relevance_projection_generations",
                    "relevance_projection_operation_journal",
                    "relevance_projection_retirements",
                    "relevance_query_operations",
                    "relevance_record_lexical_terms",
                    "relevance_record_vectors",
                    "relevance_vector_facets",
                    "relevance_vector_generation_facets",
                    "relevance_vector_generations",
                    "relevance_vector_message_versions",
                    "relevance_vector_record_versions",
                    "relevance_vector_spaces",
                    "resource_ownerships",
                    "routing_profile_candidates",
                    "routing_profile_fallbacks",
                    "routing_profiles",
                    "runs",
                    "scheduled_conversation_refs",
                    "scheduled_definition_metadata",
                    "scheduled_occurrences",
                    "scheduled_task_definitions",
                    "scheduled_tasks",
                    "scheduled_turn_refs",
                    "scoped_permission_grants",
                    "settings",
                    "sqlite_sequence",
                    "structured_content_objects",
                    "structured_content_references",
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
