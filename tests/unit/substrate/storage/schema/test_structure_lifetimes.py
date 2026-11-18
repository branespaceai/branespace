"""Physical structure pins expire at maintenance, not on each fact getter."""

import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
from branespace.data_layer.transactions.connections import LocalStorageChanges
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.unit.substrate.storage.resources.fixture import Transports


class PhysicalStructureLifetimeTests(unittest.TestCase):
    def test_interval_consumes_adjacent_fresh_entry_and_returns_fresh_leave_witness(self):
        from branespace.data_layer.transactions.observations import _PromptWriteInterval

        interval = object.__new__(_PromptWriteInterval)
        interval.depth, interval.safe, interval.last = 0, True, ("transaction", 7)
        interval.preserved, interval.fragments = frozenset({"history"}), []
        interval._witness = Mock(return_value=("transaction", 8))
        interval.enter({"history"}, _checked=("transaction", 7))
        interval._witness.assert_not_called()
        self.assertEqual(interval.leave(), ("transaction", 8))
        interval._witness.assert_called_once()
        self.assertTrue(interval.safe)
        interval.enter({"history"}, _checked=("transaction", 9))
        self.assertFalse(interval.safe)
        self.assertFalse(interval.preserved)

    def test_interval_without_adjacent_witness_keeps_native_mutation_detection(self):
        from branespace.data_layer.transactions.observations import _PromptWriteInterval

        interval = object.__new__(_PromptWriteInterval)
        interval.depth, interval.safe, interval.last = 0, True, ("transaction", 7)
        interval.preserved, interval.fragments = frozenset({"history"}), []
        interval._witness = Mock(return_value=("transaction", 8))
        interval.enter({"history"})
        interval._witness.assert_called_once()
        self.assertFalse(interval.safe)

    def test_local_maintenance_retires_idle_transport_before_next_borrow(self):
        source = Transports()
        self.addCleanup(source.owner.close)
        with source.owner.lease("runtime", readonly=True) as lease:
            first = lease.connection
            lease.mark_reusable()
        source.owner.changes.invalidate_structure()
        with source.owner.lease("runtime", readonly=True) as lease:
            self.assertIsNot(lease.connection, first)
            self.assertTrue(first.closed)
            lease.mark_reusable()

    def test_active_transport_is_not_repooled_after_local_maintenance(self):
        source = Transports()
        self.addCleanup(source.owner.close)
        with source.owner.lease("runtime", readonly=True) as lease:
            first = lease.connection
            source.owner.changes.invalidate_structure()
            lease.mark_reusable()
        self.assertTrue(first.closed)

    def test_open_racing_local_maintenance_closes_unpublished_transport(self):
        source = Transports()
        self.addCleanup(source.owner.close)
        source.on_open = source.owner.changes.invalidate_structure
        with self.assertRaises(CoreStorageUnavailable), source.owner.lease("runtime", readonly=True):
            self.fail("Stale opening must not publish a lease")
        self.assertEqual(len(source.handles), 1)
        self.assertTrue(source.handles[0].closed)

    def test_sqlite_foreign_maintenance_revision_retires_exact_transport(self):
        owner = object.__new__(SQLiteConnectionOwner)
        owner._pins, owner.changes = (None, object(), None), LocalStorageChanges()
        native = object()
        connection = SimpleNamespace(_require_live=lambda: None,
                                     _lease=SimpleNamespace(connection=native, discard=Mock()))
        owner._physical_revisions = {id(native): (native, 0, 7)}
        owner._require_structure_revision(connection, 7)
        connection._lease.discard.assert_not_called()
        with self.assertRaises(TransactionScopeError):
            owner._require_structure_revision(connection, 8)
        connection._lease.discard.assert_called_once()
        self.assertEqual(owner.changes.structure_generation, 1)

    def test_sqlite_same_revision_cannot_reuse_wrong_or_locally_retired_physical(self):
        for wrong_physical in (False, True):
            with self.subTest(wrong_physical=wrong_physical):
                owner = object.__new__(SQLiteConnectionOwner)
                owner._pins, owner.changes = (None, object(), None), LocalStorageChanges()
                native = object()
                owner._physical_revisions = {id(native): (object() if wrong_physical else native, 0, 7)}
                if not wrong_physical:
                    owner.changes.invalidate_structure()
                connection = SimpleNamespace(_require_live=lambda: None,
                                             _lease=SimpleNamespace(connection=native, discard=Mock()))
                with self.assertRaises(TransactionScopeError):
                    owner._require_structure_revision(connection, 7)
                connection._lease.discard.assert_called_once()

    @unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires optional Oracle driver")
    def test_oracle_foreign_maintenance_revision_refuses_before_reuse(self):
        from branespace.data_layer.oracle.database.connection import OracleConnectionOwner

        owner = object.__new__(OracleConnectionOwner)
        owner.changes = LocalStorageChanges()
        native = object()
        owner._physical_profiles = {id(native): (native, 0, True, 7)}
        self.assertTrue(owner._physical_profile(native))
        owner._require_structure_revision(native, 7)
        with self.assertRaises(TransactionScopeError):
            owner._require_structure_revision(native, 8)
        self.assertIsNone(owner._physical_profile(native))
        self.assertEqual(owner.changes.structure_generation, 1)
