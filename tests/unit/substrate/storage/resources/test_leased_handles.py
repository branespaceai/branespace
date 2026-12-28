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
