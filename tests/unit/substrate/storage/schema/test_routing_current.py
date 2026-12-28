"""Native routing current projection schema invariants and indexed page acquisition."""

import unittest
from contextlib import closing
from unittest.mock import patch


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
