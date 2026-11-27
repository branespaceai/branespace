"""Native PostgreSQL lease/reset behavior in an explicitly disposable namespace."""

import os
import unittest

from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class PostgreSQLConnectionOwnerTests(PostgreSQLRestoreFixture):
    def test_closed_event_factory_denies_native_release_loss_without_replaying_commit(self):
        from unittest.mock import patch

        from branespace.data_layer.common.transactions.canonical_commands import event_commands
        from branespace.kernel.ports.substrate.events import CanonicalEventAppend
        from branespace.kernel.ports.substrate.transactions import TransactionCommittedCleanupError

        provider = self.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(session.admitted_history)
        command = CanonicalEventAppend(
            history, "fixture.cleanup.commit", None, "fixture.cleanup", {"known": "event"}
        )
        append, committed = event_commands._append, []

        def lose_native_after_commit(owner, *args, **kwargs):
            event = append(owner, *args, **kwargs)
            committed.append(event)
            owner._session._connection.native_for_validation().close()
            return event

        with (
            patch.object(event_commands, "_append", lose_native_after_commit),
            patch.object(event_commands, "_require_physical_completion") as caller_guard,
            self.assertRaises(TransactionCommittedCleanupError),
        ):
            provider.append_canonical_event(command)
        self.assertEqual(len(committed), 1)
        # Native cleanup withholds success before the caller's completion check.
        caller_guard.assert_not_called()
        with provider.session(readonly=True) as session, session.read_snapshot():
            found = session.events.list_events_by_type(event_types=(command.event_type,))
        self.assertEqual(found, tuple(committed))
        self.assertEqual(found[0].payload, command.payload)

    def test_standalone_recovery_read_confirms_cleanup_inside_exception_handler(self):
        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLCleanupReceipt,
            runtime_connection,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            PostgreSQLUnitOfWork,
            postgresql_read_snapshot,
        )

        receipt = PostgreSQLCleanupReceipt()
        try:
            raise RuntimeError("fixture operation needs recovery")
        except RuntimeError:
            with runtime_connection(
                self.runtime, readonly=True, cleanup_receipt=receipt
            ) as connection:
                transactions = PostgreSQLUnitOfWork(connection)
                receipt.retirement = transactions.retire
                with (
                    postgresql_read_snapshot(connection, transactions=transactions),
                    connection.execute("SELECT 1 AS recovered") as cursor,
                ):
                    self.assertEqual(cursor.fetchone(), {"recovered": 1})
            self.assertTrue(receipt.confirmed)
            self.assertTrue(receipt.disposal_confirmed)
            self.assertTrue(connection.closed)

    def test_short_warm_scopes_never_reuse_a_discarded_driver_prepared_name(self):
        provider = self.provider()
        backend = None
        for value in range(12):
            with provider.session(readonly=True) as session:
                row = session._connection.execute(
                    "SELECT pg_backend_pid() AS pid, %s::integer AS value", (value,)
                ).fetchone()
                backend = row["pid"] if backend is None else backend
                self.assertEqual(row, {"pid": backend, "value": value})
                self.assertIsNone(session._connection.prepare_threshold)
        self.assertEqual((self.connections.state().active, self.connections.state().idle), (0, 1))

    def test_warm_native_reuse_resets_settings_locks_temp_and_prepared_state(self):
        from psycopg.rows import tuple_row

        provider = self.provider()
        query = "SELECT %s::integer AS synthetic_value"
        with provider.session() as session:
            connection = session._connection
            first_pid = connection.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
            original_name = connection.execute("SHOW application_name").fetchone()[
                "application_name"
            ]
            connection.execute("SET application_name = 'lease_reset_fixture'")
            connection.execute("SELECT pg_advisory_lock(77123, 441)")
            connection.execute("CREATE TEMP TABLE lease_reset_fixture(id integer)")
            connection.execute("PREPARE lease_reset_fixture AS SELECT 1")
            for value in range(8):
                self.assertEqual(
                    connection.execute(query, (value,)).fetchone()["synthetic_value"], value
                )
            retained = connection.execute("SELECT 1 AS retained")
            connection.row_factory = tuple_row
        self.assertEqual((self.connections.state().active, self.connections.state().idle), (0, 1))
        with provider.session() as session:
            connection = session._connection
            self.assertEqual(
                connection.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"], first_pid
            )
            self.assertEqual(
                connection.execute("SHOW application_name").fetchone()["application_name"],
                original_name,
            )
            self.assertFalse(
                connection.execute("SELECT pg_advisory_unlock(77123, 441) AS owned").fetchone()[
                    "owned"
                ]
            )
            self.assertIsNone(
                connection.execute(
                    "SELECT to_regclass('pg_temp.lease_reset_fixture') AS relation"
                ).fetchone()["relation"]
            )
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) AS n FROM pg_prepared_statements WHERE name='lease_reset_fixture'"
                ).fetchone()["n"],
                0,
            )
            for value in range(8):
                self.assertEqual(
                    connection.execute(query, (value,)).fetchone()["synthetic_value"], value
                )
            with self.assertRaises(TransactionScopeError):
                retained.fetchone()

    def test_logical_confirmation_releases_borrow_and_preserves_sibling(self):
        provider = self.provider()
        first, sibling = provider.preparation_reader(), provider.preparation_reader()
        self.addCleanup(first.close)
        self.addCleanup(sibling.close)
        for reader in (first, sibling, first):
            self.assertEqual(reader.observe_current().history.identity, self.identity)
            self.assertEqual(
                (self.connections.state().active, self.connections.state().idle), (0, 1)
            )
        first.close()
        self.assertEqual(sibling.observe_current().history.identity, self.identity)
        self.assertFalse(self.connections.state().closed)

    def test_unknown_rollback_after_logical_close_is_not_reused_or_retried(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        )

        provider = self.provider()
        with self.assertRaises(TransactionOutcomeUnknownError), provider.session() as session:
            original_pid = session._connection.execute("SELECT pg_backend_pid() AS pid").fetchone()[
                "pid"
            ]
            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                session.transaction() as scope,
            ):
                session._connection.close()
            self.assertEqual(scope.outcome, "unknown")
        self.assertEqual(self.connections.state().owned, 0)
        with provider.session() as session:
            pid = session._connection.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
            self.assertNotEqual(original_pid, pid)
