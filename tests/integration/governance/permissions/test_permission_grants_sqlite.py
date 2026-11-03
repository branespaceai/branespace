from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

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
    def test_legacy_status_reader_normalizes_canonical_projection_corruption(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir))
            initialize_database(app_home)
            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute("DELETE FROM permission_grants")
                connection.commit()
            from branespace.data_layer.sqlite.governance.permissions.store import (
                PermissionGrantReadError,
            )

            with self.assertRaisesRegex(PermissionGrantReadError, "contains invalid data"):
                read_permission_grants(database_path(app_home))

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


class _CurrentPermissionReaderContract:
    key = dict(
        caller_plugin_id="core.chat", capability_name="filesystem.write", risk_class=RiskClass.HIGH
    )

    def grant(self, **changes):
        values = dict(self.key, actor_id="grant-user")
        values.update(changes)
        return self.service.grant(**values)

    def append_fact(
        self,
        *,
        event_type="kernel.permission.granted",
        actor_id="grant-user",
        source="kernel.permissions",
        payload=None,
    ):
        with self.transactions.transaction():
            return self.events.append(
                event_type=event_type,
                actor_id=actor_id,
                source=source,
                payload=self.key if payload is None else payload,
            )

    def test_current_lifecycle_is_idempotent_and_audit_is_bounded(self):
        first = self.grant(actor_id=None)
        self.assertEqual(self.grant(actor_id="ignored-duplicate"), first)
        self.assertEqual(self.store.get(**self.key), first)
        revoked = self.service.revoke(**self.key, actor_id="revoker").record
        self.assertEqual(self.store.get(**self.key), revoked)
        self.assertEqual(self.store.list_active_grants(), ())
        self.assertEqual(self.store.list_filtered_grants(status="revoked"), (revoked,))
        last = self.grant(actor_id="second-owner")
        self.assertEqual(self.store.list_grants(), (last,))
        self.assertEqual(self.store.list_filtered_grants(caller_plugin_id="absent"), ())
        audit = self.store.read_audit_after(after_sequence=0, limit=1)
        self.assertEqual(len(audit), 1)
        self.assertIsNone(audit[0].event.actor_id)
        following = self.store.read_audit_after(after_sequence=audit[0].sequence, limit=2)
        self.assertEqual(
            [r.event.event_type for r in following],
            ["kernel.permission.revoked", "kernel.permission.granted"],
        )
        self.assertEqual(self.store.get(**dict(self.key, caller_plugin_id="missing")), None)

    def test_projection_only_authority_is_not_effective(self):
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

        with self.transactions.transaction():
            raw = self.store.grant(**self.key, granted_by="grant-user")
            self.assertEqual(raw, self.store._get_projection(**self.key))
        for read in (
            lambda: self.store.get(**self.key),
            self.store.list_grants,
            self.store.list_active_grants,
        ):
            with self.assertRaises(PermissionGrantReadError):
                read()

    def test_missing_projection_cannot_hide_canonical_active_authority(self):
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

        self.grant()
        with self.transactions.transaction():
            self.connection.execute("DELETE FROM permission_grants")
        for read in (
            lambda: self.store.get(**self.key),
            self.store.list_grants,
            self.store.list_active_grants,
            lambda: self.store.list_filtered_grants(status="active"),
        ):
            with self.assertRaises(PermissionGrantReadError):
                read()

    def test_projected_inactive_row_cannot_hide_current_grant(self):
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

        self.grant()
        with self.transactions.transaction():
            self.store.revoke(**self.key, revoked_by="unproven")
        with self.assertRaises(PermissionGrantReadError):
            self.store.list_filtered_grants(status="active")
        with self.assertRaises(PermissionGrantReadError):
            self.store.list_active_grants()

    def test_canonical_revocation_cannot_be_hidden_by_active_projection(self):
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

        self.grant()
        self.append_fact(event_type="kernel.permission.revoked", actor_id="revoker")
        with self.assertRaises(PermissionGrantReadError):
            self.store.list_filtered_grants(status="revoked")
        with self.assertRaises(PermissionGrantReadError):
            self.store.get(**self.key)

    def test_exact_actor_and_source_are_required(self):
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

        self.grant()
        self.append_fact(actor_id="forged-actor")
        with self.assertRaises(PermissionGrantReadError):
            self.store.get(**self.key)
        self.append_fact(source="untrusted.owner")
        with self.assertRaises(PermissionGrantReadError):
            self.store.get(**self.key)
        audit = self.store.read_audit_after(after_sequence=0, limit=100)
        self.assertIsNone(audit[-1].event)
        self.assertEqual(audit[-1].error, "Permission audit event is invalid.")

    def test_malformed_audit_retains_only_fixed_diagnostic_and_cursor(self):
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

        self.grant()
        bad = self.append_fact(payload=dict(self.key, unexpected="private-content-sentinel"))
        records = self.store.read_audit_after(after_sequence=bad.sequence - 1, limit=1)
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0].event_id, records[0].sequence), (bad.id, bad.sequence))
        self.assertIsNone(records[0].event)
        self.assertNotIn("private-content-sentinel", repr(records))
        self.assertEqual(records[0].error, "Permission audit event is invalid.")
        with self.assertRaises(PermissionGrantReadError):
            self.store.get(**self.key)

    def test_filtered_limit_has_stable_case_sensitive_order(self):
        for caller in ("a", "B", "A"):
            self.grant(caller_plugin_id=caller)
        records = self.store.list_filtered_grants(capability_name="filesystem.write", limit=2)
        self.assertEqual([r.caller_plugin_id for r in records], ["A", "B"])
        for limit in (None, False, 0, 101):
            with self.assertRaises(ValueError):
                self.store.list_filtered_grants(limit=limit)
            with self.assertRaises(ValueError):
                self.store.read_audit_after(after_sequence=0, limit=limit)
        with self.assertRaises(ValueError):
            self.store.read_audit_after(after_sequence=True, limit=1)

    def test_batched_lists_do_not_reenter_get_and_preserve_revoked_provenance(self):
        for caller in ("A", "B", "C"):
            self.grant(caller_plugin_id=caller)
        self.service.revoke(**dict(self.key, caller_plugin_id="B"), actor_id="revoker")
        self.service.revoke(**dict(self.key, caller_plugin_id="C"), actor_id="first-revoker")
        self.grant(caller_plugin_id="C", actor_id="replacement-owner")
        expected = tuple(
            self.store.get(**dict(self.key, caller_plugin_id=c)) for c in ("A", "B", "C")
        )
        with patch.object(self.store, "get", side_effect=AssertionError("per-candidate read")):
            self.assertEqual(self.store.list_grants(), expected)
            self.assertEqual(self.store.list_active_grants(), (expected[0], expected[2]))
            self.assertEqual(self.store.list_filtered_grants(status="revoked"), (expected[1],))
            self.assertEqual(self.store.list_filtered_grants(limit=2), expected[:2])

    def test_batch_preserves_unselected_malformed_candidate_limit(self):
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

        expected = self.grant(caller_plugin_id="A")
        self.append_fact(payload=dict(self.key, caller_plugin_id="Z", unexpected=True))
        self.assertEqual(self.store.list_filtered_grants(limit=1), (expected,))
        with self.assertRaises(PermissionGrantReadError):
            self.store.list_filtered_grants(limit=2)

    def test_batch_rejects_malformed_canonical_only_coordinate(self):
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

        self.append_fact(payload={k: v for k, v in self.key.items() if k != "risk_class"})
        with self.assertRaises(PermissionGrantReadError):
            self.store.list_filtered_grants(
                caller_plugin_id=self.key["caller_plugin_id"],
                capability_name=self.key["capability_name"],
                status="active",
            )

    def test_batch_revoked_record_requires_latest_grant_actor(self):
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

        self.grant()
        self.service.revoke(**self.key, actor_id="revoker")
        self.append_fact(actor_id="different-grant-owner")
        self.append_fact(event_type="kernel.permission.revoked", actor_id="revoker")
        with self.assertRaises(PermissionGrantReadError):
            self.store.list_filtered_grants(status="revoked")

    def test_batch_preserves_full_unicode_key_and_exact_filter(self):
        caller = "fixture." + "é😀" * 2100
        expected = self.grant(caller_plugin_id=caller)
        self.grant(caller_plugin_id=caller + ".different")
        self.assertEqual(self.store.list_filtered_grants(caller_plugin_id=caller), (expected,))
        self.assertEqual(self.store.list_filtered_grants(caller_plugin_id=caller[:-1]), ())


