"""Replay-local approval digests preserve canonical authority and fresh-read validation."""

from __future__ import annotations

import unittest
from contextlib import ExitStack, closing
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid5

from branespace.data_layer.common.authorization_journal.ceremony.history import ceremony_replay
from branespace.data_layer.common.authorization_journal.ceremony.projection import (
    ceremony_graph_reads,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.graph import (
    CurrentCeremonyGraph,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.reducer import (
    CeremonyReducer,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.data_layer.sqlite.governance.authorizations import (
    ceremony_read_memo,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.services.connections.oauth._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
    approval_event,
)
from branespace.kernel.services.connections.oauth._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    OPERATION_STAGED_EVENT,
    operation_reserved_event,
    operation_staged_event,
)
from branespace.kernel.services.connections.oauth._operation_records.operations import (
    OAUTH_OPERATION_RELATION,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthAuthorizationOperation,
    OAuthMetadataDiscoveryApproval,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import uid

from . import test_ceremony_journal as journal_fixture
from . import test_refresh as refresh_fixture


class CeremonyAuthorityMemoTests(unittest.TestCase):
    pass


class CeremonyReplayFreshReadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        journal_fixture.CeremonyJournalTests.setUpClass.__func__(cls)

    def test_new_read_revalidates_and_rejects_duplicate_or_corrupt_approval_facts(self):
        for corruption in ("duplicate", "digest"):
            with self.subTest(corruption=corruption):
                fixture = journal_fixture.CeremonyJournalTests()
                fixture.root, fixture.base = self.root, self.base
                with self.subTest(stage="fixture"), ExitStack() as cleanup:
                    cleanup.callback(fixture.doCleanups)
                    fixture.setUp()
                    prepared = fixture.prepare()
                    expected_history = fixture.store.get_authorization(uid(2))
                    replay = ceremony_replay.replay_approval_event
                    ceremony_read_memo._memo.clear()
                    with patch.object(
                        ceremony_replay, "replay_approval_event", wraps=replay
                    ) as read:
                        self.assertEqual(fixture.store.get_authorization(uid(2)), expected_history)
                        self.assertEqual(fixture.store.get_authorization(uid(2)), expected_history)
                        self.assertEqual(read.call_count, 1)
                    if corruption == "duplicate":
                        payload = approval_event(None, prepared.approvals[0])
                    else:
                        approved = prepared.approvals[0].transition(
                            expected=prepared.approvals[0], successor="approved"
                        )
                        payload = dict(approval_event(prepared.approvals[0], approved))
                        payload["record_digest"] = "sha256:" + "f" * 64
                    with closing(connect_existing_database(fixture.path)) as other:
                        transactions = SQLiteUnitOfWork(other)
                        with transactions.transaction():
                            SQLiteEventStore(other).append(
                                event_type=APPROVAL_TRANSITIONED_EVENT,
                                source=OPERATION_EVENT_SOURCE,
                                actor_id="local.node.operator",
                                payload=payload,
                            )
                    with self.assertRaises(AuthorizationCeremonyUnavailable):
                        fixture.store.get_authorization(uid(2))
                    with closing(connect_existing_database(fixture.path)) as reopened:
                        store = fixture.make_store(reopened, SQLiteUnitOfWork(reopened))
                        with self.assertRaises(AuthorizationCeremonyUnavailable):
                            store.get_authorization(uid(2))


class CeremonyRefreshReplayIndexTests(
    refresh_fixture.fixture.OAuthDiscoveryScenario, unittest.TestCase
):
    initial = refresh_fixture.OAuthRefreshTests.initial
    refresh = refresh_fixture.OAuthRefreshTests.refresh


class CeremonyGraphReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        journal_fixture.CeremonyJournalTests.setUpClass.__func__(cls)

    def setUp(self):
        self.f = journal_fixture.open_journal(self)
        self.current_expected = self.f.prepare()
        self.expected = self.f.store.get_authorization(uid(2))
        ceremony_read_memo._memo.clear()
        self.addCleanup(ceremony_read_memo._memo.clear)

    def two_operations(self):
        denied = self.f.decide("denied")
        self.f.cancel(denied.operations[0], "denied")
        self.current_expected = self.f.prepare(
            OAuthAuthorizationOperation(
                dict(self.f.operation.payload, operation_id=uid(21), lease_generation=2)
            ),
            OAuthMetadataDiscoveryApproval(
                dict(self.f.approval.payload, approval_id=uid(24), operation_id=uid(21))
            ),
        )
        self.expected = self.f.store.get_authorization(uid(2))

    def rebuild(self):
        with self.f.transactions.transaction() as scope:
            return self.f.store.rebuild(scope=scope, authorization_id=uid(2))

    def test_caught_repair_failure_retires_batch_and_rolls_back_partial_graph(self):
        self.two_operations()
        target = str(uuid5(UUID(uid(1)), OAUTH_OPERATION_RELATION))
        self.f.database.execute("DELETE FROM relation_adjacency WHERE relation_id = ?", (target,))
        before = tuple(self.f.database.execute("SELECT * FROM relations ORDER BY id"))
        events = self.f.events.list_events()
        batches, created = [], []
        load = ceremony_graph_reads._GraphReadBatch.load
        create = SQLiteRelationStore.create_relation

        def capture(batch):
            result = load(batch)
            batches.append(batch)
            return result

        def fail_after_create(store, **kwargs):
            created.append(create(store, **kwargs))
            raise RuntimeError("repair after create")

        with (
            patch.object(ceremony_graph_reads._GraphReadBatch, "load", capture),
            patch.object(SQLiteRelationStore, "create_relation", fail_after_create),
            self.f.transactions.transaction() as scope,
        ):
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.f.store.rebuild(scope=scope, authorization_id=uid(2))
            self.assertEqual(len(created), 1)
            retired = tuple(batch for batch in batches if not batch._active)
            self.assertTrue(retired)
            for batch in retired:
                self.assertIs(batch._graph._branes, batch._ordinary_branes)
                self.assertIs(batch._graph._relations, batch._ordinary_relations)
                self.assertIsNone(batch._graph._batch)
                self.assertFalse(batch.relation_rows)
                self.assertEqual(
                    batch.get_relation(target), batch._ordinary_relations.get_relation(target)
                )
        self.assertEqual(
            tuple(self.f.database.execute("SELECT * FROM relations ORDER BY id")), before
        )
        self.assertEqual(self.f.events.list_events(), events)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.f.store.get_authorization(uid(2))
        self.assertEqual(self.rebuild(), self.current_expected)

    def test_repair_does_not_adopt_conflicting_relation_ownership(self):
        target = str(uuid5(UUID(uid(1)), OAUTH_OPERATION_RELATION))
        original = SQLiteRelationStore(self.f.database).get_relation(target)
        events = self.f.events.list_events()
        for sql, damaged, restored in (
            (
                "UPDATE relations SET relation_type = ? WHERE id = ?",
                "fixture.foreign.relation",
                original.relation_type,
            ),
            (
                "UPDATE relations SET source_event_id = ? WHERE id = ?",
                events[0].id,
                original.source_event_id,
            ),
        ):
            with self.subTest(sql=sql):
                self.f.database.execute(sql, (damaged, target))
                changes = self.f.database.total_changes
                try:
                    with self.assertRaises(AuthorizationCeremonyUnavailable):
                        self.rebuild()
                    self.assertEqual(self.f.database.total_changes, changes)
                    self.assertEqual(self.f.events.list_events(), events)
                finally:
                    self.f.database.execute(sql, (restored, target))
                self.assertEqual(self.f.store.get_authorization(uid(2)), self.expected)


class CurrentCeremonyGraphTests(unittest.TestCase):
    """Current graph checks never enumerate the authorization's old neighbors."""

    @classmethod
    def setUpClass(cls):
        journal_fixture.CeremonyJournalTests.setUpClass.__func__(cls)

    def setUp(self):
        self.f = journal_fixture.open_journal(self)
        self.reads = []

        def read(statement, parameters, maximum):
            rows = [
                dict(row)
                for row in self.f.database.execute(statement, parameters).fetchmany(maximum)
            ]
            self.reads.append((statement, parameters, len(rows)))
            return rows

        self.graph = CurrentCeremonyGraph(
            self.f.store,
            read=read,
            bind=lambda name: ":" + name,
            dialect="sqlite",
        )
        reservations = {}
        dependencies = SimpleNamespace(
            _reservation=reservations.get,
            _require_single_identity=lambda _: None,
            _effect_reservation_ids=lambda _: (),
            _require_refresh_grant=lambda **_: None,
        )
        reducer = CeremonyReducer(uid(2), rules=self.f.store, dependencies=dependencies)
        with self.f.transactions.transaction():
            before = reducer.state()
            event = self.f.events.append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=operation_reserved_event(self.f.operation),
            )
            reservations[event.payload["operation_id"]] = event
            reducer.apply(event)
            self.graph.introduce(before, reducer.state())
            before = reducer.state()
            event = self.f.events.append(
                event_type=APPROVAL_TRANSITIONED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=approval_event(None, self.f.approval),
            )
            reducer.apply(event)
            self.graph.introduce(before, reducer.state())
            before = reducer.state()
            event = self.f.events.append(
                event_type=OPERATION_STAGED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=operation_staged_event(
                    reducer.operations[self.f.operation.payload["operation_id"]],
                    successor="discovery_approval",
                    commitment_digest=self.f.approval.digest,
                ),
            )
            reducer.apply(event)
            self.graph.introduce(before, reducer.state())
            reducer.finish()
        self.state = reducer.state()
        self.reads.clear()
