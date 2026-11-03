from __future__ import annotations

import unittest
from contextlib import closing, contextmanager
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    CatalogPersistenceUnavailable,
    SQLiteCatalogOperationStore,
)
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.tools.remote.catalog import McpCatalogReadResponse
from tests.support.connections.fixtures import last_event_sequence

from . import test_catalog_operations as fixture


@contextmanager
def allow_canonical_corruption(database):
    """Simulate storage tampering beyond the normal append-only write boundary."""
    trigger = database.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = 'events_no_update'"
    ).fetchone()[0]
    database.execute("DROP TRIGGER events_no_update")
    try:
        yield
    finally:
        database.execute(trigger)


class CatalogParentReadTests(unittest.TestCase):
    setUpClass = classmethod(fixture.CatalogOperationPersistenceTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.CatalogOperationPersistenceTests.tearDownClass.__func__)
    setUp = fixture.CatalogOperationPersistenceTests.setUp
    mutate = fixture.CatalogOperationPersistenceTests.mutate
    read = fixture.CatalogOperationPersistenceTests.read
    reserve = fixture.CatalogOperationPersistenceTests.reserve
    dispatch = fixture.CatalogOperationPersistenceTests.dispatch

    def test_each_read_reconstructs_parents_once_and_keeps_exact_operation_snapshot(self):
        identity = self.record.payload["operation_id"]
        reserved = self.reserve()
        with closing(connect_existing_database(database_path(self.home))) as database:
            store = SQLiteCatalogOperationStore(database, transactions=SQLiteUnitOfWork(database))
            with patch.object(store, "_participants", wraps=store._participants) as parents:
                self.assertEqual(store.get(identity), reserved)
                self.assertEqual(parents.call_count, 1)
                dispatched = self.dispatch(reserved)
                self.assertEqual(store.get(identity), dispatched)
                self.assertEqual(parents.call_count, 2)
                observed = self.mutate(
                    "observe",
                    expected=dispatched,
                    response=McpCatalogReadResponse.from_definitions([]),
                    observed_at_epoch_ms=1_000_002,
                    response_admission_digest=None,
                )
                self.assertEqual(store.get(identity), observed)
                self.assertEqual(parents.call_count, 3)
            self.assertEqual((reserved.state, reserved.revision), ("reserved", 1))
            self.assertEqual((dispatched.state, dispatched.revision), ("dispatch_started", 2))

    def test_saved_currentness_reuses_only_its_same_snapshot_operation(self):
        observed = self.mutate(
            "observe",
            expected=self.dispatch(self.reserve()),
            response=McpCatalogReadResponse.from_definitions([]),
            observed_at_epoch_ms=1_000_002,
            response_admission_digest=None,
        )
        revision = last_event_sequence(self.home)
        with closing(connect_existing_database(database_path(self.home))) as database:
            store = SQLiteCatalogOperationStore(database, transactions=SQLiteUnitOfWork(database))
            actions = (
                lambda: store.observation_at(revision),
                lambda: store.saved_observation_with_readiness_and_authorization(revision),
                lambda: store.saved_observation_with_readiness_and_authorization(
                    revision, readiness_revision=revision
                ),
            )
            for position, read in enumerate(actions):
                with (
                    self.subTest(read=position),
                    patch.object(store, "get", wraps=store.get) as get,
                ):
                    statements = []
                    database.set_trace_callback(statements.append)
                    try:
                        result = read()
                    finally:
                        database.set_trace_callback(None)
                    self.assertEqual(result if position == 0 else result[0], observed)
                    reads = sum(
                        s.lstrip().upper().startswith(("SELECT", "WITH")) for s in statements
                    )
                    self.assertEqual(get.call_count, 1, f"actual SELECT/WITH executions: {reads}")
                self.assertFalse(database.in_transaction)

            # The public currentness API receives detached facts. It must load
            # their canonical graph again in its own later observation.
            with patch.object(store, "get", wraps=store.get) as get:
                self.assertEqual(store.require_observation_current(observed), revision)
                self.assertEqual(get.call_count, 1)
            database.execute(
                "DELETE FROM relations WHERE id = ?", (self.record.payload["operation_id"],)
            )
            database.commit()
            with self.assertRaises(CatalogPersistenceUnavailable):
                store.require_observation_current(observed)

    def test_rebuild_checks_parents_before_repair_and_again_in_readback(self):
        reserved = self.reserve()
        identity = self.record.payload["operation_id"]
        before = last_event_sequence(self.home)
        with closing(connect_existing_database(database_path(self.home))) as database:
            database.execute("DELETE FROM relations WHERE id = ?", (identity,))
            database.commit()
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteCatalogOperationStore(database, transactions=transactions)
            with patch.object(store, "_participants", wraps=store._participants) as parents:
                with transactions.transaction() as scope:
                    self.assertEqual(store.rebuild(scope=scope, operation_id=identity), reserved)
                self.assertEqual(parents.call_count, 2)
            self.assertEqual(store.get(identity), reserved)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_later_read_and_rebuild_reject_changed_parent_facts(self):
        reserved = self.reserve()
        identity = self.record.payload["operation_id"]
        before = last_event_sequence(self.home)
        with (
            closing(connect_existing_database(database_path(self.home))) as database,
            allow_canonical_corruption(database),
        ):
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteCatalogOperationStore(database, transactions=transactions)
            relation = SQLiteRelationStore(database).get_relation(identity)
            for parent, column, corrupt in (
                ("connection_revision", "source", "invalid.parent"),
                ("grant_event_revision", "source", "invalid.parent"),
                ("grant_event_revision", "payload_json", '{"authority_scope":{}}'),
            ):
                with self.subTest(parent=parent, column=column):
                    self.assertEqual(store.get(identity), reserved)
                    revision = self.record.payload[parent]
                    original = database.execute(
                        f"SELECT {column} FROM events WHERE sequence = ?", (revision,)
                    ).fetchone()[0]
                    try:
                        database.execute(
                            f"UPDATE events SET {column} = ? WHERE sequence = ?",
                            (corrupt, revision),
                        )
                        database.commit()
                        with self.assertRaises(CatalogPersistenceUnavailable):
                            store.get(identity)
                        with (
                            transactions.transaction() as scope,
                            self.assertRaises(CatalogPersistenceUnavailable),
                        ):
                            store.rebuild(scope=scope, operation_id=identity)
                        self.assertEqual(
                            SQLiteRelationStore(database).get_relation(identity), relation
                        )
                    finally:
                        database.execute(
                            f"UPDATE events SET {column} = ? WHERE sequence = ?",
                            (original, revision),
                        )
                        database.commit()
                    self.assertEqual(store.get(identity), reserved)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_rebuild_readback_rejects_parent_change_and_rolls_back_repair(self):
        reserved = self.reserve()
        identity = self.record.payload["operation_id"]
        original_create = SQLiteRelationStore.create_relation
        before = last_event_sequence(self.home)
        changed = []

        def change_parent_after_write(relations, **fields):
            result = original_create(relations, **fields)
            relations._connection.execute(
                "UPDATE events SET source = ? WHERE sequence = ?",
                ("invalid.parent", self.record.payload["grant_event_revision"]),
            )
            changed.append(True)
            return result

        with (
            closing(connect_existing_database(database_path(self.home))) as database,
            allow_canonical_corruption(database),
        ):
            relation = SQLiteRelationStore(database).get_relation(identity)
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteCatalogOperationStore(database, transactions=transactions)
            with transactions.transaction() as scope:
                with (
                    patch.object(SQLiteRelationStore, "create_relation", change_parent_after_write),
                    self.assertRaises(CatalogPersistenceUnavailable),
                ):
                    store.rebuild(scope=scope, operation_id=identity)
                self.assertEqual(changed, [True])
                self.assertEqual(store.get(identity), reserved)
                self.assertEqual(SQLiteRelationStore(database).get_relation(identity), relation)
        self.assertEqual(last_event_sequence(self.home), before)
