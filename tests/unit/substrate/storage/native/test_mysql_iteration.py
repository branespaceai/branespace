"""Buffered MySQL iteration keeps native context cleanup as the sole closer."""

import importlib.util
import unittest
from contextlib import closing, contextmanager
from unittest.mock import patch

from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict


def _buffered_connection():
    from pymysql import Connection
    from pymysql.cursors import DictCursor

    class _BufferedCursor(DictCursor):
        """Retain the real driver iterator/context/close; replace only wire I/O."""

        close_calls = 0
        fail_close = False

        def _query(self, query):
            self._rows = ({"position": 1}, {"position": 2})
            self.rownumber = 0
            self.rowcount = len(self._rows)
            return self.rowcount

        def close(self):
            self.close_calls += 1
            if self.fail_close:
                raise OSError("Native cursor closure was not acknowledged.")
            return super().close()

    class _BufferedConnection(Connection):
        def __init__(self):
            super().__init__(defer_connect=True)
            self.cursors = []

        def cursor(self, cursor=None):
            result = super().cursor(cursor)
            self.cursors.append(result)
            return result

    return _BufferedConnection(), _BufferedCursor


@unittest.skipUnless(importlib.util.find_spec("pymysql"), "requires the optional MySQL driver")
class MySQLIterationCleanupTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.mysql.database import statements

        self.statements = statements

    @contextmanager
    def borrow(self):
        native, cursor_type = _buffered_connection()

        @contextmanager
        def opener(profile, binding):
            with closing(native):
                yield native

        owner = ConnectionOwner(binding=lambda: 1, opener=opener)
        with owner.lease("runtime", readonly=True) as lease:
            view = LeaseConnection(lease)
            with patch.object(self.statements, "DictCursor", cursor_type):
                try:
                    yield owner, view, native
                finally:
                    view.retire()

    def test_partial_iterator_close_preserves_original_conflict(self):
        with self.borrow() as (owner, view, native):
            conflict = PendingInputConflict("Projection is unavailable.")
            with (
                self.assertRaises(PendingInputConflict) as caught,
                closing(self.statements.iter_rows(view, "SELECT fixture")) as records,
            ):
                self.assertEqual(next(records), {"position": 1})
                raise conflict
            self.assertIs(caught.exception, conflict)
            self.assertEqual(native.cursors[0].close_calls, 1)
            self.assertIsNone(native.cursors[0].connection)
            self.assertEqual(
                tuple(self.statements.iter_rows(view, "SELECT fixture")),
                ({"position": 1}, {"position": 2}),
            )
            self.assertEqual(owner.state().cleanup_failures, 0)

    def test_explicit_generator_close_closes_exact_cursor_once(self):
        with self.borrow() as (_, view, native):
            records = self.statements.iter_rows(view, "SELECT fixture")
            self.assertEqual(next(records), {"position": 1})
            records.close()
            records.close()
            self.assertEqual(native.cursors[0].close_calls, 1)
            self.assertIsNone(native.cursors[0].connection)

    def test_cursor_close_failure_remains_visible_and_fences_lease(self):
        with self.borrow() as (owner, view, native):
            records = self.statements.iter_rows(view, "SELECT fixture")
            next(records)
            native.cursors[0].fail_close = True
            with self.assertRaises(OSError):
                records.close()
            self.assertTrue(view.discarded)
            self.assertEqual(owner.state().cleanup_failures, 1)
            # Retiring the fenced lease may retry native cleanup, but it must
            # never publish a reusable cursor or hide the original close error.
            native.cursors[0].fail_close = False
