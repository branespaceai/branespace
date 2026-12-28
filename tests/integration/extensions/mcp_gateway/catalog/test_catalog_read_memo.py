"""Catalog replay reuse must recheck canonical and projected SQLite inputs."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.connections import remote_catalog
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    CatalogPersistenceUnavailable,
    SQLiteCatalogOperationStore,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    ConnectionOrigin,
    connection_disabled_payload,
)
from branespace.kernel.domain.tools.remote.catalog import McpCatalogReadResponse
from branespace.kernel.domain.tools.remote.operations import CatalogOperationRecord
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.support.connections.fixtures import last_event_sequence

from . import test_catalog_operations as fixture
from .test_catalog_parent_reads import (
    allow_canonical_corruption,
)


class CatalogReadMemoTests(unittest.TestCase):
    def selected_provider(self):
        from dataclasses import replace

        from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
            SQLiteConversationStorageProvider,
        )

        provider = SQLiteConversationStorageProvider(database_path(self.home))
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
        return replace(provider, expected_identity=history.identity, expected_history=history)

    def test_owned_snapshot_reuses_complete_graph_and_detaches_each_result(self):
        expected = self.observed()
        provider = self.selected_provider()
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            native = native_sqlite_connection(session._connection)
            statements = []
            native.set_trace_callback(statements.append)
            try:
                first = session.catalog_operations.get(self.identity)
                self.assertEqual(first, expected)
                self.assertTrue(statements)
                statements.clear()
                second = session.catalog_operations.get(self.identity)
                self.assertEqual(second, first)
                self.assertIsNot(second, first)
                self.assertEqual(statements, [])
            finally:
                native.set_trace_callback(None)

    def test_owned_writer_mutation_invalidates_graph_reuse(self):
        expected = self.observed()
        provider = self.selected_provider()
        with (
            self.assertRaises(TransactionScopeError),
            provider.phase_session() as owner,
            owner.admitted_transaction() as (session, _, _),
        ):
            self.assertEqual(session.catalog_operations.get(self.identity), expected)
            session.events.append(
                event_type="fixture.graph_observation.changed",
                source="fixture",
                actor_id=None,
                payload={},
            )
            native = native_sqlite_connection(session._connection)
            statements = []
            native.set_trace_callback(statements.append)
            try:
                self.assertEqual(session.catalog_operations.get(self.identity), expected)
                self.assertTrue(statements)
            finally:
                native.set_trace_callback(None)

    def test_historical_observation_is_one_acquisition_and_reuses_only_its_owned_snapshot(self):
        expected = self.observed()
        revision = last_event_sequence(self.home)
        provider = self.selected_provider()
        for _ in range(2):
            with (
                provider.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):
                native = native_sqlite_connection(session._connection)
                statements = []
                native.set_trace_callback(statements.append)
                try:
                    first = session.catalog_operations.historical_observation_at(revision)
                    self.assertEqual(first, expected)
                    reads = [
                        sql
                        for sql in statements
                        if sql.lstrip().upper().startswith(("SELECT", "WITH"))
                    ]
                    self.assertEqual(len(reads), 1)
                    statements.clear()
                    second = session.catalog_operations.historical_observation_at(revision)
                    self.assertEqual(second, first)
                    self.assertIsNot(second, first)
                    self.assertEqual(statements, [])
                    plan = tuple(native.execute("EXPLAIN QUERY PLAN " + reads[0]))
                    self.assertTrue(
                        any("agent_tool_catalog_operation_lineage" in row[3] for row in plan)
                    )
                finally:
                    native.set_trace_callback(None)

    def test_saved_currentness_acquires_observation_and_conflict_in_one_read(self):
        expected = self.observed()
        revision = last_event_sequence(self.home)
        provider = self.selected_provider()
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            native = native_sqlite_connection(session._connection)
            statements = []
            native.set_trace_callback(statements.append)
            try:
                result = (
                    session.catalog_operations.saved_observation_with_readiness_and_authorization(
                        revision, readiness_revision=revision
                    )
                )
            finally:
                native.set_trace_callback(None)
            self.assertEqual(result, (expected, revision, expected, None))
            reads = [
                sql for sql in statements if sql.lstrip().upper().startswith(("SELECT", "WITH"))
            ]
            self.assertEqual(len(reads), 2)  # Complete graph, then fresh currentness facts.
            plan = tuple(native.execute("EXPLAIN QUERY PLAN " + reads[-1]))
            self.assertTrue(any("agent_tool_catalog_operation_lineage" in row[3] for row in plan))
            self.assertTrue(
                any(
                    "SEARCH later USING INDEX events_event_type_idx (event_type=? AND rowid>?)"
                    in row[3]
                    for row in plan
                ),
                plan,
            )

    @classmethod
    def setUpClass(cls):
        # Prepare real authority once, then isolate every test with a database
        # backup. The tests themselves neither mount plugins nor use transport.
        class Seed(fixture.CatalogOperationPersistenceTests):
            pass

        seed = Seed()
        cls.addClassCleanup(seed.doCleanups)
        seed.setUp()
        cls.seed_home = seed.home
        cls.seed_record = seed.record

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="branespace-catalog-memo-")
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name) / "home"
        self.copy_database(self.seed_home, self.home)
        self.record = self.seed_record
        self.identity = self.record.payload["operation_id"]
        remote_catalog._catalog_get_memo.clear()
        self.addCleanup(remote_catalog._catalog_get_memo.clear)

    mutate = fixture.CatalogOperationPersistenceTests.mutate
    reserve = fixture.CatalogOperationPersistenceTests.reserve
    dispatch = fixture.CatalogOperationPersistenceTests.dispatch

    @staticmethod
    def copy_database(source_home, destination_home):
        destination = database_path(destination_home)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with (
            closing(connect_existing_database(database_path(source_home))) as source,
            closing(sqlite3.connect(destination)) as target,
        ):
            source.backup(target)

    @contextmanager
    def store(self, home=None):
        with closing(connect_existing_database(database_path(home or self.home))) as database:
            transactions = SQLiteUnitOfWork(database)
            yield (
                database,
                transactions,
                SQLiteCatalogOperationStore(database, transactions=transactions),
            )

    @contextmanager
    def count_lineage(self):
        original = SQLiteCatalogOperationStore._replay_lineage
        calls = []

        def lineage(store, identity, rows, **options):
            calls.append(identity)
            return original(store, identity, rows, **options)

        with patch.object(SQLiteCatalogOperationStore, "_replay_lineage", lineage):
            yield calls

    def observed(self):
        return self.mutate(
            "observe",
            expected=self.dispatch(self.reserve()),
            response=McpCatalogReadResponse.from_definitions([]),
            observed_at_epoch_ms=1_000_002,
            response_admission_digest=None,
        )

    def test_unchanged_reads_reuse_replay_but_execute_all_recorded_selects(self):
        expected = self.observed()
        remote_catalog._catalog_get_memo.clear()
        with self.store() as (database, _, store), self.count_lineage() as calls:
            self.assertEqual(store.get(self.identity), expected)
            self.assertEqual(calls, [self.identity])
            statements = []
            database.set_trace_callback(statements.append)
            try:
                self.assertEqual(store.get(self.identity), expected)
            finally:
                database.set_trace_callback(None)
            self.assertEqual(calls, [self.identity])
            selected = "\n".join(statements).lower()
            for table in (
                "events",
                "branes",
                "relations",
                "relation_participants",
                "relation_adjacency",
            ):
                with self.subTest(table=table):
                    self.assertIn(table, selected)
            self.assertFalse(database.in_transaction)

    def test_real_transitions_invalidate_the_replayed_prefix(self):
        with self.store() as (_, _, store), self.count_lineage() as calls:
            self.assertIsNone(store.get(self.identity))
            self.assertIsNone(store.get(self.identity))
            self.assertEqual(len(calls), 2)
            reserved = self.reserve()
            self.assertEqual(store.get(self.identity), reserved)
        remote_catalog._catalog_get_memo.clear()
        with self.store() as (_, _, store), self.count_lineage() as calls:
            self.assertEqual(store.get(self.identity), reserved)
            self.assertEqual(store.get(self.identity), reserved)
            self.assertEqual(len(calls), 1)
            dispatched = self.dispatch(reserved)
            after_dispatch = len(calls)
            self.assertEqual(store.get(self.identity), dispatched)
            self.assertEqual(store.get(self.identity), dispatched)
            self.assertLessEqual(len(calls) - after_dispatch, 1)
            observed = self.mutate(
                "observe",
                expected=dispatched,
                response=McpCatalogReadResponse.from_definitions([]),
                observed_at_epoch_ms=1_000_002,
                response_admission_digest=None,
            )
            self.assertEqual(store.get(self.identity), observed)
            self.assertEqual(
                (reserved.state, dispatched.state, observed.state),
                ("reserved", "dispatch_started", "observed"),
            )
            self.assertEqual((reserved.revision, dispatched.revision, observed.revision), (1, 2, 3))

    def test_unrelated_event_append_keeps_replay_reusable(self):
        expected = self.reserve()
        head = last_event_sequence(self.home)
        remote_catalog._catalog_get_memo.clear()
        with self.store() as (database, _, store), self.count_lineage() as calls:
            self.assertEqual(store.get(self.identity), expected)
            SQLiteEventStore(database).append(
                event_type="fixture.catalog_memo.unrelated",
                source="fixture.catalog_memo",
                actor_id=None,
                payload={},
            )
            self.assertEqual(store.get(self.identity), expected)
            self.assertEqual(len(calls), 1)
        self.assertEqual(last_event_sequence(self.home), head + 1)

    def test_historical_reuse_does_not_skip_live_dispatch_authority(self):
        expected = self.dispatch(self.reserve())
        for change in ("grant", "connection"):
            with self.subTest(change=change):
                home = Path(self.temporary.name) / f"revoked-{change}"
                self.copy_database(self.home, home)
                remote_catalog._catalog_get_memo.clear()
                with (
                    self.store(home) as (database, transactions, store),
                    self.count_lineage() as calls,
                ):
                    self.assertEqual(store.get(self.identity), expected)
                    self.assertEqual(store.get(self.identity), expected)
                    self.assertEqual(store.require_dispatch_current(expected), expected)
                    self.assertEqual(len(calls), 1)
                    with transactions.transaction():
                        if change == "grant":
                            grant = asdict(expected.record.grant)
                            SQLiteScopedPermissionGrantStore(database).revoke(
                                **grant, revoked_by="local.node.operator"
                            )
                            SQLiteEventStore(database).append(
                                event_type=SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
                                source=SCOPED_PERMISSION_EVENT_SOURCE,
                                actor_id="local.node.operator",
                                payload=grant
                                | {"authority_scope": expected.record.payload["authority_scope"]},
                            )
                        else:
                            connections = SQLiteConnectionStore(database)
                            connection = connections.get(self.record.payload["connection_id"])
                            connections.mark_disabled(connection_id=connection.connection_id)
                            SQLiteEventStore(database).append(
                                event_type=CONNECTION_DISABLED_EVENT_TYPE,
                                source=CONNECTION_EVENT_SOURCE,
                                actor_id="local.node.operator",
                                payload=connection_disabled_payload(
                                    connection_id=connection.connection_id,
                                    origin=ConnectionOrigin(
                                        surface="cli", authority="trusted_local_command"
                                    ),
                                ),
                            )
                    self.assertEqual(store.get(self.identity), expected)
                    with self.assertRaises(CatalogPersistenceUnavailable):
                        store.require_dispatch_current(expected)
                    self.assertEqual(len(calls), 1)

    def test_projection_and_parent_corruption_cannot_hide_behind_unchanged_event_head(self):
        expected = self.reserve()
        head = last_event_sequence(self.home)
        corruptions = (
            (
                "brane",
                "UPDATE branes SET brane_type = 'invalid.brane' WHERE id = ?",
                (self.identity,),
            ),
            ("relation", "UPDATE relations SET weight = 0.5 WHERE id = ?", (self.identity,)),
            (
                "participant",
                "UPDATE relation_participants SET role = 'foreign' "
                "WHERE relation_id = ? AND position = 2",
                (self.identity,),
            ),
            ("adjacency", "DELETE FROM relation_adjacency WHERE relation_id = ?", (self.identity,)),
            (
                "reservation",
                "UPDATE events SET source = 'invalid.reservation' WHERE sequence = ?",
                (head,),
            ),
            (
                "connection parent",
                "UPDATE events SET source = 'invalid.parent' WHERE sequence = ?",
                (self.record.payload["connection_revision"],),
            ),
            (
                "grant parent",
                "UPDATE events SET source = 'invalid.parent' WHERE sequence = ?",
                (self.record.payload["grant_event_revision"],),
            ),
            (
                "grant payload",
                "UPDATE events SET payload_json = '{}' WHERE sequence = ?",
                (self.record.payload["grant_event_revision"],),
            ),
        )
        for index, (label, sql, parameters) in enumerate(corruptions):
            with self.subTest(input=label):
                home = Path(self.temporary.name) / f"corruption-{index}"
                self.copy_database(self.home, home)
                remote_catalog._catalog_get_memo.clear()
                with self.store(home) as (database, _, store), self.count_lineage() as calls:
                    self.assertEqual(store.get(self.identity), expected)
                    self.assertEqual(store.get(self.identity), expected)
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(store.get_many((self.identity,)), (expected,))
                    self.assertEqual(store.get_many((self.identity,)), (expected,))
                    with allow_canonical_corruption(database):
                        database.execute(sql, parameters)
                    self.assertEqual(last_event_sequence(home), head)
                    with self.assertRaises(CatalogPersistenceUnavailable):
                        store.get(self.identity)
                    with self.assertRaises(CatalogPersistenceUnavailable):
                        store.get_many((self.identity,))
                    self.assertGreater(len(calls), 1)

    def test_added_catalog_relation_is_seen_without_changing_the_journal(self):
        expected = self.reserve()
        head = last_event_sequence(self.home)
        remote_catalog._catalog_get_memo.clear()
        with self.store() as (database, _, store), self.count_lineage() as calls:
            self.assertEqual(store.get(self.identity), expected)
            self.assertEqual(store.get(self.identity), expected)
            self.assertEqual(len(calls), 1)
            relation = SQLiteRelationStore(database).get_relation(self.identity)
            SQLiteRelationStore(database).create_relation(
                relation_id=str(uuid.uuid4()),
                relation_type=relation.relation_type,
                participants=relation.participants,
                source_event_id=relation.source_event_id,
            )
            with self.assertRaises(CatalogPersistenceUnavailable):
                store.get(self.identity)
            self.assertGreater(len(calls), 1)
        self.assertEqual(last_event_sequence(self.home), head)

    def test_wal_reader_keeps_its_snapshot_and_sees_commit_after_reopening(self):
        reserved = self.reserve()
        remote_catalog._catalog_get_memo.clear()
        with (
            patch("branespace.data_layer.sqlite.database.manager.DATABASE_JOURNAL_MODE", "WAL"),
            self.store() as (database, _, store),
        ):
            self.assertEqual(database.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            database.execute("BEGIN")
            try:
                self.assertEqual(store.get(self.identity), reserved)
                self.assertEqual(store.get(self.identity), reserved)
                dispatched = self.dispatch(reserved)
                self.assertEqual(store.get(self.identity), reserved)
                self.assertTrue(database.in_transaction)
            finally:
                database.rollback()
            self.assertEqual(store.get(self.identity), dispatched)

    def test_rolled_back_transition_never_leaks_into_later_reads(self):
        reserved = self.reserve()
        head = last_event_sequence(self.home)
        remote_catalog._catalog_get_memo.clear()
        with self.store() as (database, transactions, store):
            self.assertEqual(store.get(self.identity), reserved)
            with (
                self.assertRaisesRegex(RuntimeError, "rollback fixture"),
                transactions.transaction() as scope,
            ):
                dispatched = store.mark_dispatch_started(
                    scope=scope, expected=reserved, dispatched_at_epoch_ms=1_000_001
                )
                self.assertEqual(store.get(self.identity), dispatched)
                raise RuntimeError("rollback fixture")
            self.assertFalse(database.in_transaction)
            self.assertEqual(store.get(self.identity), reserved)
        self.assertEqual(last_event_sequence(self.home), head)

    def test_same_operation_identity_in_another_database_rechecks_its_own_rows(self):
        expected = self.reserve()
        other = Path(self.temporary.name) / "other"
        self.copy_database(self.home, other)
        with self.store(other) as (database, _, _):
            database.execute("UPDATE relations SET weight = 0.5 WHERE id = ?", (self.identity,))
        self.assertEqual(last_event_sequence(self.home), last_event_sequence(other))
        remote_catalog._catalog_get_memo.clear()
        with self.store() as (_, _, first), self.store(other) as (_, _, second):
            self.assertEqual(first.get(self.identity), expected)
            self.assertEqual(first.get(self.identity), expected)
            with self.assertRaises(CatalogPersistenceUnavailable):
                second.get(self.identity)
            self.assertEqual(first.get(self.identity), expected)

    def test_mutating_a_returned_dto_cannot_modify_the_private_memo(self):
        expected = self.observed()
        remote_catalog._catalog_get_memo.clear()
        with self.store() as (_, _, store), self.count_lineage() as calls:
            first = store.get(self.identity)
            object.__setattr__(first.record, "payload", {})
            object.__setattr__(first, "terminal_fact", {})
            second = store.get(self.identity)
            self.assertEqual(second, expected)
            object.__setattr__(second.record, "payload", {})
            object.__setattr__(second, "state", "invalid")
            self.assertEqual(store.get(self.identity), expected)
            self.assertEqual(len(calls), 1)

    def test_repair_and_its_postwrite_readback_do_not_reuse_a_warmed_value(self):
        expected = self.reserve()
        head = last_event_sequence(self.home)
        remote_catalog._catalog_get_memo.clear()
        with self.store() as (database, transactions, store), self.count_lineage() as calls:
            self.assertEqual(store.get(self.identity), expected)
            self.assertEqual(store.get(self.identity), expected)
            self.assertEqual(len(calls), 1)
            self.assertEqual(store._readback(expected), expected)
            self.assertEqual(len(calls), 2)
            database.execute("DELETE FROM relations WHERE id = ?", (self.identity,))
            before = len(calls)
            with transactions.transaction() as scope:
                self.assertEqual(store.rebuild(scope=scope, operation_id=self.identity), expected)
            self.assertEqual(len(calls) - before, 2)
            self.assertEqual(store.get(self.identity), expected)
        self.assertEqual(last_event_sequence(self.home), head)

    def test_custom_instance_and_subclass_readers_bypass_replay_reuse(self):
        expected = self.reserve()
        remote_catalog._catalog_get_memo.clear()
        with self.store() as (database, transactions, store):
            self.assertEqual(store.get(self.identity), expected)
            with patch.object(store, "_participants", wraps=store._participants) as participants:
                self.assertEqual(store.get(self.identity), expected)
                self.assertEqual(store.get(self.identity), expected)
                self.assertEqual(participants.call_count, 2)
            with patch.object(store, "get", wraps=store.get) as read:
                self.assertEqual(store._readback(expected), expected)
                self.assertEqual(read.call_count, 1)

            class CustomStore(SQLiteCatalogOperationStore):
                def _lineage(self, identity):
                    raise ValueError("custom reader remains authoritative")

            custom = CustomStore(database, transactions=transactions)
            with self.assertRaises(CatalogPersistenceUnavailable):
                custom.get(self.identity)

    def reserve_many(self, count):
        results = []
        with self.store() as (_, transactions, store), transactions.transaction() as scope:
            for _ in range(count):
                record = CatalogOperationRecord(
                    dict(self.record.payload) | {"operation_id": str(uuid.uuid4())}
                )
                results.append(store.reserve(scope=scope, record=record))
        return tuple(results)

    def test_batch_preserves_order_duplicates_missing_and_exact_journal_results(self):
        expected = self.reserve_many(3)
        identities = tuple(item.record.payload["operation_id"] for item in expected)
        missing = str(uuid.uuid4())
        requested = (identities[2], missing, identities[0], identities[2], identities[1])
        with self.store() as (_, _, store):
            oracle = tuple(store.get(identity) for identity in requested)
            self.assertEqual(store.get_many(requested), oracle)
            self.assertEqual(store.get_many(requested), oracle)
            self.assertEqual(store.get_many(()), ())
            with self.assertRaises(ValueError):
                store.get_many((identities[0],) * 65)

    def test_batch_sql_work_does_not_grow_per_operation(self):
        expected = self.reserve_many(64)
        identities = tuple(item.record.payload["operation_id"] for item in expected)
        with self.store() as (database, _, store):
            for size in (1, 8, 64):
                chosen = identities[:size]
                self.assertEqual(store.get_many(chosen), expected[:size])
                statements = []
                database.set_trace_callback(statements.append)
                try:
                    self.assertEqual(store.get_many(chosen), expected[:size])
                finally:
                    database.set_trace_callback(None)
                selects = [
                    sql
                    for sql in statements
                    if sql.lstrip().upper().startswith(("SELECT ", "WITH "))
                ]
                self.assertEqual(len(selects), 1)
                plan = tuple(database.execute("EXPLAIN QUERY PLAN " + selects[0]))
                self.assertTrue(
                    any("agent_tool_catalog_operation_lineage" in row[3] for row in plan)
                )
                self.assertFalse(database.in_transaction)

    def test_batch_graph_overflow_uses_the_complete_reader(self):
        from branespace.data_layer.common.agent_custody.graph_sets import catalogs

        expected = self.observed()
        revision = last_event_sequence(self.home)
        # The statement cache key omits the test-only bound. Keep this limit local.
        with (
            self.store() as (_, _, store),
            patch.object(catalogs, "_GRAPH_BOUND", 1),
            patch.object(catalogs, "_catalog_statement", catalogs._catalog_statement.__wrapped__),
        ):
            self.assertEqual(store.get_many((self.identity,)), (expected,))
            self.assertEqual(store.historical_observation_at(revision), expected)

    def test_batch_observes_transition_and_rollback_without_retaining_new_authority(self):
        reserved = self.reserve()
        with self.store() as (_, transactions, store):
            self.assertEqual(store.get_many((self.identity,)), (reserved,))
            with (
                self.assertRaisesRegex(RuntimeError, "rollback batch"),
                transactions.transaction() as scope,
            ):
                dispatched = store.mark_dispatch_started(
                    scope=scope, expected=reserved, dispatched_at_epoch_ms=1_000_001
                )
                self.assertEqual(store.get_many((self.identity,)), (dispatched,))
                raise RuntimeError("rollback batch")
            self.assertEqual(store.get_many((self.identity,)), (reserved,))
        dispatched = self.dispatch(reserved)
        with self.store() as (_, _, store):
            self.assertEqual(store.get_many((self.identity,)), (dispatched,))
            self.assertEqual(store.require_dispatch_current(dispatched), dispatched)

    def test_batch_retains_wal_snapshot_then_observes_external_commit(self):
        reserved = self.reserve()
        with (
            patch("branespace.data_layer.sqlite.database.manager.DATABASE_JOURNAL_MODE", "WAL"),
            self.store() as (database, _, store),
        ):
            database.execute("BEGIN")
            try:
                self.assertEqual(store.get_many((self.identity,)), (reserved,))
                dispatched = self.dispatch(reserved)
                self.assertEqual(store.get_many((self.identity,)), (reserved,))
                self.assertTrue(database.in_transaction)
            finally:
                database.rollback()
            self.assertEqual(store.get_many((self.identity,)), (dispatched,))

    def test_batch_rechecks_related_rows_and_isolates_returned_graphs(self):
        expected = self.observed()
        with self.store() as (database, _, store):
            (first,) = store.get_many((self.identity,))
            object.__setattr__(first.record, "payload", {})
            object.__setattr__(first, "state", "invalid")
            self.assertEqual(store.get_many((self.identity,)), (expected,))
            relation = SQLiteRelationStore(database).get_relation(self.identity)
            SQLiteRelationStore(database).create_relation(
                relation_id=str(uuid.uuid4()),
                relation_type=relation.relation_type,
                participants=relation.participants,
                source_event_id=relation.source_event_id,
            )
            with self.assertRaises(CatalogPersistenceUnavailable):
                store.get_many((self.identity,))
            with self.assertRaises(CatalogPersistenceUnavailable):
                store.get(self.identity)

    def test_batch_custom_reader_keeps_its_original_checks(self):
        expected = self.reserve()
        with (
            self.store() as (_, _, store),
            patch.object(store, "_participants", wraps=store._participants) as participants,
        ):
            self.assertEqual(store.get_many((self.identity, self.identity)), (expected, expected))
            self.assertEqual(participants.call_count, 2)

    def test_batch_rejects_oversized_lineage_without_losing_valid_sibling(self):
        broken, later = self.reserve_many(2)
        broken_id = broken.record.payload["operation_id"]
        with self.store() as (database, _, _):
            source_id = database.execute(
                "SELECT source_event_id FROM branes WHERE id=?",
                (broken_id,),
            ).fetchone()[0]
            # Corruption fixture: the normal event writer now rejects a repeated
            # reservation before it can enter canonical history.
            for _ in range(12):
                database.execute(
                    "INSERT INTO events(id,event_type,actor_id,source,payload_json,created_at) "
                    "SELECT ?,event_type,actor_id,source,payload_json,created_at FROM events "
                    "WHERE id=?",
                    (str(uuid.uuid4()), source_id),
                )
        later_id, missing = later.record.payload["operation_id"], str(uuid.uuid4())
        with self.store() as (_, _, store):
            self.assertEqual(store.get(later_id), later)
            with self.assertRaises(CatalogPersistenceUnavailable):
                store.get(broken_id)
            for identities in (
                (broken_id, later_id),
                (missing, broken_id, later_id),
                (later_id, missing, broken_id),
            ):
                with (
                    self.subTest(identities=identities),
                    self.assertRaises(CatalogPersistenceUnavailable),
                ):
                    store.get_many(identities)

    def test_batch_validates_other_relation_types_before_filtering_them_out(self):
        expected = self.reserve()
        foreign_id = str(uuid.uuid4())
        with self.store() as (database, _, store):
            relation = SQLiteRelationStore(database).get_relation(self.identity)
            SQLiteRelationStore(database).create_relation(
                relation_id=foreign_id,
                relation_type="fixture.other_relation.v1",
                participants=relation.participants,
                source_event_id=relation.source_event_id,
            )
            self.assertEqual(store.get(self.identity), expected)
            self.assertEqual(store.get_many((self.identity,)), (expected,))
            database.execute(
                "DELETE FROM relation_participants WHERE relation_id = ? AND position = 2",
                (foreign_id,),
            )
            with self.assertRaises(CatalogPersistenceUnavailable):
                store.get(self.identity)
            with self.assertRaises(CatalogPersistenceUnavailable):
                store.get_many((self.identity,))

    def test_batch_reconstructs_only_changed_member_across_catalog_transitions(self):
        existing = self.reserve_many(32)
        identities = tuple(item.record.payload["operation_id"] for item in existing)
        original = SQLiteCatalogOperationStore._replay_lineage
        calls = []

        def replay(store, identity, rows, **fields):
            calls.append(identity)
            return original(store, identity, rows, **fields)

        with (
            self.store() as (_, transactions, store),
            patch.object(SQLiteCatalogOperationStore, "_replay_lineage", replay),
        ):
            self.assertEqual(store.get_many(identities), existing)
            calls.clear()
            self.assertEqual(store.get_many(identities), existing)
            self.assertEqual(calls, [])
            (newest,) = self.reserve_many(1)
            newest_id = newest.record.payload["operation_id"]
            calls.clear()
            self.assertEqual(store.get_many((*identities, newest_id)), (*existing, newest))
            self.assertEqual(calls, [newest_id])
            with transactions.transaction() as scope:
                dispatched = store.mark_dispatch_started(
                    scope=scope, expected=newest, dispatched_at_epoch_ms=1_000_001
                )
            calls.clear()
            self.assertEqual(store.get_many((*identities, newest_id)), (*existing, dispatched))
            self.assertEqual(calls, [newest_id])
            calls.clear()
            self.assertEqual(store.get_many(identities), existing)
            self.assertEqual(calls, [])

    def test_batch_column_schema_changes_reconstruct_and_capture_limit_falls_back(self):
        from branespace.data_layer.sqlite.database._dependency_memo import _DependencyMemo

        expected = self.reserve()
        original = SQLiteCatalogOperationStore._replay_lineage
        calls = []

        def replay(store, identity, rows, **fields):
            calls.append(identity)
            return original(store, identity, rows, **fields)

        with (
            self.store() as (database, _, store),
            patch.object(SQLiteCatalogOperationStore, "_replay_lineage", replay),
        ):
            self.assertEqual(store.get_many((self.identity,)), (expected,))
            self.assertEqual(store.get_many((self.identity,)), (expected,))
            self.assertEqual(calls, [self.identity])
            database.execute("ALTER TABLE events ADD COLUMN fixture_extra_column TEXT")
            self.assertEqual(store.get_many((self.identity,)), (expected,))
            self.assertEqual(calls, [self.identity, self.identity])
            small = _DependencyMemo(
                maximum_queries=64, maximum_entry_bytes=1, maximum_total_bytes=1, maximum_entries=1
            )
            with patch.object(remote_catalog, "_catalog_get_memo", small):
                calls.clear()
                self.assertEqual(store.get_many((self.identity,)), (expected,))
                self.assertEqual(store.get_many((self.identity,)), (expected,))
                self.assertEqual(calls, [self.identity, self.identity])

    def test_baseline_adjacency_index_and_rows_survive_reinitialization(self):
        from branespace.data_layer.sqlite.database.manager import load_migrations, run_migrations
        from branespace.kernel.domain.substrate.branes import RelationParticipant

        with closing(sqlite3.connect(":memory:", isolation_level=None)) as database:
            database.row_factory = sqlite3.Row
            # The final baseline includes the index immediately.
            migrations = load_migrations()
            before = migrations
            self.assertEqual(run_migrations(database, before), len(before))
            events = SQLiteEventStore(database)
            first = events.append(
                event_type="fixture.index.first", source="fixture.index", actor_id=None, payload={}
            )
            second = events.append(
                event_type="fixture.index.second", source="fixture.index", actor_id=None, payload={}
            )
            identity = str(uuid.uuid4())
            SQLiteRelationStore(database).create_relation(
                relation_id=identity,
                relation_type="fixture.index.relation",
                source_event_id=first.id,
                participants=(
                    RelationParticipant("first", "event", first.id, 1),
                    RelationParticipant("second", "event", second.id, 2),
                ),
            )
            sql = (
                "SELECT * FROM relation_adjacency WHERE relation_id IN (?, ?) ORDER BY relation_id"
            )
            rows = database.execute(sql, (identity, identity)).fetchall()
            self.assertEqual(run_migrations(database, migrations), 0)
            self.assertEqual(run_migrations(database, migrations), 0)
            self.assertEqual(database.execute(sql, (identity, identity)).fetchall(), rows)
            plan = database.execute("EXPLAIN QUERY PLAN " + sql, (identity, identity)).fetchall()
            self.assertTrue(any("relation_adjacency_relation_idx" in row[3] for row in plan))
