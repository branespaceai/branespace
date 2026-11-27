"""Real SQLite lifetime checks plus explicit native cursor-context differences."""

import asyncio
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager

from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.data_layer.common.transactions.connections.leased_handles import (
    LeaseConnection,
    LeaseHandleCleanupError,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class _Store:
    """Minimal real SQL consumer reproducing a derived repository's copied view."""

    def __init__(self, connection):
        self.connection = connection

    def derived(self):
        return _Store(self.connection)

    def read(self):
        return self.connection.execute("SELECT 17").fetchone()[0]


class LeaseConnectionSQLiteTests(unittest.TestCase):
    def setUp(self):
        self.opened = []

        @contextmanager
        def opener(profile, binding):
            with closing(
                sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
            ) as native:
                self.opened.append(native)
                yield native

        self.owner = ConnectionOwner(binding=lambda: ("disposable", 1), opener=opener)
        self.addCleanup(self.owner.close)

    @contextmanager
    def borrow(self, **options):
        with self.owner.lease("runtime", readonly=False) as lease:
            view = LeaseConnection(lease, **options)
            try:
                yield view
            finally:
                view.retire()
            if not view.discarded:
                lease.mark_reusable()

    def test_direct_derived_stores_and_captured_methods_expire_before_reborrow(self):
        with self.borrow() as first:
            native = first.native_for_validation()
            direct = _Store(first)
            derived = direct.derived()
            execute = first.execute
            self.assertEqual((direct.read(), derived.read()), (17, 17))
        with self.borrow() as second:
            self.assertIs(second.native_for_validation(), native)
            self.assertIsNot(first, second)
            for action in (
                direct.read,
                derived.read,
                lambda: execute("SELECT 1"),
                first.native_for_validation,
            ):
                with self.assertRaises(TransactionScopeError):
                    action()
            self.assertEqual(second.execute("SELECT 23").fetchone(), (23,))
        self.assertEqual(len(self.opened), 1)

    def test_captured_cursor_fetch_and_partial_iterator_are_closed_before_reuse(self):
        with self.borrow() as first:
            cursor = first.execute("SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3")
            native_cursor = cursor._native
            fetch = cursor.fetchone
            self.assertIs(cursor.connection, first)
            iterator = iter(cursor)
            self.assertEqual(next(iterator), (1,))
        with self.borrow() as second:
            for action in (fetch, lambda: next(iterator), lambda: cursor.connection, cursor.close):
                with self.assertRaises(TransactionScopeError):
                    action()
            with self.assertRaises(sqlite3.ProgrammingError):
                native_cursor.fetchone()
            self.assertEqual(second.execute("SELECT 4").fetchone(), (4,))

    def test_temporary_returning_cursors_do_not_remain_alive_and_block_commit(self):
        with self.borrow() as view:
            view.execute("CREATE TABLE sample(value INTEGER)")
            view.execute("BEGIN")
            view.execute("INSERT INTO sample VALUES (17) RETURNING value")
            self.assertEqual(len(view._cursors), 0)
            view.execute("COMMIT")
            self.assertFalse(view.in_transaction)
            self.assertEqual(view.execute("SELECT value FROM sample").fetchone(), (17,))

    def test_cursor_fluent_results_rows_metadata_and_errors_preserve_native_behavior(self):
        with self.borrow() as view:
            view.execute("CREATE TABLE sample(value INTEGER)")
            cursor = view.cursor()
            self.assertIs(cursor.execute("SELECT 1"), cursor)
            self.assertIs(cursor.executemany("INSERT INTO sample VALUES (?)", [(2,), (3,)]), cursor)
            self.assertEqual(cursor.rowcount, 2)
            cursor.arraysize = 2
            self.assertEqual(cursor.arraysize, 2)
            self.assertIs(cursor.execute("SELECT value FROM sample ORDER BY value"), cursor)
            self.assertEqual(cursor.fetchall(), [(2,), (3,)])
            self.assertIs(cursor.connection, view)
            with self.assertRaises(sqlite3.OperationalError):
                cursor.execute("SELECT missing FROM nowhere")
            cursor.close()

    def test_callable_factory_metadata_retains_exact_identity(self):
        with self.borrow(resettable_attributes=("row_factory", "text_factory")) as view:
            view.row_factory, view.text_factory = sqlite3.Row, str
            self.assertIs(view.row_factory, sqlite3.Row)
            self.assertIs(view.text_factory, str)
            cursor = view.cursor()
            self.assertIs(cursor.row_factory, sqlite3.Row)

            def row_factory(cursor, row):
                return tuple(row)

            cursor.row_factory = row_factory
            self.assertIs(cursor.row_factory, row_factory)
            self.assertEqual(cursor.execute("SELECT 1").fetchone(), (1,))
            view.row_factory = None

    def test_connection_context_delegates_commit_and_rollback(self):
        with self.borrow() as view:
            view.execute("CREATE TABLE sample(value INTEGER)")
            with view as entered:
                self.assertIs(entered, view)
                view.execute("BEGIN")
                view.execute("INSERT INTO sample VALUES (1)")
            self.assertFalse(view.in_transaction)
            with self.assertRaises(ValueError), view:
                view.execute("BEGIN")
                view.execute("INSERT INTO sample VALUES (2)")
                raise ValueError("body failed")
            self.assertEqual(view.execute("SELECT value FROM sample").fetchall(), [(1,)])

    def test_sqlite_cursor_context_closes_without_changing_transaction(self):
        with self.borrow() as view:
            view.execute("BEGIN")
            with view.cursor() as cursor:
                self.assertEqual(cursor.execute("SELECT 1").fetchone(), (1,))
            self.assertTrue(view.in_transaction)
            with self.assertRaises(TransactionScopeError):
                cursor.fetchone()
            view.execute("ROLLBACK")

    def test_live_native_accessor_preserves_exact_type_and_thread_checks(self):
        with self.borrow() as view:
            self.assertIs(type(view.native_for_validation()), sqlite3.Connection)
            cursor = view.execute("SELECT 1")
            execute, fetch = view.execute, cursor.fetchone
            with ThreadPoolExecutor(max_workers=1) as executor:
                for action in (view.native_for_validation, lambda: execute("SELECT 2"), fetch):
                    with self.assertRaises(TransactionScopeError):
                        executor.submit(action).result(timeout=1)
            self.assertEqual(fetch(), (1,))

    def test_custody_key_changes_for_every_real_native_operation(self):
        with self.borrow() as view:
            previous = view.native_observation_key(sqlite3.Connection)
            for statement in (
                "CREATE TABLE custody(value)",
                "BEGIN",
                "SAVEPOINT changed",
                "INSERT INTO custody VALUES (1)",
                "ROLLBACK TO changed",
                "RELEASE changed",
                "SELECT * FROM custody",
                "ROLLBACK",
            ):
                with self.subTest(statement=statement), view.cursor() as cursor:
                    self.assertIsNone(view.native_observation_key(sqlite3.Connection))
                    cursor.execute(statement)
                    if cursor.description is not None:
                        cursor.fetchall()
                current = view.native_observation_key(sqlite3.Connection)
                self.assertIsNotNone(current)
                self.assertNotEqual(current, previous)
                previous = current

    def test_custody_key_rejects_raw_exposure(self):
        with self.borrow() as view:
            self.assertIsNotNone(view.native_observation_key(sqlite3.Connection))
            view.native_for_validation()
            self.assertIsNone(view.native_observation_key(sqlite3.Connection))

    def test_custody_key_rejects_failed_calls(self):
        with self.borrow() as view:
            self.assertIsNotNone(view.native_observation_key(sqlite3.Connection))
            with self.assertRaises(sqlite3.OperationalError), view.cursor() as cursor:
                cursor.execute("SELECT missing FROM missing")
            self.assertIsNone(view.native_observation_key(sqlite3.Connection))

    def test_custody_key_rejects_unknown_results(self):
        with self.borrow(resettable_attributes=("row_factory",)) as view:
            self.assertIsNotNone(view.native_observation_key(sqlite3.Connection))
            view.row_factory = lambda cursor, row: object()
            with view.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            self.assertIsNone(view.native_observation_key(sqlite3.Connection))

    def test_raw_alias_survives_real_reset_and_cannot_gain_custody_in_the_next_borrower(self):
        with self.owner.lease("runtime", readonly=False) as lease:
            first = LeaseConnection(lease)
            self.assertIsNotNone(first.native_observation_key(sqlite3.Connection))
            raw = first.native_for_validation()
            raw.execute("CREATE TABLE custody(value INTEGER)").close()
            raw.execute("BEGIN").close()
            raw.execute("INSERT INTO custody VALUES (1)").close()
            first.retire()
            raw.rollback()  # Real acknowledged return/reset of the old writer.
            self.assertFalse(raw.in_transaction)
            lease.mark_reusable()
        with self.borrow() as later:
            self.assertEqual(len(self.opened), 1)
            self.assertIsNone(later.native_observation_key(sqlite3.Connection))
            with later.cursor() as cursor:
                cursor.execute("BEGIN")
                raw.execute("INSERT INTO custody VALUES (2)").close()
                cursor.execute("SELECT value FROM custody")
                self.assertEqual(cursor.fetchall(), [(2,)])
            self.assertIsNone(later.native_observation_key(sqlite3.Connection))
            later.rollback()

    def test_unregistered_cursor_factory_cannot_leave_a_hidden_alias_for_the_next_borrower(self):
        captured = []

        def factory(native):
            captured.append(native)
            return sqlite3.Cursor(native)

        with self.owner.lease("runtime", readonly=False) as lease:
            first = LeaseConnection(lease)
            # This borrower never requests or registers an observation key.
            with first.cursor(factory=factory) as cursor:
                cursor.execute("CREATE TABLE custody(value INTEGER)")
            first.retire()
            captured[0].rollback()
            lease.mark_reusable()
        with self.borrow() as later:
            self.assertEqual(len(self.opened), 1)
            self.assertIsNone(later.native_observation_key(sqlite3.Connection))
            captured[0].execute("INSERT INTO custody VALUES (7)").close()
            with later.cursor() as cursor:
                cursor.execute("SELECT value FROM custody")
                self.assertEqual(cursor.fetchall(), [(7,)])
            self.assertIsNone(later.native_observation_key(sqlite3.Connection))

    def test_custody_key_does_not_trust_an_unacknowledged_cursor_finalizer(self):
        with self.borrow() as view:
            view.execute("SELECT 1")
            self.assertEqual(len(view._cursors), 0)
            self.assertIsNone(view.native_observation_key(sqlite3.Connection))

    def test_custody_key_tracks_setters_and_connection_context_completion(self):
        with self.borrow(resettable_attributes=("row_factory",)) as view:
            original = view.native_observation_key(sqlite3.Connection)
            view.row_factory = None
            assigned = view.native_observation_key(sqlite3.Connection)
            self.assertNotEqual(assigned, original)
            with view:
                entered = view.native_observation_key(sqlite3.Connection)
                self.assertNotEqual(entered, assigned)
            self.assertNotEqual(view.native_observation_key(sqlite3.Connection), entered)

    def test_custody_key_has_exact_thread_task_and_borrower_identity(self):
        with self.borrow() as view:
            original = view.native_observation_key(sqlite3.Connection)
            with (
                ThreadPoolExecutor(max_workers=1) as executor,
                self.assertRaises(TransactionScopeError),
            ):
                executor.submit(view.native_observation_key, sqlite3.Connection).result(timeout=1)

            async def child():
                return view.native_observation_key(sqlite3.Connection)

            async def compare_tasks():
                own = view.native_observation_key(sqlite3.Connection)
                other = await asyncio.create_task(child())
                self.assertNotEqual(own, other)
                self.assertNotEqual(own, original)

            asyncio.run(compare_tasks())
        with self.assertRaises(TransactionScopeError):
            view.native_observation_key(sqlite3.Connection)
        with self.borrow() as later:
            self.assertNotEqual(later.native_observation_key(sqlite3.Connection), original)

    def test_metadata_access_and_setters_are_revoked(self):
        with self.borrow() as view:
            cursor = view.cursor()
            cursor.arraysize = 3
        for action in (
            lambda: view.in_transaction,
            lambda: setattr(view, "row_factory", None),
            lambda: cursor.description,
            lambda: setattr(cursor, "arraysize", 2),
        ):
            with self.assertRaises(TransactionScopeError):
                action()

    def test_unreset_connection_setter_discards_transport(self):
        with self.borrow() as view:
            view.text_factory = bytes
            self.assertTrue(view.discarded)
        self.assertEqual(self.owner.state().owned, 0)

    def test_declared_escape_and_explicit_close_force_single_owner_disposal(self):
        with self.borrow(escape_methods=("set_trace_callback",)) as view:
            view.set_trace_callback(None)
            self.assertTrue(view.discarded)
        self.assertEqual(self.owner.state().owned, 0)
        with self.borrow() as view:
            view.close()
            self.assertTrue(view.discarded)
            with self.assertRaises(TransactionScopeError):
                view.execute("SELECT 1")
        self.assertEqual(self.owner.state().owned, 0)


class _NativeCursor:
    def __init__(self, native):
        self.connection = native
        self.close_calls = 0
        self.entered = self.exited = False
        self.fail_close = False

    def fetchone(self):
        return (1,)

    def close(self):
        self.close_calls += 1
        if self.fail_close:
            raise OSError("private native failure")

    def __enter__(self):
        self.entered = True
        return self

    def __exit__(self, *exception):
        self.exited = True
        if self.connection.context_closes:
            self.close()
        return False


class _NativeConnection:
    def __init__(self, context_closes):
        self.context_closes = context_closes
        self.cursors = []
        self.close_calls = 0

    def cursor(self):
        cursor = _NativeCursor(self)
        self.cursors.append(cursor)
        return cursor

    def close(self):
        self.close_calls += 1


class LeaseConnectionCleanupTests(unittest.TestCase):
    def owner(self, *, context_closes=True):
        native = _NativeConnection(context_closes)

        @contextmanager
        def opener(profile, binding):
            with closing(native):
                yield native

        return ConnectionOwner(binding=lambda: 1, opener=opener), native

    def test_native_cursor_context_semantics_and_close_ownership_are_preserved(self):
        for context_closes in (False, True):
            with self.subTest(context_closes=context_closes):
                owner, native = self.owner(context_closes=context_closes)
                with owner.lease("runtime", readonly=True) as lease:
                    view = LeaseConnection(lease, cursor_context_closes=context_closes)
                    with view.cursor() as cursor:
                        self.assertEqual(cursor.fetchone(), (1,))
                    self.assertTrue(native.cursors[0].entered)
                    self.assertTrue(native.cursors[0].exited)
                    self.assertEqual(native.cursors[0].close_calls, int(context_closes))
                    view.retire()
                    self.assertEqual(native.cursors[0].close_calls, 1)
                    lease.mark_reusable()
                owner.close()

    def test_cursor_retirement_failure_revokes_all_views_and_latches_once(self):
        owner, native = self.owner()
        with owner.lease("runtime", readonly=False) as lease:
            view = LeaseConnection(lease)
            first, second = view.cursor(), view.cursor()
            native.cursors[0].fail_close = True
            acknowledged = "commit acknowledged"
            with self.assertRaises(LeaseHandleCleanupError):
                view.retire()
            lease.cleanup_failed()  # Adapter's generic cleanup handler is idempotent.
            self.assertEqual(acknowledged, "commit acknowledged")
            self.assertEqual([item.close_calls for item in native.cursors], [1, 1])
            for cursor in (first, second):
                with self.assertRaises(TransactionScopeError):
                    cursor.fetchone()
        self.assertEqual(owner.state().cleanup_failures, 1)
        self.assertEqual(owner.state().owned, 0)
        with self.assertRaises(CoreStorageUnavailable):
            owner.close()

    def test_caught_explicit_cursor_close_failure_cannot_return_to_pool(self):
        owner, native = self.owner()
        with owner.lease("runtime", readonly=True) as lease:
            view = LeaseConnection(lease)
            cursor = view.cursor()
            native.cursors[0].fail_close = True
            with self.assertRaises(OSError):
                cursor.close()
            view.retire()
            self.assertTrue(view.discarded)
        self.assertEqual(owner.state().cleanup_failures, 1)
        self.assertEqual(native.close_calls, 1)

    def test_close_override_runs_once_and_records_no_extra_physical_close(self):
        owner, native = self.owner()
        callbacks = []
        with owner.lease("runtime", readonly=True) as lease:
            view = LeaseConnection(lease, on_close=lambda actual: callbacks.append(actual))
            view.close()
            view.retire()
            self.assertEqual(callbacks, [native])
            self.assertEqual(native.close_calls, 0)
        self.assertEqual(native.close_calls, 1)
        owner.close()
