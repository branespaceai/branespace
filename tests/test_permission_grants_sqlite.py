from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.permissions import PermissionRequest, RiskClass
from branespace.kernel.services.capabilities.registry import CapabilityRegistry
from branespace.kernel.services.permissions.broker import PermissionBroker
from branespace.kernel.services.permissions.grants import PermissionGrantService
from tests.test_permission_broker import plugin_manifest


class PermissionGrantSQLiteIntegrationTests(unittest.TestCase):
    def test_grant_round_trip_appends_event_and_can_feed_permission_broker(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePermissionGrantStore(connection)
                service = PermissionGrantService(
                    grants=store,
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                )

                record = service.grant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    actor_id="user",
                )
                service.grant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    actor_id="user",
                )
                records = store.list_grants()
                events = SQLiteEventStore(connection).list_events()

        broker = PermissionBroker(
            capabilities=CapabilityRegistry.from_manifests(
                [
                    plugin_manifest(
                        "core.filesystem",
                        provides=("filesystem.write",),
                        risk_class=RiskClass.HIGH,
                    ),
                    plugin_manifest("core.chat", requires=("filesystem.write",)),
                ]
            ),
            grants=[record.to_grant() for record in records],
        )

        decision = broker.decide(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
            )
        )

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0], record)
        self.assertEqual([event.event_type for event in events], ["kernel.permission.granted"])
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "explicit grant matched.")

    def test_permission_grant_schema_rejects_invalid_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                invalid_writes = (
                    (
                        "caller must not be padded",
                        (" core.chat ", "filesystem.write", "high", "user"),
                    ),
                    (
                        "capability must not be blank",
                        ("core.chat", "   ", "high", "user"),
                    ),
                    (
                        "risk class must be supported",
                        ("core.chat", "filesystem.write", "unknown", "user"),
                    ),
                    (
                        "granted_by must not be padded",
                        ("core.chat", "filesystem.write", "high", " user "),
                    ),
                )

                for description, values in invalid_writes:
                    with (
                        self.subTest(description=description),
                        self.assertRaises(sqlite3.IntegrityError),
                    ):
                        connection.execute(
                            """
                            INSERT INTO permission_grants (
                                caller_plugin_id,
                                capability_name,
                                risk_class,
                                granted_by
                            )
                            VALUES (?, ?, ?, ?)
                            """,
                            values,
                        )


if __name__ == "__main__":
    unittest.main()
