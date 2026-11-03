"""Real SQLite reuse, authority retirement and physical binding fencing."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Event, Lock
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.extensions.configuration.composition import (
    SQLitePluginConfigurationProvider,
)
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.data_layer.sqlite.runtime.provider import compose_core_storage
from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
    SQLiteProfilePreparationChangeReader,
)
from branespace.data_layer.sqlite.transactions.resources import (
    SQLiteCleanupReceipt,
    SQLiteConnectionOwner,
    ordinary_connection,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionScopeError,
)
from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext


class SQLiteOwnerTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "core.sqlite3"
        with closing(sqlite3.connect(self.path)) as setup, setup:
            setup.execute("CREATE TABLE sample(value INTEGER)")
            setup.execute("INSERT INTO sample VALUES (1)")
        self.owner = SQLiteConnectionOwner(self.path)

    def tearDown(self):
        if not self.owner.state().cleanup_failures:
            self.owner.close()
            self.assertEqual(self.owner.state().owned, 0)

    def test_private_closed_reads_reuse_only_their_immutable_native_profile(self):
        with self.owner.connection(readonly=True) as ordinary:
            generic_native = ordinary.native_for_validation()
            ordinary.execute("PRAGMA busy_timeout=37").close()
        retirement = []
        with self.owner._closed_read_connection(retirement=retirement) as first:
            native = first.native_for_validation()
            self.assertIsNot(native, generic_native)
            retirement.append(SQLiteUnitOfWork(first))
            for source in ("PRAGMA busy_timeout=7", "PRAGMA query_only=OFF", "BEGIN"):
                with self.assertRaises(sqlite3.DatabaseError):
                    first.execute(source)
            captured = first.execute
            cursor = first.execute("SELECT value FROM sample")
            self.assertEqual(cursor.fetchone()[0], 1)
        with self.assertRaises(TransactionScopeError):
            cursor.fetchone()
        statements = []
        native.set_trace_callback(statements.append)
        retirement = []
        with self.owner._closed_read_connection(retirement=retirement) as second:
            retirement.append(SQLiteUnitOfWork(second))
            self.assertIs(second.native_for_validation(), native)
            with self.assertRaises(TransactionScopeError):
                captured("SELECT value FROM sample")
            self.assertEqual(second.execute("SELECT value FROM sample").fetchone()[0], 1)
        native.set_trace_callback(None)
        self.assertEqual(statements, ["SELECT value FROM sample"])

    def test_confirmation_reuses_idle_profiles_but_keeps_live_physical_independence(self):
        for closed in (False, True):

            def read(*, confirmation=False, closed=closed):
                return (
                    self.owner._closed_read_connection(retirement=(), confirmation=confirmation)
                    if closed
                    else self.owner.connection(readonly=True, confirmation=confirmation)
                )

            with read(confirmation=True) as first:
                native = first.native_for_validation()
                first.execute("SELECT value FROM sample").close()
            with read() as ordinary:
                self.assertIs(ordinary.native_for_validation(), native)
                with read(confirmation=True) as independent:
                    self.assertIsNot(independent.native_for_validation(), native)
                    self.assertEqual(self.owner.state().active, 2)
                    self.assertEqual(
                        independent.execute("SELECT value FROM sample").fetchone()[0], 1
                    )
            with self.assertRaises(TransactionScopeError):
                first.execute("SELECT value FROM sample")
            with read(confirmation=True) as subsequent:
                self.assertIs(subsequent.native_for_validation(), native)

    def test_fixed_writer_uses_certified_queue_settings_and_rejects_callback_pragmas(self):
        from branespace.data_layer.sqlite.transactions.fixed_refresh import _FixedRefreshUnitOfWork

        retirement = []
        with self.owner._closed_write_connection(
            wait_for_locks=False, retirement=retirement
        ) as first:
            native = first.native_for_validation()
            transactions = _FixedRefreshUnitOfWork(
                first, filename=self.path.resolve(), timeout_ms=0
            )
            retirement.append(transactions)
            transactions._install_phase_guard()
            statements = []
            native.set_trace_callback(statements.append)
            with transactions.transaction():
                before = transactions.mutation_witness()
                with self.assertRaises(sqlite3.DatabaseError):
                    first.execute("PRAGMA busy_timeout=99")
                self.assertNotEqual(before, transactions.mutation_witness())
                first.execute("SELECT value FROM sample").close()
            transactions._close_phase_guard()

            native.set_trace_callback(None)
        self.assertEqual(statements, ["BEGIN IMMEDIATE", "SELECT value FROM sample", "COMMIT"])
        retirement = []
        with self.owner._closed_write_connection(
            wait_for_locks=True, retirement=retirement
        ) as second:
            self.assertIsNot(second.native_for_validation(), native)
            transactions = _FixedRefreshUnitOfWork(
                second, filename=self.path.resolve(), timeout_ms=5000
            )
            retirement.append(transactions)
            transactions._install_phase_guard()
            with transactions.transaction():
                self.assertEqual(transactions._timeout_current, 5000)
            transactions._close_phase_guard()

    def test_fixed_writer_caught_timeout_mutation_still_rolls_back_owner_work(self):
        from types import SimpleNamespace

        from branespace.data_layer.authorization_journal.phase.closed import (
            _FACTORY,
            ClosedRefreshPhase,
        )
        from branespace.data_layer.sqlite.transactions.fixed_refresh import _FixedRefreshUnitOfWork

        retirement = []
        with self.owner._closed_write_connection(
            wait_for_locks=False, retirement=retirement
        ) as connection:
            transactions = _FixedRefreshUnitOfWork(
                connection, filename=self.path.resolve(), timeout_ms=0
            )
            retirement.append(transactions)
            transactions._install_phase_guard()
            session = SimpleNamespace(transactions=transactions, _connection=connection)
            with self.assertRaises(TransactionScopeError), transactions.transaction() as scope:
                phase = ClosedRefreshPhase(_FACTORY, session, scope, None, "sqlite")
                transactions._storage_phase = phase
                try:
                    connection.execute("UPDATE sample SET value=2").close()
                    checkpoint = phase.checkpoint(scope)
                    with self.assertRaises(sqlite3.DatabaseError):
                        connection.execute("PRAGMA busy_timeout=37")
                    phase.require_unchanged(scope, checkpoint)
                finally:
                    phase.close()
                    transactions._storage_phase = None
            self.assertEqual(connection.execute("SELECT value FROM sample").fetchone()[0], 1)
            transactions._close_phase_guard()

    def test_lazy_exact_native_reuse_across_threads_resets_row_and_timeout_settings(self):
        self.assertEqual(self.owner.state().owned, 0)
        with self.owner.connection() as first:
            native = first.native_for_validation()
            self.assertIs(type(native), sqlite3.Connection)
            cursor = first.execute("SELECT value FROM sample")
            self.assertEqual(cursor.fetchall()[0][0], 1)
            cursor.close()
            first.row_factory = None
            first.text_factory = bytes
            first.execute("PRAGMA busy_timeout=37").close()
        self.assertEqual((self.owner.state().active, self.owner.state().idle), (0, 1))
        with self.assertRaises(TransactionScopeError):
            first.execute("SELECT value FROM sample")

        def read():
            with self.owner.connection() as second:
                self.assertIs(second.native_for_validation(), native)
                self.assertIs(second.row_factory, sqlite3.Row)
                self.assertIs(second.text_factory, str)
                self.assertEqual(second.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
                return second.execute("SELECT value FROM sample").fetchone()[0]

        with ThreadPoolExecutor(max_workers=1) as executor:
            self.assertEqual(executor.submit(read).result(timeout=2), 1)

    def test_active_native_use_on_a_foreign_thread_is_denied(self):
        with self.owner.connection() as connection, ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(connection.execute, "SELECT value FROM sample")
            with self.assertRaises(TransactionScopeError):
                future.result(timeout=2)

    def test_runtime_profile_attestation_expires_and_rejects_escaped_leases(self):
        with self.owner.connection() as first, ThreadPoolExecutor(max_workers=1) as executor:
            first.require_runtime_profile()
            future = executor.submit(first.require_runtime_profile)
            with self.assertRaises(TransactionScopeError):
                future.result(timeout=2)
            native = first.native_for_validation()
        with self.owner.connection() as second:
            self.assertIs(second.native_for_validation(), native)
            with self.assertRaises(TransactionScopeError):
                first.require_runtime_profile()
            second.require_runtime_profile()
            second.set_authorizer(lambda *_: sqlite3.SQLITE_OK)
            with self.assertRaises(TransactionScopeError):
                second.require_runtime_profile()
        with self.owner.connection() as third:
            self.assertIsNot(third.native_for_validation(), native)
            third.require_runtime_profile()

    def test_facet_cannot_borrow_an_owner_for_another_path(self):
        foreign = self.path.with_name("foreign.sqlite3")
        with (
            self.assertRaises(CoreStorageUnavailable),
            ordinary_connection(
                foreign,
                owner=self.owner,
                readonly=True,
            ),
        ):
            self.fail("A foreign facet borrowed this owner's selected database")
        self.assertEqual(self.owner.state().owned, 0)

    def test_phase_authorizer_and_transaction_owner_expire_before_reuse(self):
        retirement = []
        with self.owner.connection(retirement=retirement) as connection:
            native = connection.native_for_validation()
            manager = SQLiteUnitOfWork(connection)
            manager._install_phase_guard()
            retirement.append(manager)
            with manager.transaction() as scope:
                connection.execute("UPDATE sample SET value=2").close()
                manager.require_active(scope)
            with self.assertRaises(TransactionScopeError):
                manager.require_active(scope)
        with self.owner.connection() as second:
            self.assertIs(second.native_for_validation(), native)
            self.assertEqual(second.execute("SELECT value FROM sample").fetchone()[0], 2)
            with self.assertRaises(TransactionScopeError), manager.transaction():
                self.fail("Retired UOW entered a later borrow")

    def test_failed_body_discards_and_preserves_the_original_exception(self):
        original = LookupError("original body")
        with self.assertRaises(LookupError) as caught, self.owner.connection() as connection:
            raise original
        self.assertIs(caught.exception, original)
        self.assertEqual(self.owner.state().owned, 0)
        with self.assertRaises(TransactionScopeError):
            connection.execute("SELECT 1")

    def test_caught_uncertain_outcome_never_returns_the_transport_to_idle(self):
        retirement = []
        with self.owner.connection(retirement=retirement) as connection:
            native = connection.native_for_validation()
            manager = SQLiteUnitOfWork(connection)
            retirement.append(manager)
            manager.mark_rollback_uncertain(connection)
        self.assertEqual(self.owner.state().owned, 0)
        with self.owner.connection() as next_connection:
            self.assertIsNot(next_connection.native_for_validation(), native)

    def test_unfinished_transaction_is_a_scope_failure_and_fences_reuse(self):
        with self.assertRaises(TransactionScopeError), self.owner.connection() as connection:
            connection.execute("BEGIN").close()
            connection.execute("UPDATE sample SET value=8").close()
        self.assertEqual(self.owner.state().cleanup_failures, 1)
        with closing(sqlite3.connect(self.path)) as verify:
            self.assertEqual(verify.execute("SELECT value FROM sample").fetchone()[0], 1)
        with self.assertRaises(CoreStorageUnavailable):
            self.owner.close()

    def test_postcommit_retirement_failure_fences_without_false_commit_failure(self):
        retirement = []
        cleanup = SQLiteCleanupReceipt()
        with self.owner.connection(retirement=retirement, cleanup_receipt=cleanup) as connection:
            manager = SQLiteUnitOfWork(connection)
            retirement.append(manager)
            with manager.transaction():
                connection.execute("UPDATE sample SET value=4").close()
            manager.retire = lambda: (_ for _ in ()).throw(RuntimeError("retirement failed"))
        self.assertEqual(self.owner.state().cleanup_failures, 1)
        self.assertTrue(manager.acknowledged_commit)
        self.assertFalse(cleanup.confirmed)
        with closing(sqlite3.connect(self.path)) as verify:
            self.assertEqual(verify.execute("SELECT value FROM sample").fetchone()[0], 4)
        with self.assertRaises(CoreStorageUnavailable), self.owner.connection():
            self.fail("Failed reset reused a physical resource")
        with self.assertRaises(CoreStorageUnavailable):
            self.owner.close()

    def test_read_retirement_failure_cannot_publish_a_successful_boundary(self):
        retirement = []
        with (
            self.assertRaises(CoreStorageUnavailable),
            self.owner.connection(retirement=retirement, readonly=True) as connection,
        ):
            manager = SQLiteUnitOfWork(connection)
            retirement.append(manager)
            connection.execute("SELECT value FROM sample").fetchall()
            manager.retire = lambda: (_ for _ in ()).throw(RuntimeError("retirement failed"))
        self.assertEqual(self.owner.state().cleanup_failures, 1)
        with self.assertRaises(CoreStorageUnavailable):
            self.owner.close()

    def test_replaced_inode_never_adopts_a_new_database(self):
        with self.owner.connection() as connection:
            connection.execute("SELECT 1").close()
        replaced = self.path.with_name("old.sqlite3")
        self.path.rename(replaced)
        with closing(sqlite3.connect(self.path)) as replacement, replacement:
            replacement.execute("CREATE TABLE other(value INTEGER)")
        with self.assertRaises(CoreStorageUnavailable), self.owner.connection():
            self.fail("Replacement database was adopted")
        self.path.unlink()
        replaced.rename(self.path)
        with self.assertRaises(CoreStorageUnavailable), self.owner.connection():
            self.fail("Binding fence was undone by changing back")

    def test_connection_local_mutations_are_not_admitted(self):
        with self.owner.connection() as connection:
            for statement in (
                "CREATE TEMP TABLE shadow(value INTEGER)",
                "ATTACH DATABASE ':memory:' AS other",
                "PRAGMA foreign_keys=OFF",
                "PRAGMA query_only=OFF",
            ):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.DatabaseError):
                    connection.execute(statement)

    def test_callback_registration_discards_without_leaking_to_another_borrower(self):
        with self.owner.connection() as connection:
            connection.create_function("borrowed_function", 0, lambda: 7)
            self.assertEqual(connection.execute("SELECT borrowed_function()").fetchone()[0], 7)
        self.assertEqual(self.owner.state().owned, 0)
        self.assertEqual(self.owner.state().cleanup_failures, 0)
        with self.owner.connection() as current, self.assertRaises(sqlite3.OperationalError):
            current.execute("SELECT borrowed_function()")

    def test_shutdown_fences_active_borrowers_and_closes_after_they_settle(self):
        with self.owner.connection() as connection:
            native = connection.native_for_validation()
            with self.assertRaises(CoreStorageUnavailable):
                self.owner.close()
            with self.assertRaises(CoreStorageUnavailable), self.owner.connection(readonly=True):
                self.fail("Shutdown admitted new work")
        self.owner.close()
        self.assertEqual(self.owner.state().owned, 0)
        with self.assertRaises(sqlite3.ProgrammingError):
            native.execute("SELECT 1")

    def test_confirmation_keeps_an_independent_reserved_transport(self):
        with self.owner.connection() as writer:
            with (
                self.owner.connection(readonly=True) as nested,
                self.owner.connection(readonly=True, confirmation=True) as confirmation,
            ):
                self.assertEqual(
                    len(
                        {
                            id(item.native_for_validation())
                            for item in (writer, nested, confirmation)
                        }
                    ),
                    3,
                )
                self.assertEqual(self.owner.state().active, 3)
            with self.assertRaises(TransactionScopeError), self.owner.connection():
                self.fail("Nested writer acquired a resource")


class SQLiteSelectedOwnerTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "core.sqlite3"
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        SQLiteCoreStorageBootstrap(self.path).initialize(self.identity)
        self.revision = CoreStorageRevision(self.identity, 1, "b" * 64, "a" * 64)
        self.history = CoreHistoryAdmission(self.identity, self.identity.history_id)
        self.owner = SQLiteConnectionOwner(self.path)
        self.addCleanup(self.owner.close)
        self.provider = SQLiteConversationStorageProvider(
            self.path, expected_identity=self.identity, connection_owner=self.owner
        )

    def test_ordinary_snapshot_and_writer_reuse_history_without_sql_guard_reads(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        for pooled in (False, True):
            provider = self.provider if pooled else replace(self.provider, connection_owner=None)
            for readonly in (False, True):
                label = f"{pooled}_{readonly}"
                with self.subTest(pooled=pooled, readonly=readonly), provider.session(
                    readonly=readonly
                ) as session:
                    boundary = session.read_snapshot if readonly else session.transaction
                    with boundary() as scope:
                        first = session.history.current()
                        checkpoint = None if readonly else session.transactions.phase_checkpoint(scope)
                        with meter.enabled(), meter.measure(label):
                            for _ in range(3):
                                self.assertEqual(session.history.current(), first)
                                if not readonly:
                                    session.transactions.require_phase_unchanged(scope, checkpoint)
                    with boundary(), meter.enabled(), meter.measure(label + "_next"):
                        self.assertEqual(session.history.current(), first)
        report = meter.report()
        self.assertTrue(report["valid"])
        for label, counts in report["windows"].items():
            actual = counts.get("product", {}).get("execute", 0)
            if label.endswith("_next"):
                self.assertGreater(actual, 0)
            else:
                self.assertEqual(actual, 0, label)

    def test_ordinary_rolled_back_write_invalidates_history_and_callback_checkpoint(self):
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore

        with self.provider.session() as session, session.transaction() as scope:
            expected = session.history.current()
            checkpoint = session.transactions.phase_checkpoint(scope)
            session._connection.execute("SAVEPOINT callback").close()
            event = session.events.append(
                event_type="fixture.rollback", source="fixture", actor_id=None, payload={}
            )
            session._connection.execute("ROLLBACK TO callback").close()
            session._connection.execute("RELEASE callback").close()
            with self.assertRaises(TransactionScopeError):
                session.transactions.require_phase_unchanged(scope, checkpoint)
            with patch.object(
                SQLiteHistoryStore, "_inspect", autospec=True,
                side_effect=SQLiteHistoryStore._inspect,
            ) as read:
                self.assertEqual(session.history.current(), expected)
                self.assertEqual(session.history.current(), expected)
                self.assertEqual(read.call_count, 2)
            self.assertIsNone(session.events.get_event(event.id))

    def test_ordinary_transaction_owner_rejects_unowned_boundaries_and_ddl(self):
        for statement in ("COMMIT", "ROLLBACK", "DROP TABLE events", "PRAGMA schema_version=9"):
            with (self.subTest(statement=statement), self.assertRaises(TransactionScopeError),
                  self.provider.session() as session, session.transaction() as scope):
                checkpoint = session.transactions.phase_checkpoint(scope)
                with self.assertRaises(sqlite3.DatabaseError):
                    session._connection.execute(statement)
                self.assertTrue(session._connection.in_transaction)
                session.transactions.require_phase_unchanged(scope, checkpoint)
        self.assertEqual(self.owner.state().active, 0)

    def test_ordinary_fact_reuse_rejects_an_escaped_native_profile(self):
        with (self.assertRaises(TransactionScopeError),
              self.provider.session(readonly=True) as session, session.read_snapshot()):
            session.history.current()
            session._connection.create_function("fixture_escape", 0, lambda: 1)
            session.history.current()
        self.assertEqual(self.owner.state().owned, 0)

    def test_ordinary_repositories_can_own_reads_outside_an_outer_snapshot(self):
        selectors = dict(caller_plugin_id="fixture.reader", capability_name="fixture.read", risk_class="low")
        identity = str(uuid4())
        for provider in (self.provider, replace(self.provider, connection_owner=None)):
            with provider.session(readonly=True) as session:
                reads = (
                    ("permission", lambda: session.permissions.get(**selectors)),
                    ("scoped_permission", lambda: session.scoped_permissions.get(
                        **selectors, authority_scope_schema_id="fixture.scope.v1",
                        authority_scope_digest="sha256:" + "1" * 64,
                    )),
                    ("connection", lambda: session.connections.get(identity)),
                    ("routing", lambda: session.routing_profiles.get("preset_" + uuid4().hex)),
                    ("registry", lambda: session.registry_sources.get("registry_source_" + uuid4().hex)),
                    ("relevance", lambda: session.relevance_queries.get(identity)),
                )
                for name, read in reads:
                    with self.subTest(reader=name, pooled=provider.connection_owner is not None):
                        self.assertFalse(session._connection.in_transaction)
                        self.assertIsNone(read())
                        self.assertFalse(session._connection.in_transaction)

    def test_selected_writer_uses_owned_settings_without_metadata_queries(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        for wait in (False, True):
            label = "waiting" if wait else "nonblocking"
            with (self.provider.phase_session(wait_for_locks=wait) as owner,
                  meter.enabled(), meter.measure(label),
                  owner.admitted_transaction() as (session, _, _)):
                with meter.fixture("inspect_timeout"):
                    timeout = session._connection.execute("PRAGMA busy_timeout").fetchone()[0]
                self.assertEqual(timeout, 5000 if wait else 0)
        report = meter.report()
        self.assertTrue(report["valid"])
        for label, expected in (("nonblocking", 0), ("waiting", 2)):
            calls = [call for call in report["calls"] if call["window"] == label
                     and call["method"] == "execute" and not call["fixture"]
                     and any("/write_queue.py:" in site and site.endswith((
                         ":_file_admission", ":_change_timeout",
                     )) for site in call["sites"])]
            self.assertEqual(len(calls), expected)

    def test_current_pulse_keeps_two_borrowers_and_reads_only_committed_events(self):
        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        first = reader.observe_current()
        with self.provider.session() as writer, writer.transaction() as scope:
            writer.events.append_in_current_transaction(
                scope=scope,
                event_type="fixture.uncommitted_pulse",
                source="fixture",
                actor_id=None,
                payload={},
            )
            with self.provider.session(readonly=True) as nested, nested.read_snapshot():
                self.assertEqual(self.owner.state().active, 2)
                self.assertEqual(reader.observe_current(cursor=first.cursor).cursor, first.cursor)
                self.assertEqual(self.owner.state().active, 2)
        committed = reader.observe_current(cursor=first.cursor)
        self.assertGreater(committed.cursor.sequence, first.cursor.sequence)
        self.assertEqual(reader.read(cursor=first.cursor).cursor, committed.cursor)
        self.assertEqual(self.owner.state().active, 0)

    def test_selected_writer_setting_changes_discard_even_after_value_restoration(self):
        for statement in ("PRAGMA busy_timeout=7", "PRAGMA main.busy_timeout(7)"):
            with self.subTest(statement=statement):
                with (self.provider.phase_session(wait_for_locks=False) as owner,
                      owner.admitted_transaction() as (session, _, _)):
                    native = session._connection.native_for_validation()
                    session._connection.execute(statement).close()
                    session._connection.execute("PRAGMA busy_timeout=0").close()
                    self.assertIsNone(session.transactions._writer_timeout)
                with self.assertRaises(sqlite3.ProgrammingError):
                    native.execute("SELECT 1")
                with (self.provider.phase_session(wait_for_locks=False) as next_owner,
                      next_owner.admitted_transaction() as (session, _, _)):
                    self.assertIsNot(session._connection.native_for_validation(), native)
                    self.assertEqual(session._connection.execute("PRAGMA busy_timeout").fetchone()[0], 0)

    def test_selected_writer_keeps_the_original_queue_deadline_and_restores_timeout(self):
        from branespace.data_layer.sqlite.transactions import write_queue

        with self.provider.phase_session() as owner:
            native = owner._session._connection.native_for_validation()
            statements = []
            native.set_trace_callback(statements.append)
            try:
                with (patch.object(write_queue, "monotonic", side_effect=[0.0, 0.0, 0.25]),
                      owner.admitted_transaction() as (session, _, _)):
                    self.assertEqual(session._connection.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
            finally:
                native.set_trace_callback(None)
        changes = [sql for sql in statements if sql.startswith("PRAGMA busy_timeout =")]
        self.assertEqual(changes, ["PRAGMA busy_timeout = 4750", "PRAGMA busy_timeout = 5000"])
        self.assertNotIn("PRAGMA database_list", statements)

    def test_selected_writer_restore_failure_rolls_back_and_discards_settings(self):
        from branespace.data_layer.sqlite.transactions import write_queue
        from branespace.data_layer.transactions.leased_handles import LeaseConnection
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        original = LeaseConnection.__getattr__
        entered = False
        with self.assertRaises(ConversationStorageError), self.provider.phase_session() as owner:
            connection = owner._session._connection
            native = connection.native_for_validation()

            def method(view, name):
                operation = original(view, name)
                if view is not connection or name != "execute":
                    return operation

                def execute(sql, *args, **kwargs):
                    if sql == "PRAGMA busy_timeout = 5000":
                        raise sqlite3.OperationalError("synthetic timeout restoration failure")
                    return operation(sql, *args, **kwargs)
                return execute

            with (patch.object(write_queue, "monotonic", side_effect=[0.0, 0.0, 0.25]),
                  patch.object(LeaseConnection, "__getattr__", method), owner.admitted_transaction()):
                entered = True
        self.assertFalse(entered)
        self.assertEqual(self.owner.state().active, 0)
        with self.assertRaises(sqlite3.ProgrammingError):
            native.execute("SELECT 1")
        with (self.provider.phase_session(wait_for_locks=False) as next_owner,
              next_owner.admitted_transaction() as (session, _, _)):
            self.assertIsNot(session._connection.native_for_validation(), native)

    def test_selected_writer_does_not_adopt_settings_changed_before_guard_handoff(self):
        original = self.owner.connection

        @contextmanager
        def changed_before_handoff(**options):
            with original(**options) as connection:
                connection.execute("PRAGMA busy_timeout=37").close()
                yield connection

        with (patch.object(self.owner, "connection", changed_before_handoff),
              self.provider.phase_session(wait_for_locks=False) as owner,
              owner.admitted_transaction() as (session, _, _)):
            self.assertIsNone(session.transactions._writer_settings)
            self.assertEqual(session._connection.execute("PRAGMA busy_timeout").fetchone()[0], 37)

    def test_selected_writer_rejects_interleaved_timeout_changes_during_owner_update(self):
        from branespace.data_layer.sqlite.transactions import write_queue

        entered = False
        with self.assertRaises(TransactionScopeError), self.provider.phase_session() as owner:
            native = owner._session._connection.native_for_validation()

            def interleave(sql):
                if sql == "PRAGMA busy_timeout = 4750":
                    native.execute("PRAGMA busy_timeout=2").close()

            native.set_trace_callback(interleave)
            try:
                with (patch.object(write_queue, "monotonic", side_effect=[0.0, 0.0, 0.25]),
                      owner.admitted_transaction()):
                    entered = True
            finally:
                native.set_trace_callback(None)
        self.assertFalse(entered)
        self.assertEqual(self.owner.state().active, 0)

    def test_current_pulse_never_publishes_after_failed_native_release(self):
        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        original = self.owner._closed_read_connection

        @contextmanager
        def failed_release(**options):
            self.assertTrue(options["confirmation"])
            with original(**options) as connection:
                yield connection
            raise CoreStorageUnavailable("synthetic read release failure")

        with (
            patch.object(self.owner, "_closed_read_connection", failed_release),
            self.assertRaises(ProfilePreparationChangesUnavailable),
        ):
            reader.observe_current()
        self.assertIsNone(reader._identity)
        self.assertEqual(self.owner.state().active, 0)

    def test_ordinary_borrower_preserves_protected_projection_authorizer(self):
        with self.provider.session() as session, session.transaction():
            for statement in (
                "UPDATE conversation_relevance_state SET eligible_count=99",
                "DELETE FROM core_schema_current",
                "UPDATE kernel_migrations SET name=name",
                "UPDATE local_identity_fact_state SET revision=2",
                "DELETE FROM scoped_grant_fact_state",
                "UPDATE scoped_grant_invalid_state SET revision=2",
            ):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.DatabaseError):
                    session._connection.execute(statement)

    def test_eighteen_coordinated_requests_keep_five_physical_connections_and_drain(self):
        from tests.unit.substrate.storage.resources.test_connections import wait_state

        services = compose_core_storage(CoreStorageContext(self.revision, self.path, None))
        self.addCleanup(services.close)
        provider, configuration = services.conversations, services.configuration
        owner = provider.connection_owner
        held, release, lock = [Event(), Event()], Event(), Lock()
        completed, waits, owned = [], [], []

        def blocker(index):
            with provider.session(readonly=True), configuration.session(readonly=True):
                if index == 0:
                    with owner.connection(readonly=True, confirmation=True) as confirmation:
                        self.assertEqual(confirmation.execute("SELECT 1").fetchone()[0], 1)
                        held[index].set()
                        self.assertTrue(release.wait(1.5), "Coordinated roots were not released")
                else:
                    held[index].set()
                    self.assertTrue(release.wait(1.5), "Coordinated roots were not released")

        def queued(index):
            began = monotonic()
            readonly = index % 2 == 0
            with provider.session(readonly=readonly) as session:
                with session.read_snapshot() if readonly else session.transaction():
                    if readonly:
                        self.assertIsNotNone(session.events.get_event_at_sequence(1))
                    else:
                        session.events.append(
                            event_type="fixture.capacity.recorded",
                            source="fixture.capacity",
                            actor_id=None,
                            payload={"ordinal": index},
                        )
                with lock:
                    completed.append(index)
                    waits.append(monotonic() - began)
                    owned.append(owner.state().owned)

        def excess():
            with provider.session(readonly=True):
                self.fail("A nineteenth outstanding ordinary request was admitted")

        with ThreadPoolExecutor(max_workers=19) as executor:
            blockers = [executor.submit(blocker, index) for index in range(2)]
            try:
                self.assertTrue(all(event.wait(1) for event in held))
                pending = []
                for index in range(16):
                    pending.append(executor.submit(queued, index))
                    wait_state(
                        owner._owner, lambda state, count=index + 1: state.root_waiters == count
                    )
                state = owner.state()
                self.assertEqual(
                    (state.roots, state.root_waiters, state.active, state.owned), (2, 16, 5, 5)
                )
                with self.assertRaises(TransactionAdmissionBusy):
                    executor.submit(excess).result(timeout=1)
                release.set()
                for future in pending:
                    future.result(timeout=2)
            finally:
                release.set()
            for future in blockers:
                future.result(timeout=2)
        self.assertEqual(sorted(completed), list(range(16)))
        self.assertLess(max(waits), 2)
        self.assertLessEqual(max(owned), 5)
        self.assertEqual((owner.state().active, owner.state().root_waiters), (0, 0))
        self.burst_observation = dict(
            requests=18,
            queued=16,
            physical_peak=max(owned),
            tail_seconds=max(waits),
            completed=len(completed) + 2,
            canonical_writes=8,
        )
        with provider.session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events_by_type(event_types=("fixture.capacity.recorded",))
            self.assertEqual(
                sorted(event.payload["ordinal"] for event in events), list(range(1, 16, 2))
            )
        services.close()
        self.assertEqual(owner.state().owned, 0)

    def test_all_composed_ordinary_facets_share_one_lazy_owner(self):
        services = compose_core_storage(CoreStorageContext(self.revision, self.path, None))
        self.addCleanup(services.close)
        owner = services.conversations.connection_owner
        self.assertIs(services.configuration.connection_owner, owner)
        self.assertIs(services.statistics._connection_owner, owner)
        self.assertIs(services.browser_bindings._connection_owner, owner)
        self.assertEqual(owner.state().owned, 0)

        with services.conversations.session(readonly=True) as session:
            connection = session._connection.native_for_validation()
        with services.configuration.session(readonly=True) as session:
            self.assertIs(session._connection.native_for_validation(), connection)
        self.assertEqual(owner.state().owned, 1)
        services.close()
        self.assertEqual(owner.state().owned, 0)

    def test_configured_owner_rejects_changed_or_weakened_pins_before_a_lease(self):
        services = compose_core_storage(
            CoreStorageContext(self.revision, self.path, None, history=self.history)
        )
        self.addCleanup(services.close)
        owner = services.conversations.connection_owner
        valid = dict(
            expected_identity=self.identity,
            expected_revision=self.revision,
            expected_history=self.history,
        )
        changes = (
            {"expected_revision": None},
            {"expected_history": None},
            {"expected_revision": replace(self.revision, revision=2)},
            {"expected_identity": replace(self.identity, store_id=str(uuid4()))},
            {
                "expected_history": replace(
                    self.history, anchor_id=str(uuid4()), anchor_digest="c" * 64
                )
            },
        )
        for changed in changes:
            with (
                self.subTest(changed=changed),
                self.assertRaises(CoreStorageUnavailable),
                ordinary_connection(self.path, owner=owner, readonly=True, **(valid | changed)),
            ):
                self.fail("A configured admission pin was silently changed or weakened")
        self.assertEqual(owner.state().owned, 0)
        with ordinary_connection(self.path, owner=owner, readonly=True, **valid) as connection:
            self.assertEqual(connection.execute("SELECT 1").fetchone()[0], 1)
        # The identity may be supplied by the exact revision/history pin.
        with ordinary_connection(
            self.path,
            owner=owner,
            readonly=True,
            **(valid | {"expected_identity": None}),
        ) as connection:
            self.assertEqual(connection.execute("SELECT 1").fetchone()[0], 1)

    def test_mutating_facets_reuse_primary_writer_and_warm_three_profiles(self):
        from tests.integration.governance.authority.test_local_shell_browser_binding_store import (
            BINDING_ID,
            _registration,
        )
        from tests.integration.substrate.events.test_native_stats import observation

        services = compose_core_storage(CoreStorageContext(self.revision, self.path, None))
        self.addCleanup(services.close)

        def workflow():
            services.statistics.record(observation("pooled-statistics"))
            services.browser_bindings.register(_registration(), active_binding_limit=16)
            self.assertIsNotNone(services.browser_bindings.get(BINDING_ID))
            with (
                services.configuration.session(readonly=True) as configuration,
                configuration.read_snapshot(),
            ):
                configuration.events.list_events()
            with (
                services.conversations.phase_session(readonly=True) as phase,
                phase.admitted_read(),
            ):
                pass

        with patch("sqlite3.connect", wraps=sqlite3.connect) as connect:
            workflow()
            self.assertEqual(connect.call_count, 3)
            workflow()
            self.assertEqual(connect.call_count, 3)
        self.assertEqual(services.conversations.connection_owner.state().active, 0)

    def test_readers_borrow_per_call_and_close_does_not_close_shared_runtime(self):
        reader = self.provider.preparation_reader()
        first = reader.read()
        self.assertEqual((self.owner.state().active, self.owner.state().owned), (0, 1))
        second = reader.read(cursor=first.cursor)
        self.assertFalse(second.invalidate_all)
        reader.close()
        self.assertEqual(self.owner.state().owned, 1)
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.read()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNotNone(session.history.require_current(self.history))

    def test_confirmation_and_read_phases_share_transport_after_guard_retirement(self):
        for _ in range(2):
            with self.provider.phase_session(readonly=True) as phase, phase.admitted_read():
                pass
        self.assertEqual(self.owner.state().owned, 2)
        self.assertEqual(self.owner.state().cleanup_failures, 0)

    def test_preparation_frontier_uses_reserved_readonly_capacity_inside_writer_and_child(self):
        from branespace.data_layer.sqlite.substrate.events import profile_preparation_changes

        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        first = reader.read()
        original = profile_preparation_changes._snapshot
        observed = []

        def inspect(connection, *args):
            self.assertEqual(self.owner.state().active, 3)
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute("DELETE FROM conversation_relevance_messages WHERE 0")
            observed.append(connection.native_for_validation())
            return original(connection, *args)

        with (
            self.provider.session() as writer,
            writer.transactions.transaction(),
            self.provider.session(readonly=True) as child,
            child.read_snapshot(),
        ):
            with patch.object(profile_preparation_changes, "_snapshot", side_effect=inspect):
                current = reader.read(cursor=first.cursor, runtime_only=True)
            self.assertFalse(current.invalidate_all)
            self.assertIsNot(observed[0], writer._connection.native_for_validation())
            self.assertIsNot(observed[0], child._connection.native_for_validation())
            self.assertEqual(self.owner.state().active, 2)
        self.assertEqual(self.owner.state().active, 0)

    def test_old_repository_and_dynamic_reader_are_detached_during_next_borrow(self):
        with self.provider.session(readonly=True) as old:
            old_events = old.events
            old_schema = old.settings_schema_reader(lambda *args: None)
        with self.provider.session(readonly=True) as current, current.read_snapshot():
            with self.assertRaises(TransactionScopeError):
                old_events.list_events()
            with self.assertRaises(TransactionScopeError):
                old_schema._connection.execute("SELECT 1")
            with self.assertRaises(TransactionScopeError):
                old.require_coherent_read()

    def test_partially_stepped_cursor_and_captured_methods_expire_before_next_borrow(self):
        with self.provider.session(readonly=True) as old:
            cursor = old._connection.execute("SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3")
            self.assertEqual(cursor.fetchone()[0], 1)
            saved_fetch = cursor.fetchone
            saved_execute = old._connection.execute
        with self.provider.session(readonly=True) as current:
            for action in (saved_fetch, lambda: saved_execute("SELECT 99")):
                with self.assertRaises(TransactionScopeError):
                    action()
            self.assertEqual(current._connection.execute("SELECT 7").fetchone()[0], 7)

    def test_derived_private_store_keeps_the_revoked_logical_connection(self):
        with (
            self.provider.session(readonly=True) as old,
            patch.object(old.ownership, "require_private_scope"),
        ):
            derived = old.domain_records.for_private_scope(object())
        with self.provider.session(readonly=True), self.assertRaises(TransactionScopeError):
            derived._connection.execute("SELECT 1")

    def test_configuration_retirement_does_not_revoke_other_facets(self):
        configuration = SQLitePluginConfigurationProvider(
            self.path, expected_identity=self.identity, connection_owner=self.owner
        )
        with configuration.session(readonly=True) as old:
            old_settings = old.settings
        with self.provider.session(readonly=True) as current, current.read_snapshot():
            with self.assertRaises(TransactionScopeError):
                old_settings._connection.execute("SELECT 1")
            current.events.list_events()

    def test_standalone_reader_uses_explicit_one_shot_connections(self):
        reader = SQLiteProfilePreparationChangeReader(self.path, expected_identity=self.identity)
        self.addCleanup(reader.close)
        from branespace.data_layer.sqlite.transactions import resources

        with patch.object(
            resources.SQLiteDatabaseSessionFactory,
            "readonly",
            wraps=resources.SQLiteDatabaseSessionFactory(self.path).readonly,
        ) as opens:
            reader.read()
            reader.read()
        self.assertEqual(opens.call_count, 2)


if __name__ == "__main__":
    unittest.main()
