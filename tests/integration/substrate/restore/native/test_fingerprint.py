"""Exact native snapshots: catalog, all owned table data, sequence state and custody."""

import json
import tempfile
import unittest
from importlib import resources
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.postgresql.database.catalog import catalog_profile, read_catalog
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.snapshot import PostgreSQLSnapshot
from branespace.data_layer.postgresql.transactions.unit_of_work import postgresql_read_snapshot
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
from tests.integration.substrate.restore.native import fixture


class PostgreSQLFingerprintTests(fixture.PostgreSQLRestoreFixture):
    def prepare(self):
        history = self.enroll()
        namespace = self.bound_namespace(history)
        return history, namespace, namespace.drain()

    def test_actual_initializer_reproduces_packaged_catalog_contract(self):
        with open_connection(self.operator) as connection, postgresql_read_snapshot(connection):
            actual = catalog_profile(read_catalog(connection))
        expected = json.loads(
            resources.files("branespace.data_layer.postgresql.database")
            .joinpath("fingerprint_profile.json")
            .read_text()
        )
        expected.pop("personal", None)
        self.assertEqual(actual, expected)
        self.assertIn("core_history_deletion_exclusions", actual["tables"])
        self.assertIn("local_identity_bindings", actual["tables"])
        self.assertIn("local_managed_contexts", actual["tables"])
        self.assertIn("local_node_bindings", actual["tables"])
        self.assertIn("notifications", actual["tables"])
        self.assertIn("notification_attention", actual["tables"])
        self.assertIn("notification_projection", actual["tables"])
        self.assertIn("origin_attempt_custody", actual["tables"])
        self.assertIn("agent_tool_operation_approvals", actual["tables"])
        self.assertIn("agent_run_sequential_delegations", actual["tables"])
        self.assertIn("agent_run_sequential_move_prefixes", actual["tables"])
        self.assertIn("plugin_registry_sources", actual["tables"])
        self.assertIn("local_shell_browser_bindings", actual["tables"])
        self.assertIn("conversation_agent_turn_attachments", actual["tables"])
        self.assertIn("plugin_registry_source_trusted_keys", actual["tables"])
        self.assertIn("relevance_query_operations", actual["tables"])
        self.assertIn("conversation_relevance_messages", actual["tables"])
        self.assertIn("conversation_relevance_changes", actual["tables"])
        self.assertIn("feedback_assessments", actual["tables"])
        self.assertIn("feedback_command_receipts", actual["tables"])
        self.assertIn("relevance_host_projection_coordination", actual["tables"])
        self.assertIn("relevance_host_projection_abandonments", actual["tables"])

    def test_repeatable_exact_fingerprint_includes_every_table_and_sequence(self):
        history, namespace, departed = self.prepare()
        with namespace.capture(expected_history=history, departed=departed) as lease:
            with lease.snapshot() as snapshot:
                first = snapshot.fingerprint()
                self.assertEqual(first, snapshot.fingerprint())
                self.assertEqual(first.history, history)
                profile = json.loads(
                    resources.files("branespace.data_layer.postgresql.database")
                    .joinpath("fingerprint_profile.json")
                    .read_text()
                )
                self.assertEqual({name for name, _ in first.table_counts}, set(profile["tables"]))
                self.assertTrue(snapshot.export_snapshot())
                with self.assertRaises(NamespaceAdmissionError):
                    namespace.start_service()
            with lease.snapshot() as other:
                self.assertEqual(first, other.fingerprint())
        with self.assertRaises((NamespaceAdmissionError, CoreStorageUnavailable)):
            snapshot.fingerprint()
        self.assertEqual(namespace.inspect()[1], "draining")

    def test_data_and_sequence_changes_have_distinct_exact_fingerprints(self):
        history, namespace, departed = self.prepare()
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            first = snapshot.fingerprint()
        with (
            self.provider(history, operator=True).session() as session,
            session.transactions.transaction(),
        ):
            session.events.append(
                event_type="test.snapshot.changed",
                source="test",
                actor_id=None,
                payload={"value": 1},
            )
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            second = snapshot.fingerprint()
        self.assertNotEqual(first.rows_digest, second.rows_digest)
        self.assertEqual(first.schema_digest, second.schema_digest)
        with open_connection(self.operator) as connection:
            connection.execute("SELECT nextval('managed_migration_steps_revision_seq')")
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            third = snapshot.fingerprint()
        self.assertEqual(second.rows_digest, third.rows_digest)
        self.assertNotEqual(second.sequences_digest, third.sequences_digest)

    def test_unknown_table_function_constraint_or_value_type_denies_capture(self):
        history, namespace, departed = self.prepare()
        modifications = (
            "CREATE TABLE extra(value TEXT PRIMARY KEY)",
            "CREATE FUNCTION extra() RETURNS int LANGUAGE SQL AS 'SELECT 1'",
            "ALTER TABLE events ADD CONSTRAINT extra CHECK (sequence > 0)",
            "ALTER TABLE core_storage_identity ADD COLUMN extra BYTEA",
            "ALTER TABLE events DISABLE TRIGGER events_append_only",
            'CREATE COLLATION extra FROM pg_catalog."C"',
            "CREATE TEXT SEARCH CONFIGURATION extra (COPY=pg_catalog.english)",
            "CREATE STATISTICS extra ON event_type, source FROM events",
        )
        for statement in modifications:
            with self.subTest(statement=statement), open_connection(self.operator) as mutation:
                mutation.execute("BEGIN")
                mutation.execute(statement)
                # Native catalog is inspected in the same actual DDL transaction;
                # this is not an in-memory fabricated catalog fixture.
                from branespace.data_layer.postgresql.database.catalog import require_catalog

                with self.assertRaises(CoreStorageUnavailable):
                    require_catalog(mutation)
                mutation.execute("ROLLBACK")
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            snapshot.fingerprint()

    def test_nontransactional_sequence_race_is_not_accepted_as_one_snapshot(self):
        history, namespace, departed = self.prepare()
        original = PostgreSQLSnapshot._sequence_states
        observations = 0

        def changing(snapshot, catalog):
            nonlocal observations
            observations += 1
            if observations == 2:
                # A deliberately noncooperating native writer represents the
                # counterexample; the profile normally excludes all consumers.
                with open_connection(self.operator) as connection:
                    connection.execute("SELECT nextval('managed_migration_steps_revision_seq')")
            return original(snapshot, catalog)

        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
            patch.object(PostgreSQLSnapshot, "_sequence_states", changing),
            self.assertRaisesRegex(CoreStorageUnavailable, "sequence changed"),
        ):
            snapshot.fingerprint()

    def test_snapshot_deadline_and_current_history_are_not_optional(self):
        history, namespace, departed = self.prepare()
        with namespace.capture(expected_history=history, departed=departed) as lease:
            with self.assertRaises(CoreStorageUnavailable), lease.snapshot(timeout=0):
                self.fail("unbounded snapshot accepted")
            with lease.snapshot() as snapshot:
                snapshot._deadline = 0
                with self.assertRaises(CoreStorageUnavailable):
                    snapshot.fingerprint()

    def test_recovery_compares_exact_supplied_backup_without_mutating_snapshot(self):
        from dataclasses import replace

        history, namespace, departed = self.prepare()
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            expected = snapshot.fingerprint()
        with namespace.restoration(
            expected_history=history, departed=departed, recovery=True
        ) as lease:
            self.assertEqual(lease.confirm_replacement(expected), expected)
            with self.assertRaises(CoreStorageUnavailable):
                lease.confirm_replacement(replace(expected, rows_digest="0" * 64))
            self.assertEqual(lease.inspect_history(), history)
        self.assertEqual(namespace.inspect()[1], "draining")


