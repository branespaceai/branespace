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
from branespace.data_layer.sqlite.governance.permissions.store import (
    SQLitePermissionGrantStore,
    read_permission_grants,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.permissions import (
    PermissionGrantStatus,
    PermissionRequest,
    RiskClass,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.permissions.broker import PermissionBroker
from branespace.kernel.services.permissions.grants import PermissionGrantService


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
                active_records = store.list_active_grants()
                events = SQLiteEventStore(connection).list_events()

        broker = PermissionBroker(
            active_capabilities=ActiveCapabilityRegistry.from_descriptors(
                active_plugins=(
                    ActivePluginDescriptor(plugin_id="core.filesystem"),
                    ActivePluginDescriptor(
                        plugin_id="core.chat",
                        required_capabilities=("filesystem.write",),
                    ),
                ),
                providers=(
                    ActiveCapabilityProviderDescriptor(
                        provider_id="core.filesystem.default",
                        provider_plugin_id="core.filesystem",
                        capability_name="filesystem.write",
                        risk_class=RiskClass.HIGH,
                    ),
                ),
            ),
            grants=[record.to_grant() for record in active_records],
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

    def test_revoke_marks_grant_revoked_and_excludes_it_from_effective_grants(self) -> None:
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

                service.grant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    actor_id="grant-user",
                )
                revoked = service.revoke(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    actor_id="revoke-user",
                )
                retained_records = store.list_grants()
                effective_records = store.list_active_grants()
                events = SQLiteEventStore(connection).list_events()

        self.assertTrue(revoked.grant_found)
        self.assertFalse(revoked.already_revoked)
        self.assertEqual(len(retained_records), 1)
        self.assertIs(retained_records[0].status, PermissionGrantStatus.REVOKED)
        self.assertEqual(retained_records[0].revoked_by, "revoke-user")
        self.assertIsNotNone(retained_records[0].revoked_at)
        self.assertEqual(effective_records, ())
        self.assertEqual(
            [event.event_type for event in events],
            ["kernel.permission.granted", "kernel.permission.revoked"],
        )

    def test_regrant_revoked_row_reactivates_without_creating_duplicate_row(self) -> None:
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

                first = service.grant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    actor_id="grant-user",
                )
                service.revoke(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    actor_id="revoke-user",
                )
                second = service.grant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    actor_id="grant-user-2",
                )
                retained_records = store.list_grants()
                effective_records = store.list_active_grants()
                events = SQLiteEventStore(connection).list_events()

        self.assertNotEqual(second.granted_at, first.granted_at)
        self.assertEqual(len(retained_records), 1)
        self.assertEqual(effective_records, retained_records)
        self.assertIs(retained_records[0].status, PermissionGrantStatus.ACTIVE)
        self.assertEqual(retained_records[0].granted_by, "grant-user-2")
        self.assertIsNone(retained_records[0].revoked_by)
        self.assertIsNone(retained_records[0].revoked_at)
        self.assertEqual(
            [event.event_type for event in events],
            [
                "kernel.permission.granted",
                "kernel.permission.revoked",
                "kernel.permission.granted",
            ],
        )

    def test_permission_grant_schema_rejects_invalid_status_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with (
                closing(connect_database(database_path(app_home))) as connection,
                self.assertRaises(sqlite3.IntegrityError),
            ):
                connection.execute(
                    """
                    INSERT INTO permission_grants (
                        caller_plugin_id,
                        capability_name,
                        risk_class,
                        granted_by,
                        status
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    ("core.chat", "filesystem.write", "high", "user", "unknown"),
                )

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

    def test_permission_grant_schema_rejects_invalid_lifecycle_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                invalid_writes = (
                    (
                        "active row must not have revoke metadata",
                        """
                        INSERT INTO permission_grants (
                            caller_plugin_id,
                            capability_name,
                            risk_class,
                            granted_by,
                            status,
                            revoked_by,
                            revoked_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "core.chat",
                            "filesystem.write",
                            "high",
                            "user",
                            "active",
                            "revoke-user",
                            "2026-06-25T00:00:00.000Z",
                        ),
                    ),
                    (
                        "revoked row must have revoked_at",
                        """
                        INSERT INTO permission_grants (
                            caller_plugin_id,
                            capability_name,
                            risk_class,
                            granted_by,
                            status
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            "core.agent",
                            "filesystem.write",
                            "high",
                            "user",
                            "revoked",
                        ),
                    ),
                )

                for description, statement, values in invalid_writes:
                    with (
                        self.subTest(description=description),
                        self.assertRaises(sqlite3.IntegrityError),
                    ):
                        connection.execute(statement, values)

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
                    ("core.active", "filesystem.write", "high", "user"),
                )
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(
                        """
                        UPDATE permission_grants
                        SET
                            revoked_by = ?,
                            revoked_at = ?
                        WHERE caller_plugin_id = ?
                        """,
                        (
                            "revoke-user",
                            "2026-06-25T00:00:00.000Z",
                            "core.active",
                        ),
                    )

                connection.execute(
                    """
                    INSERT INTO permission_grants (
                        caller_plugin_id,
                        capability_name,
                        risk_class,
                        granted_by,
                        status,
                        revoked_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "core.revoked",
                        "filesystem.write",
                        "high",
                        "user",
                        "revoked",
                        "2026-06-25T00:00:00.000Z",
                    ),
                )
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(
                        """
                        UPDATE permission_grants
                        SET revoked_at = NULL
                        WHERE caller_plugin_id = ?
                        """,
                        ("core.revoked",),
                    )

    def test_read_permission_grants_applies_filters_and_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
                risk_class=RiskClass.LOW,
            )
            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            grant_permission(
                app_home,
                caller_plugin_id="core.agent",
                capability_name="filesystem.read",
                risk_class=RiskClass.LOW,
            )

            first_chat_grant = read_permission_grants(
                database_path(app_home),
                caller_plugin_id="core.chat",
                limit=1,
            )
            filesystem_read_grants = read_permission_grants(
                database_path(app_home),
                capability_name="filesystem.read",
                limit=10,
            )

        self.assertEqual(len(first_chat_grant), 1)
        self.assertEqual(first_chat_grant[0].caller_plugin_id, "core.chat")
        self.assertEqual(first_chat_grant[0].capability_name, "filesystem.read")
        self.assertEqual(
            [grant.caller_plugin_id for grant in filesystem_read_grants],
            ["core.agent", "core.chat"],
        )

    def test_read_permission_grants_filters_by_lifecycle_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            grant_permission(
                app_home,
                caller_plugin_id="core.active",
                capability_name="filesystem.read",
                risk_class=RiskClass.LOW,
            )
            grant_and_revoke_permission(
                app_home,
                caller_plugin_id="core.revoked",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )

            active_records = read_permission_grants(
                database_path(app_home),
                status=PermissionGrantStatus.ACTIVE,
            )
            revoked_records = read_permission_grants(
                database_path(app_home),
                status=PermissionGrantStatus.REVOKED,
            )

        self.assertEqual([record.caller_plugin_id for record in active_records], ["core.active"])
        self.assertEqual(
            [record.caller_plugin_id for record in revoked_records],
            ["core.revoked"],
        )
        self.assertIs(revoked_records[0].status, PermissionGrantStatus.REVOKED)


def grant_permission(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )


def grant_and_revoke_permission(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        service = PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        service.grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )
        service.revoke(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )


if __name__ == "__main__":
    unittest.main()
