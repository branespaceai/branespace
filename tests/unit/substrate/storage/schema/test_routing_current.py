"""Native routing current projection schema invariants and indexed page acquisition."""

import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.sqlite.database.manager import load_migrations
from branespace.data_layer.sqlite.runtime.schema import runtime_authorizer


class RoutingCurrentSchemaTests(unittest.TestCase):
    def connection(self):
        connection = sqlite3.connect(":memory:", isolation_level=None)
        connection.execute("PRAGMA foreign_keys=ON")
        connection.executescript(
            "CREATE TABLE events (id TEXT PRIMARY KEY);"
            "CREATE TABLE routing_profiles (profile_id TEXT PRIMARY KEY,status TEXT NOT NULL);"
        )
        migration = next(
            item for item in load_migrations() if item.name == "routing_profile_current"
        )
        connection.executescript(migration.sql)
        return connection

    def seed(self, connection, *, number=1, status="active"):
        profile_id = "preset_" + f"{number:032x}"
        event_id = f"{number:08x}-0000-0000-0000-000000000000"
        connection.execute("INSERT INTO events VALUES (?)", (event_id,))
        connection.execute("INSERT INTO routing_profiles VALUES (?,?)", (profile_id, status))
        connection.execute(
            "INSERT INTO routing_profile_heads VALUES (?,?,?,?)",
            (profile_id, status, event_id, event_id),
        )
        return profile_id, event_id

    def test_head_preserves_missing_root_evidence_and_exact_event_foreign_keys(self):
        with closing(self.connection()) as connection:
            profile_id, event_id = self.seed(connection)
            connection.execute("DELETE FROM routing_profiles WHERE profile_id=?", (profile_id,))
            self.assertEqual(
                connection.execute(
                    "SELECT creation_event_id,current_event_id FROM routing_profile_heads "
                    "WHERE profile_id=?",
                    (profile_id,),
                ).fetchone(),
                (event_id, event_id),
            )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("DELETE FROM events WHERE id=?", (event_id,))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE routing_profile_heads SET current_event_id='absent'")
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE routing_profile_heads SET status='unknown'")
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO routing_profile_heads VALUES (?,?,?,?)",
                    ("preset_" + "f" * 32, "active", event_id, event_id),
                )

    def test_current_and_deleted_pages_use_status_identity_indexes(self):
        with closing(self.connection()) as connection:
            for number in range(1, 1001):
                self.seed(connection, number=number, status="deleted")
            live_id, _ = self.seed(connection, number=1001)
            for table, index in (
                ("routing_profiles", "routing_profiles_page_idx"),
                ("routing_profile_heads", "routing_profile_heads_page_idx"),
            ):
                statement = (
                    f"SELECT profile_id FROM {table} WHERE status=? AND profile_id>? "
                    "ORDER BY profile_id LIMIT 20"
                )
                plans = " ".join(
                    row[3]
                    for row in connection.execute("EXPLAIN QUERY PLAN " + statement, ("active", ""))
                )
                self.assertIn(index, plans)
                self.assertNotIn("SCAN", plans)
                self.assertEqual(
                    connection.execute(statement, ("active", "")).fetchall(), [(live_id,)]
                )

    def test_readiness_and_frontier_are_separate_and_constrained(self):
        with closing(self.connection()) as connection:
            self.assertEqual(
                connection.execute("SELECT * FROM routing_profile_projection_state").fetchone(),
                (1, 1, 0),
            )
            self.assertEqual(
                connection.execute("SELECT * FROM routing_profile_global").fetchone(),
                (1, None, 0),
            )
            for statement in (
                "UPDATE routing_profile_projection_state SET complete=2",
                "UPDATE routing_profile_projection_state SET format_version=2",
                "UPDATE routing_profile_global SET last_sequence=1",
                "UPDATE routing_profile_global SET last_sequence=-1",
                "INSERT INTO routing_profile_global VALUES (2,NULL,0)",
            ):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(statement)

    def test_runtime_can_advance_frontier_but_cannot_replace_readiness_or_global_row(self):
        with closing(self.connection()) as connection:
            _, event_id = self.seed(connection)
            connection.set_authorizer(runtime_authorizer)
            connection.execute(
                "UPDATE routing_profile_global SET last_event_id=?,last_sequence=1 WHERE singleton=1",
                (event_id,),
            )
            for statement in (
                "UPDATE routing_profile_projection_state SET complete=1",
                "DELETE FROM routing_profile_projection_state",
                "INSERT INTO routing_profile_projection_state VALUES (1,1,1)",
                "DELETE FROM routing_profile_global",
                "INSERT INTO routing_profile_global VALUES (1,NULL,0)",
            ):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.DatabaseError):
                    connection.execute(statement)