class PostgreSQLMigrationResourceTests(unittest.TestCase):
    def test_baseline_resources_have_unique_contiguous_identities(self):
        from branespace.data_layer.postgresql.database.migrations import load_migrations

        migrations = load_migrations()
        self.assertGreaterEqual(len(migrations), 7)
        self.assertEqual(
            [item.version for item in migrations],
            [f"{value:04d}" for value in range(1, len(migrations) + 1)],
        )

    def test_misplaced_missing_nested_or_duplicate_resources_fail_closed(self):
        from branespace.data_layer.postgresql.database import migrations

        for fault in ("root", "unknown", "nested", "missing", "duplicate"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                for name in migrations._MIGRATION_GROUPS:
                    (root / name).mkdir()
                (root / "baseline/0001_example.sql").write_text("SELECT 1;")
                with patch.object(migrations.resources, "files", return_value=root):
                    self.assertEqual(len(migrations.load_migrations()), 1)
                if fault == "missing":
                    (root / "baseline/0001_example.sql").unlink()
                    (root / "baseline").rmdir()
                else:
                    target = (
                        root
                        / {
                            "root": "9999_wrong.sql",
                            "unknown": "other/9999_wrong.sql",
                            "nested": "baseline/nested/9999_wrong.sql",
                            "duplicate": "baseline/0001_duplicate.sql",
                        }[fault]
                    )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text("SELECT 1;")
                with (
                    patch.object(migrations.resources, "files", return_value=root),
                    self.assertRaises(ConversationStorageError) as caught,
                ):
                    migrations.load_migrations()
                self.assertNotIn(temporary, str(caught.exception))
                self.assertNotIn("wrong.sql", str(caught.exception))
