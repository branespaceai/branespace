"""Bounded source current proofs, exact graph coordinates and explicit historical audit."""

import sqlite3
import time
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.sqlite.governance.connections.remote_sources import (
    SQLiteRemoteSourceStore,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.kernel.domain.tools.remote.sources import (
    REMOTE_SOURCE_EVENT_SOURCE,
    REMOTE_SOURCE_EVENTS,
    remote_source_event_payload,
)
from branespace.kernel.ports.tools.remote_sources import RemoteSourcePersistenceError
from tests.integration.extensions.authorization.registration import (
    test_selection_journal as selection_fixture,
)


class RemoteSourceCurrentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        selection_fixture.RegistrationSelectionJournalTests.setUpClass()
        cls.addClassCleanup(selection_fixture.RegistrationSelectionJournalTests.doClassCleanups)

    def setUp(self):
        self.fixture = selection_fixture.RegistrationSelectionJournalTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.database = self.fixture.database
        self.store = self.fixture.sources
        self.source = self.fixture.source
        self.transactions = self.fixture.transactions

    def update(self):
        replacement = replace(self.source, revision=self.source.revision + 1)
        with self.transactions.transaction() as scope:
            self.source = self.store.compare_and_set(
                scope=scope, expected=self.source, replacement=replacement
            )
        return self.source

    def test_cold_current_work_is_bounded_at_one_ten_hundred_and_thousand_versions(self):
        observations = []
        for revision in range(1, 1001):
            if revision > 1:
                self.update()
            with self.transactions.transaction():
                self.store._relations.create_relation(
                    relation_id=str(uuid4()),
                    relation_type="fixture.historical.reference",
                    participants=self.source.relation_participants,
                    source_event_id=self.source.connection_created_event_id,
                )
            if revision not in (1, 10, 100, 1000):
                continue
            queries, steps, row_count = [], [0], [0]
            original_factory = self.database.row_factory

            def count_row(cursor, values, count=row_count):
                count[0] += 1
                return sqlite3.Row(cursor, values)

            self.database.row_factory = count_row
            started = time.perf_counter()
            self.database.set_trace_callback(queries.append)
            self.database.set_progress_handler(
                lambda steps=steps: steps.__setitem__(0, steps[0] + 100) or 0, 100
            )
            try:
                cold = SQLiteRemoteSourceStore(self.database, transactions=self.transactions)
                with patch.object(
                    cold, "_lineage", side_effect=AssertionError("current read replayed history")
                ):
                    self.assertEqual(cold.get(self.source.source_brane_id), self.source)
            finally:
                elapsed_ms = (time.perf_counter() - started) * 1000
                self.database.row_factory = original_factory
                self.database.set_trace_callback(None)
                self.database.set_progress_handler(None, 0)
            reads = [sql for sql in queries if sql.lstrip().upper().startswith("SELECT")]
            plans = [
                tuple(row)
                for sql in reads
                for row in self.database.execute("EXPLAIN QUERY PLAN " + sql)
            ]
            self.assertFalse(any("SCAN events" in str(plan) for plan in plans), plans)
            self.assertFalse(any("events_event_type_idx" in str(plan) for plan in plans), plans)
            observations.append((revision, len(reads), steps[0], row_count[0], elapsed_ms))
        self.assertEqual(len({value[1] for value in observations}), 1, observations)
        self.assertLessEqual(max(value[2] for value in observations), 1500, observations)
        self.assertLessEqual(
            max(value[2] for value in observations) - min(value[2] for value in observations),
            300,
            observations,
        )
        self.assertLessEqual(max(value[3] for value in observations), 15, observations)
        self.observations = observations

    def test_terminal_states_use_bounded_tail_and_keep_relation_publication(self):
        for _ in range(6):
            self.update()
        relation_event = self.store._relations.get_relation(self.source.relation_id).source_event_id
        for state in ("disabled", "deleted"):
            replacement = replace(self.source, revision=self.source.revision + 1, state=state)
            with self.transactions.transaction() as scope:
                self.source = self.store.compare_and_set(
                    scope=scope, expected=self.source, replacement=replacement
                )
            self.assertEqual(self.store.get(self.source.source_brane_id), self.source)
            self.assertEqual(self.store.audit(self.source.source_brane_id), self.source)
            self.assertEqual(
                self.store._relations.get_relation(self.source.relation_id).source_event_id,
                relation_event,
            )

    def test_cold_source_set_keeps_all_evidence_in_one_statement(self):
        statements = []
        self.database.set_trace_callback(statements.append)
        try:
            self.assertEqual(self.store.get(self.source.source_brane_id), self.source)
        finally:
            self.database.set_trace_callback(None)
        reads = [sql for sql in statements if sql.lstrip().upper().startswith(("SELECT", "WITH"))]
        self.assertEqual(len(reads), 1, reads)
        self.assertIn("source_graph_connection_creation", reads[0])
        self.assertIn("source_graph_adjacency", reads[0])

    def test_batched_source_rejects_participant_overflow(self):
        with self.transactions.transaction():
            self.database.execute(
                "INSERT INTO relation_participants (relation_id,position,role,target_type,target_id) "
                "VALUES (?,3,'unexpected','brane',?)",
                (self.source.relation_id, self.fixture.registration.payload["registration_id"]),
            )
        with self.assertRaises(RemoteSourcePersistenceError):
            self.store.get(self.source.source_brane_id)

    def test_batched_source_preserves_unexpected_current_event_identity(self):
        with self.transactions.transaction():
            self.fixture.events.append(
                event_type=REMOTE_SOURCE_EVENTS[1],
                source="fixture.unexpected",
                actor_id="local.node.operator",
                payload={"source_brane_id": self.source.source_brane_id},
            )
        with self.assertRaises(RemoteSourcePersistenceError):
            self.store.get(self.source.source_brane_id)

    def test_projection_and_current_relation_corruption_fail_closed(self):
        self.update()
        with self.transactions.transaction():
            self.database.execute(
                "UPDATE agent_tool_remote_sources SET relation_event_id = source_event_id"
            )
            with self.assertRaises(RemoteSourcePersistenceError):
                self.store.get(self.source.source_brane_id)

    def test_returning_to_previous_connection_keeps_new_graph_publication(self):
        first = self.source
        first_relation_event = self.store._relations.get_relation(first.relation_id).source_event_id
        original = self.fixture.events.get_event(first.connection_created_event_id)
        payload = dict(original.payload) | {"connection_id": "conn_" + uuid4().hex}
        with self.transactions.transaction() as scope:
            SQLiteConnectionStore(self.database).create(
                **{k: v for k, v in payload.items() if k != "origin"}
            )
            event = self.fixture.events.append(
                event_type=original.event_type,
                source=original.source,
                actor_id=original.actor_id,
                payload=payload,
            )
            second = replace(
                first,
                revision=2,
                connection_id=payload["connection_id"],
                connection_created_event_id=event.id,
            )
            self.store.compare_and_set(scope=scope, expected=first, replacement=second)
            final = replace(first, revision=3)
            self.store.compare_and_set(scope=scope, expected=second, replacement=final)
        self.assertEqual(self.store.get(first.source_brane_id), final)
        current_relation = self.store._relations.get_relation(first.relation_id)
        self.assertNotEqual(current_relation.source_event_id, first_relation_event)
        with self.transactions.transaction():
            self.store._write_relation(final, first_relation_event)
            with self.assertRaises(RemoteSourcePersistenceError):
                self.store.get(first.source_brane_id)

    def test_current_relation_missing_participant_fails_closed(self):
        with self.transactions.transaction():
            self.database.execute(
                "DELETE FROM relation_participants WHERE relation_id=? AND position=2",
                (self.source.relation_id,),
            )
        with self.assertRaises(RemoteSourcePersistenceError):
            self.store.get(self.source.source_brane_id)

    def test_current_tail_rejects_skipped_revision_even_with_matching_projection(self):
        imaginary_previous = replace(self.source, revision=100)
        invalid_head = replace(self.source, revision=101)
        kind, payload = remote_source_event_payload(imaginary_previous, invalid_head)
        with self.transactions.transaction():
            event = self.fixture.events.append(
                event_type=kind,
                source=REMOTE_SOURCE_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
            self.store._write_projection(invalid_head, event.id)
        with self.assertRaises(RemoteSourcePersistenceError):
            self.store.get(self.source.source_brane_id)

    def test_old_invalid_publication_is_rejected_by_explicit_audit(self):
        with self.transactions.transaction():
            for index in range(6):
                replacement = replace(self.source, revision=self.source.revision + 1)
                kind, payload = remote_source_event_payload(self.source, replacement)
                event = self.fixture.events.append(
                    event_type=kind,
                    source=REMOTE_SOURCE_EVENT_SOURCE,
                    actor_id="invalid.actor" if index == 0 else "local.node.operator",
                    payload=payload,
                )
                self.store._write_projection(replacement, event.id)
                self.source = replacement
        self.assertEqual(self.store.get(self.source.source_brane_id), self.source)
        with self.assertRaises(RemoteSourcePersistenceError):
            self.store.audit(self.source.source_brane_id)
        with (
            self.transactions.transaction() as scope,
            self.assertRaises(RemoteSourcePersistenceError),
        ):
            self.store.rebuild(scope=scope, source_brane_id=self.source.source_brane_id)

    def test_current_connection_creation_duplicate_still_fails_closed(self):
        original = self.fixture.events.get_event(self.source.connection_created_event_id)
        with self.transactions.transaction():
            self.fixture.events.append(
                event_type=original.event_type,
                source=original.source,
                actor_id=original.actor_id,
                payload=original.payload,
            )
        with self.assertRaises(RemoteSourcePersistenceError):
            self.store.get(self.source.source_brane_id)