class SQLiteCurrentPermissionReaderTests(_CurrentPermissionReaderContract, unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = ensure_home(Path(temporary.name) / "home")
        initialize_database(self.home)
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.store = SQLitePermissionGrantStore(self.connection)
        self.events = SQLiteEventStore(self.connection)
        self.service = PermissionGrantService(
            grants=self.store, events=self.events, transactions=self.transactions
        )

    def test_permission_listing_uses_one_sql_read_for_many_candidates(self):
        for caller in ("A", "B", "C"):
            self.grant(caller_plugin_id=caller)
        self.service.revoke(**dict(self.key, caller_plugin_id="B"), actor_id="revoker")
        statements = []
        self.connection.set_trace_callback(statements.append)
        try:
            records = self.store.list_grants()
        finally:
            self.connection.set_trace_callback(None)
        self.assertEqual(len(records), 3)
        reads = [sql for sql in statements if sql.lstrip().upper().startswith(("SELECT", "WITH"))]
        self.assertEqual(len(reads), 1)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class PostgreSQLCurrentPermissionReaderTests(_CurrentPermissionReaderContract, unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLDestination,
            open_connection,
        )
        from branespace.data_layer.postgresql.database.schema import initialize_postgresql_core
        from branespace.data_layer.postgresql.governance.permissions.grants import (
            PostgreSQLPermissionGrantStore,
        )
        from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
        from branespace.kernel.domain.substrate.storage import CoreStoreIdentity

        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line
        )
        self.destination = PostgreSQLDestination(
            "127.0.0.1",
            int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            settings["POSTGRES_DB"],
            settings["POSTGRES_USER"],
            "permission_reader_" + uuid4().hex,
            lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.addCleanup(self._cleanup_namespace)
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        initialize_postgresql_core(self.destination, identity)
        boundary = open_connection(self.destination)
        self.connection = boundary.__enter__()
        self.addCleanup(boundary.__exit__, None, None, None)
        self.transactions = PostgreSQLUnitOfWork(self.connection)
        self.store = PostgreSQLPermissionGrantStore(self.connection, self.transactions)
        self.events = PostgreSQLEventStore(self.connection, self.transactions)
        self.service = PermissionGrantService(
            grants=self.store, events=self.events, transactions=self.transactions
        )

    def _cleanup_namespace(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.destination, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(self.destination.namespace)
                )
            )
            remaining = connection.execute(
                "SELECT 1 FROM pg_namespace WHERE nspname = %s", (self.destination.namespace,)
            ).fetchone()
            self.assertIsNone(remaining)


if __name__ == "__main__":
    unittest.main()