class RoutingMaintenanceTests(unittest.TestCase):
    def setUp(self):
        from tests.integration.agents.routing.test_selected_storage import (
            SQLiteRoutingStorageTests,
            document,
        )

        self.fixture = SQLiteRoutingStorageTests("test_lifecycle_reopen_and_historical_receipts")
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.created = self.fixture.mutate()
        self.changed = self.fixture.mutate(
            "replace",
            record=self.created.record,
            value=document("Changed"),
        )

    def open(self):
        from branespace.data_layer.sqlite.database.manager import connect_database

        return closing(connect_database(self.fixture.path))

    @staticmethod
    def saved(connection):
        return {
            table: tuple(tuple(row) for row in connection.execute(f"SELECT * FROM {table}"))
            for table in (
                "events",
                "routing_profiles",
                "routing_profile_candidates",
                "routing_profile_fallbacks",
                "captured_model_profile_revisions",
            )
        }

    @staticmethod
    def incomplete(connection):
        connection.execute("UPDATE routing_profile_projection_state SET complete=0")
        connection.execute("DELETE FROM routing_profile_heads")
        connection.execute("UPDATE routing_profile_global SET last_event_id=NULL,last_sequence=0")

    def test_completion_rebuilds_only_coordinates_and_is_idempotent(self):
        from branespace.data_layer.common.agent_custody.routing_profiles import maintenance

        with self.open() as connection:
            before = self.saved(connection)
            self.incomplete(connection)
            calls = []
            maintenance.complete_projection(
                connection, dialect="sqlite", require_custody=lambda: calls.append(True)
            )
            self.assertGreaterEqual(len(calls), 3)
            self.assertEqual(self.saved(connection), before)
            self.assertEqual(
                tuple(connection.execute("SELECT * FROM routing_profile_heads").fetchone()),
                (
                    self.created.record.profile_id,
                    "active",
                    self.created.event_id,
                    self.changed.event_id,
                ),
            )
            self.assertEqual(
                tuple(connection.execute("SELECT * FROM routing_profile_global").fetchone()),
                (1, self.changed.event_id, self.changed.event_sequence),
            )
            with patch.object(
                maintenance, "_audit", side_effect=AssertionError("idempotent completion audited")
            ):
                maintenance.complete_projection(connection, dialect="sqlite")
            connection.execute("DELETE FROM routing_profile_heads")
            maintenance.rebuild_projection(connection, dialect="sqlite")
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM routing_profile_heads").fetchone()[0], 1
            )
            self.assertEqual(self.saved(connection), before)

    def test_failure_after_coordinate_replacement_rolls_back_readiness_and_rows(self):

        from branespace.data_layer.common.agent_custody.routing_profiles import maintenance

        with self.open() as connection:
            before = self.saved(connection)
            self.incomplete(connection)
            original = maintenance._replace_rows

            def fail_after_rows(*args):
                original(*args)
                raise RuntimeError("synthetic projection failure")

            with (
                patch.object(maintenance, "_replace_rows", fail_after_rows),
                self.assertRaises(RuntimeError),
            ):
                maintenance.complete_projection(connection, dialect="sqlite")
            self.assertEqual(
                connection.execute(
                    "SELECT complete FROM routing_profile_projection_state"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM routing_profile_heads").fetchone()[0], 0
            )
            self.assertEqual(
                tuple(connection.execute("SELECT * FROM routing_profile_global").fetchone()),
                (1, None, 0),
            )
            self.assertEqual(self.saved(connection), before)

    def test_failed_explicit_rebuild_preserves_completed_coordinates(self):
        from branespace.data_layer.common.agent_custody.routing_profiles import maintenance

        with self.open() as connection:
            coordinates = {
                table: tuple(tuple(row) for row in connection.execute(f"SELECT * FROM {table}"))
                for table in (
                    "routing_profile_heads",
                    "routing_profile_global",
                    "routing_profile_projection_state",
                )
            }
            before = self.saved(connection)
            original = maintenance._replace_rows

            def fail_after_rows(*args):
                original(*args)
                raise RuntimeError("synthetic rebuild failure")

            with (
                patch.object(maintenance, "_replace_rows", fail_after_rows),
                self.assertRaises(RuntimeError),
            ):
                maintenance.rebuild_projection(connection, dialect="sqlite")
            for table, rows in coordinates.items():
                self.assertEqual(
                    tuple(tuple(row) for row in connection.execute(f"SELECT * FROM {table}")), rows
                )
            self.assertEqual(self.saved(connection), before)

    def test_missing_readiness_marker_is_not_recreated_implicitly(self):
        from branespace.data_layer.common.agent_custody.routing_profiles import maintenance

        with self.open() as connection:
            connection.execute("DELETE FROM routing_profile_projection_state")
            before = self.saved(connection)
            for command in (maintenance.complete_projection, maintenance.rebuild_projection):
                with self.assertRaises(ValueError):
                    command(connection, dialect="sqlite")
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM routing_profile_projection_state"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(self.saved(connection), before)

    def test_full_audit_rejects_missing_root(self):
        from branespace.data_layer.common.agent_custody.routing_profiles import maintenance

        with self.open() as connection:
            self.incomplete(connection)
            connection.execute("DELETE FROM routing_profiles")
            with self.assertRaises(ValueError):
                maintenance.complete_projection(connection, dialect="sqlite")
            self.assertEqual(
                connection.execute(
                    "SELECT complete FROM routing_profile_projection_state"
                ).fetchone()[0],
                0,
            )

    def test_full_audit_rejects_malformed_governed_event(self):
        from branespace.data_layer.common.agent_custody.routing_profiles import maintenance

        with self.open() as connection:
            self.incomplete(connection)
            # Corrupt the ledger beneath the append owner to exercise the
            # explicit audit; ordinary appends reject this malformed source fact.
            connection.execute(
                "INSERT INTO events(id,event_type,actor_id,source,payload_json,created_at) "
                "VALUES (?, 'fixture.unknown', NULL, 'kernel.profile.routing_presets', "
                "'{\"unexpected\":true}', '2026-10-27T12:00:00.000Z')",
                (str(uuid4()),),
            )
            before = self.saved(connection)
            with self.assertRaises(ValueError):
                maintenance.complete_projection(connection, dialect="sqlite")
            self.assertEqual(
                connection.execute(
                    "SELECT complete FROM routing_profile_projection_state"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(self.saved(connection), before)
