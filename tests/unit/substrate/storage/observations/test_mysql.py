"""MySQL native custody lifetime across borrowed connections."""

import unittest
from contextlib import contextmanager
from threading import get_ident
from unittest.mock import patch
from uuid import uuid4

import pymysql

from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class MySQLNativeCustodyTests(unittest.TestCase):
    """Real PyMySQL handle/lease mechanics; observation rows replace wire I/O."""

    def setUp(self):
        from branespace.data_layer.mysql.transactions import observations

        self.observations = observations
        self.native = pymysql.Connection(defer_connect=True)
        self.native.server_status = 3
        self.record = dict(
            connection_id=17,
            custody=str(uuid4()),
            mutations=0,
            isolation_level="REPEATABLE-READ",
            database_name="core",
            principal="runtime@localhost",
            roles="NONE",
        )
        self.counters = {name: "0" for name in observations._BOUNDARIES + observations._MUTATIONS}
        self.execute = self.enterContext(patch.object(observations, "execute"))
        self.rows = self.enterContext(
            patch.object(
                observations,
                "rows",
                side_effect=lambda *args: [
                    {"Variable_name": key, "Value": value} for key, value in self.counters.items()
                ],
            )
        )
        self.row = self.enterContext(
            patch.object(observations, "row", side_effect=lambda *args: dict(self.record))
        )
        # The wire-free fixture pins its two exact row providers before use;
        # production pins the native implementations at module import.
        self.enterContext(
            patch.object(
                observations,
                "_NATIVE_READERS",
                (
                    observations.begin_custody,
                    observations.observe,
                    observations.execute,
                    observations.row,
                    observations.rows,
                ),
            )
        )

        @contextmanager
        def open_handle(profile, binding):
            yield self.native  # defer_connect=True never opens a socket.

        self.owner = ConnectionOwner(binding=lambda: 1, opener=open_handle)
        self.addCleanup(self.owner.close)
        self.lease_manager = self.owner.lease("runtime", readonly=False)
        lease = self.lease = self.enterContext(self.lease_manager)
        self.connection = LeaseConnection(lease)
        self.addCleanup(self.connection.retire)
        self.custody = observations.NativeCustodyObservations(self.connection)

    def activity(self):
        # The real driver cursor opens/closes without executing wire traffic.
        with self.connection.cursor():
            pass

    def next_borrower(self):
        self.connection.retire()
        # Wire-free reset of session state; importantly the physical transport
        # and its possible outstanding raw aliases remain the same objects.
        self.native.server_status = 3
        self.native.cursorclass = pymysql.cursors.Cursor
        self.lease.mark_reusable()
        self.lease_manager.__exit__(None, None, None)
        lease = self.enterContext(self.owner.lease("runtime", readonly=False))
        view = LeaseConnection(lease)
        self.addCleanup(view.retire)
        return view, self.observations.NativeCustodyObservations(view)

    def test_begin_scope_discards_previous_custody_before_observing(self):
        original = self.custody.observe(self.connection)
        self.record["custody"] = str(uuid4())
        with patch.object(self.observations, "execute") as begin:
            self.assertNotEqual(self.custody.begin(self.connection), original)
        begin.assert_called_once()
        self.assertEqual(self.row.call_count, 2)

    def test_captured_substituted_method_cannot_hide_its_raw_alias_after_restoration(self):
        captured = []

        def custom(native, cursor=None):
            captured.append(native)
            return pymysql.cursors.Cursor(native)

        with patch.object(pymysql.Connection, "cursor", custom):
            borrowed = self.connection.cursor
        with borrowed():
            pass
        later, custody = self.next_borrower()
        original = custody.observe(later)
        captured[0].server_status |= 8192
        self.assertNotEqual(custody.observe(later), original)
        self.assertEqual(self.row.call_count, 2)

    def test_temporary_cursor_constructor_cannot_hide_its_raw_alias_after_restoration(self):
        captured = []
        original = pymysql.cursors.Cursor.__init__

        def capture(cursor, connection):
            captured.append(connection)
            original(cursor, connection)

        with patch.object(pymysql.cursors.Cursor, "__init__", capture), self.connection.cursor():
            pass
        later, custody = self.next_borrower()
        original = custody.observe(later)
        captured[0].server_status |= 8192
        self.assertNotEqual(custody.observe(later), original)
        self.assertEqual(self.row.call_count, 2)

    def test_owned_original_cursor_and_clean_return_allow_the_next_native_owner(self):
        with self.connection.cursor(pymysql.cursors.DictCursor):
            pass
        later, custody = self.next_borrower()
        original = custody.observe(later)
        self.assertEqual(custody.observe(later), original)
        self.assertEqual(self.row.call_count, 1)

    def test_changed_read_remains_retired_after_session_values_change_back(self):
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork

        self.native.server_status |= 8192
        unit = MySQLUnitOfWork(self.connection, readonly=True)
        original = unit._native_observations.observe(self.connection)
        unit._reading, unit._read_thread = True, get_ident()
        unit._read_token = object(), original
        self.assertIs(unit._observation_witness(), unit._read_token[0])
        self.activity()
        self.counters["Com_update"] = "1"
        with self.assertRaises(TransactionScopeError):
            unit._observation_witness()
        self.counters["Com_update"] = "0"
        with self.assertRaises(TransactionScopeError):
            unit._observation_witness()
        self.assertTrue(unit._observation_retired)
