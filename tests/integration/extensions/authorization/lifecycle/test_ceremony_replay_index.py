"""Replay-local approval digests preserve canonical authority and fresh-read validation."""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4, uuid5

from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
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
    ceremony_graph,
    ceremony_read_memo,
)
from branespace.data_layer.sqlite.governance.authorizations.ceremony_graph import (
    AuthorizationCeremonyGraph,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthAuthorizationOperation,
    OAuthMetadataDiscoveryApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_approvals import (
    OAuthCeremonyApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
    approval_event,
    operation_authority,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    OPERATION_STAGED_EVENT,
    operation_reserved_event,
    operation_staged_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
    OAUTH_AUTHORIZATION_RELATION,
    OAUTH_OPERATION_RELATION,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import approval_payload, uid

from . import test_ceremony_journal as journal_fixture
from . import test_refresh as refresh_fixture


class CeremonyAuthorityMemoTests(unittest.TestCase):
    def test_exact_object_memo_preserves_first_match_and_falls_back_for_replaced_heads(self):
        prepared = OAuthMetadataDiscoveryApproval(approval_payload())
        equal_copy = OAuthMetadataDiscoveryApproval(prepared.payload)
        approved = prepared.transition(expected=prepared, successor="approved")
        consumed = approved.transition(expected=approved, successor="consumed")
        operation = SimpleNamespace(state=SimpleNamespace(kind="refresh"))
        identity = prepared.payload["approval_id"]
        values = (prepared, equal_copy, approved, consumed)
        digest = OAuthMetadataDiscoveryApproval.digest.fget

        for selected in values:
            target = {"ceremony_approval_digest": selected.digest}
            expected = operation_authority(values, operation, target)
            for cached in (None, {}, {identity: (selected, selected.digest)}):
                with self.subTest(state=selected.payload["state"], cached=cached is not None):
                    actual = operation_authority(
                        values, operation, target, _replay_approval_digests=cached
                    )
                    self.assertIs(actual, expected)
        self.assertIs(
            operation_authority(
                (equal_copy, prepared),
                operation,
                {"ceremony_approval_digest": prepared.digest},
                _replay_approval_digests={identity: (prepared, prepared.digest)},
            ),
            equal_copy,
        )

        for current, cached_head in ((approved, prepared), (consumed, approved)):
            calls = []

            def observed(value, *, calls=calls):
                calls.append(value)
                return digest(value)

            stale_digest = cached_head.digest
            with patch.object(OAuthMetadataDiscoveryApproval, "digest", property(observed)):
                self.assertIsNone(
                    operation_authority(
                        (current,),
                        operation,
                        {"ceremony_approval_digest": stale_digest},
                        _replay_approval_digests={identity: (cached_head, stale_digest)},
                    )
                )
            self.assertEqual(len(calls), 1)
            self.assertIs(calls[0], current)

        with patch.object(
            OAuthMetadataDiscoveryApproval,
            "digest",
            property(lambda _: self.fail("Unneeded digest")),
        ):
            self.assertIsNone(operation_authority(values, operation, None))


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

    def test_refresh_history_reuses_only_validated_current_heads_without_changing_snapshot(self):
        previous, vault = self.initial()
        with self.network(
            ({"access_token": "replay.index.fixture", "token_type": "Bearer", "expires_in": 3600},)
        ):
            refreshed = self.refresh(previous, vault)
        self.assertEqual(refreshed.lifecycle.state, "ready")
        self.assertEqual(refreshed.operations[-1].state.kind, "refresh")
        self.assertEqual(refreshed.operations[-1].state.outcome, "succeeded")
        self.assertEqual(len(self.sockets), 1)
        authorities, memo_objects, counts = [], [], []
        original_authority = operation_authority
        original_replay = ceremony_replay.replay_approval_event

        def inspect(indexed):
            # Exercise full reconstruction; cross-read reuse has separate tests.
            ceremony_read_memo._memo.clear()
            heads, transitions, seen_authorities = {}, [], []
            digest_calls, avoided = 0, 0
            current_memo = None

            def replay(current, event_type, payload):
                result = original_replay(current, event_type, payload)
                identity = result.payload["approval_id"]
                if current is not None:
                    self.assertIs(heads[identity][0], current)
                    self.assertIsNot(result, current)
                heads[identity] = (result, payload["record_digest"])
                transitions.append((result.payload["phase"], result.payload["revision"]))
                return result

            def authority(approvals, operation, binding, *, _replay_approval_digests):
                nonlocal current_memo, avoided
                if current_memo is None:
                    current_memo = _replay_approval_digests
                self.assertIs(_replay_approval_digests, current_memo)
                self.assertEqual(set(current_memo), set(heads))
                for identity, (approval, digest) in heads.items():
                    self.assertIs(current_memo[identity][0], approval)
                    self.assertEqual(current_memo[identity][1], digest)
                values = tuple(approvals)
                result = original_authority(
                    values,
                    operation,
                    binding,
                    _replay_approval_digests=current_memo if indexed else None,
                )
                seen_authorities.append(None if result is None else result.payload)
                if operation.state.kind == "refresh" and binding is not None:
                    avoided += next(
                        (index + 1 for index, item in enumerate(values) if item is result),
                        len(values),
                    )
                return result

            def count_digest(getter):
                def observed(approval):
                    nonlocal digest_calls
                    digest_calls += 1
                    return getter(approval)

                return property(observed)

            with ExitStack() as patches:
                patches.enter_context(
                    patch.object(ceremony_replay, "replay_approval_event", replay)
                )
                patches.enter_context(
                    patch.object(ceremony_replay, "operation_authority", authority)
                )
                for kind in (OAuthMetadataDiscoveryApproval, OAuthCeremonyApproval):
                    patches.enter_context(
                        patch.object(kind, "digest", count_digest(kind.digest.fget))
                    )
                result = self.inspect()
            self.assertEqual(
                transitions,
                [
                    (phase, revision)
                    for phase in ("metadata_discovery", "browser_ceremony")
                    for revision in (1, 2, 3)
                ],
            )
            self.assertIsNotNone(current_memo)
            self.assertGreater(avoided, 0)
            memo_objects.append(current_memo)
            authorities.append(seen_authorities)
            counts.append(digest_calls)
            return result, avoided

        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Replay performed DNS")),
            patch.object(
                OAuthCredentialVault,
                "read_candidate",
                side_effect=AssertionError("Replay read a credential"),
            ),
        ):
            indexed, avoided = inspect(True)
            repeated, repeated_avoided = inspect(True)
            ordinary, ordinary_avoided = inspect(False)
        self.assertEqual(indexed, refreshed)
        self.assertEqual(repeated, indexed)
        self.assertEqual(ordinary, indexed)
        self.assertEqual(authorities[0], authorities[1])
        self.assertEqual(authorities[0], authorities[2])
        self.assertIsNot(memo_objects[0], memo_objects[1])
        self.assertIsNot(memo_objects[1], memo_objects[2])
        self.assertEqual((avoided, repeated_avoided), (ordinary_avoided, ordinary_avoided))
        self.assertEqual(counts[0], counts[1])
        self.assertEqual(counts[2] - counts[0], avoided)


class CeremonyGraphReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        journal_fixture.CeremonyJournalTests.setUpClass.__func__(cls)

    def setUp(self):
        self.f = journal_fixture.CeremonyJournalTests()
        self.f.root, self.f.base = self.root, self.base
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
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

    def test_shared_authorization_is_checked_once_in_each_fresh_replay(self):
        self.two_operations()
        checks, listings = [], []
        authorization = AuthorizationCeremonyGraph._authorization

        def checked(graph, value, event, repair):
            checks.append((graph, repair))
            return authorization(graph, value, event, repair)

        def observed(original):
            def listed(store, identity):
                listings.append(identity)
                return original(store, identity)

            return listed

        with (
            patch.object(AuthorizationCeremonyGraph, "_authorization", checked),
            patch.object(
                SQLiteRelationStore,
                "list_relations_for_brane",
                observed(SQLiteRelationStore.list_relations_for_brane),
            ),
            patch.object(
                ceremony_graph._GraphReadBatch,
                "list_relations_for_brane",
                observed(ceremony_graph._GraphReadBatch.list_relations_for_brane),
            ),
        ):
            for _ in range(2):
                ceremony_read_memo._memo.clear()
                self.assertEqual(self.f.store.get_authorization(uid(2)), self.expected)
            self.assertEqual(self.rebuild(), self.current_expected)
        self.assertEqual(len(checks), 3)
        self.assertEqual([repair for _, repair in checks], [False, False, True])
        self.assertEqual(len({id(graph) for graph, _ in checks}), 3)
        self.assertEqual(listings.count(uid(2)), 3)
        self.assertEqual(listings.count(uid(1)), 3)
        self.assertEqual(listings.count(uid(21)), 3)

    def test_graph_reads_are_batched_for_256_operations_across_physical_chunks(self):
        # Exercise graph storage independently of OAuth network/consent orchestration.
        # Every synthetic graph record uses the existing disposable canonical source event.
        event = self.f.store._facts(uid(2))[0]
        records = tuple(
            OAuthAuthorizationOperation(
                dict(self.f.operation.payload, operation_id=uid(1000 + number))
            )
            for number in range(256)
        )
        with self.f.transactions.transaction():
            graph = self.f.store._graph.for_replay()
            for record in records:
                graph.operation(record, event, event, repair=True)
        branes = (uid(2), *(record.payload["operation_id"] for record in records))
        relations = (
            (uid(2), OAUTH_AUTHORIZATION_RELATION),
            *((identity, OAUTH_OPERATION_RELATION) for identity in branes[1:]),
        )
        for chunk_size in (900, 128):
            with self.subTest(chunk_size=chunk_size), self.f.store._snapshot():
                graph = self.f.store._graph.for_replay()
                selects = []
                self.f.database.set_trace_callback(selects.append)
                try:
                    with patch.object(ceremony_graph_reads, "_BIND_BATCH", chunk_size):
                        ceremony_graph.prefetch_graph(
                            graph, branes=branes, relations=relations, repair=False
                        )
                    for record in records:
                        graph.operation(record, event, event)
                finally:
                    self.f.database.set_trace_callback(None)
                queries = [sql for sql in selects if sql.lstrip().upper().startswith("SELECT ")]
                self.assertEqual(len(queries), 13 if chunk_size == 128 else 5)

    def test_batched_rows_reject_missing_and_malformed_members_at_an_unchanged_head(self):
        self.two_operations()
        self.assertEqual(self.f.store.get_authorization(uid(2)), self.expected)
        head = self.f.database.execute("SELECT MAX(sequence) FROM events").fetchone()[0]
        relation_id = str(uuid5(UUID(uid(21)), OAUTH_OPERATION_RELATION))
        for sql in (
            "DELETE FROM relation_participants WHERE relation_id = ?",
            f"UPDATE relation_participants SET target_id = '{uid(4)}' "
            "WHERE relation_id = ? AND position = 1",
            "DELETE FROM relation_adjacency WHERE relation_id = ?",
            "UPDATE relation_adjacency SET peer_role = 'wrong' WHERE relation_id = ?",
            "DELETE FROM relations WHERE id = ?",
        ):
            with self.subTest(sql=sql):
                self.f.database.execute("SAVEPOINT damage_batch")
                try:
                    self.f.database.execute(sql, (relation_id,))
                    self.assertEqual(
                        self.f.database.execute("SELECT MAX(sequence) FROM events").fetchone()[0],
                        head,
                    )
                    with self.assertRaises(AuthorizationCeremonyUnavailable):
                        self.f.store.get_authorization(uid(2))
                finally:
                    self.f.database.execute("ROLLBACK TO damage_batch")
                    self.f.database.execute("RELEASE damage_batch")
                self.assertEqual(self.f.store.get_authorization(uid(2)), self.expected)

    def test_dependency_batches_keep_indexed_access_with_ten_thousand_unrelated_events(self):
        import json

        from branespace.data_layer.common.authorization_journal.ceremony.history import dependencies
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
            EFFECT_RESERVED_EVENT,
        )

        self.two_operations()
        effects = tuple(uid(300 + number) for number in range(3))
        facts = self.f.store._facts(uid(2)) + tuple(
            SimpleNamespace(payload={"effect_id": key}, event_type="fixture", sequence=1)
            for key in effects
        )
        read = dependencies.HistoryDependencies._select

        def measure():
            acquired, steps = [], [0]

            def progress():
                steps[0] += 1
                return 0

            def selected(owner, statement, parameters, maximum):
                before = steps[0]
                result = read(owner, statement, parameters, maximum)
                acquired.append((statement, parameters, steps[0] - before))
                return result

            self.f.database.set_progress_handler(progress, 1)
            try:
                with patch.object(dependencies.HistoryDependencies, "_select", selected):
                    batch = self.f.store._history_dependencies(facts)
                batch_steps = steps[0]
                self.assertIs(type(batch), dependencies.HistoryDependencies)
                for operation in self.expected.operations:
                    self.f.store._reservation(operation.record.payload["operation_id"])
                    self.f.store._require_single_identity(operation.record)
                for effect in effects:
                    self.f.store._effect_reservation_ids(effect)
                point_steps = steps[0] - batch_steps
            finally:
                self.f.database.set_progress_handler(None, 0)
            operation = next(item for item in acquired if "oauth_ceremony_subject_id AS" in item[0])
            plan = tuple(
                row[3]
                for row in self.f.database.execute(
                    "EXPLAIN QUERY PLAN " + operation[0] + " LIMIT 128", operation[1]
                )
            )
            self.assertTrue(
                any("SEARCH" in item and "oauth_ceremony_subject_idx" in item for item in plan)
            )
            return operation[2], batch_steps, point_steps

        with self.f.transactions.transaction():
            before = measure()
            self.f.database.executemany(
                "INSERT INTO events(id,event_type,actor_id,source,payload_json) VALUES (?,?,?,?,?)",
                (
                    (
                        uid(1000 + number),
                        OPERATION_RESERVED_EVENT if number % 2 else EFFECT_RESERVED_EVENT,
                        "local.node.operator",
                        OPERATION_EVENT_SOURCE,
                        json.dumps(
                            {
                                "operation_id": uid(20000 + number),
                                "effect_id": uid(30000 + number),
                                "subject_id": uid(40000 + number),
                                "connection_id": uid(50000 + number),
                            }
                        ),
                    )
                    for number in range(10000)
                ),
            )
            after = measure()
        self.assertLessEqual(after[0], before[0] + 100)
        self.assertLess(after[1], after[2])

    def test_valid_rebuild_preserves_graph_rows_and_canonical_events(self):
        self.two_operations()
        rows = tuple(self.f.database.execute("SELECT * FROM relations ORDER BY id"))
        events = self.f.events.list_events()
        branes = tuple(self.f.database.execute("SELECT * FROM branes ORDER BY id"))
        self.assertEqual(self.rebuild(), self.current_expected)
        self.assertEqual(tuple(self.f.database.execute("SELECT * FROM branes ORDER BY id")), branes)
        self.assertEqual(
            tuple(self.f.database.execute("SELECT * FROM relations ORDER BY id")), rows
        )
        self.assertEqual(self.f.events.list_events(), events)

    def test_custom_graph_readers_keep_their_original_validation_path(self):
        graph = self.f.store._graph
        for reader, method in (
            (graph._branes, "get_brane"),
            (graph._relations, "get_relation"),
        ):
            with (
                self.subTest(method=method),
                patch.object(reader, method, side_effect=ValueError("custom graph reader")),
                self.f.store._snapshot(),
            ):
                self.assertIs(graph.for_replay(), graph)
                with self.assertRaisesRegex(ValueError, "custom graph reader"):
                    ceremony_replay.replay_ceremony(self.f.store, uid(2))

        class CustomGraph(AuthorizationCeremonyGraph):
            pass

        custom = CustomGraph(self.f.database)
        self.assertIs(custom.for_replay(), custom)

    def test_custom_connection_cannot_skip_a_later_graph_read(self):
        self.two_operations()

        class ChangingConnection(sqlite3.Connection):
            authorization_reads = 0

            def execute(self, sql, parameters=()):
                if sql.startswith("SELECT id, sequence FROM events WHERE event_type = ?"):
                    self.authorization_reads += 1
                    if self.authorization_reads == 2:
                        return super().execute("SELECT id, sequence FROM events WHERE 0")
                return super().execute(sql, parameters)

        self.assertIs(self.f.store._graph.for_replay(), self.f.store._graph)
        with closing(
            sqlite3.connect(
                f"{self.f.path.as_uri()}?mode=ro",
                uri=True,
                isolation_level=None,
                factory=ChangingConnection,
            )
        ) as database:
            database.row_factory = sqlite3.Row
            store = self.f.make_store(database, SQLiteUnitOfWork(database))
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                store.get_authorization(uid(2))
            self.assertEqual(database.authorization_reads, 2)
            self.assertEqual(database.total_changes, 0)

    def test_repair_changes_only_damaged_relation_and_no_canonical_events(self):
        self.two_operations()
        target = str(uuid5(UUID(uid(1)), OAUTH_OPERATION_RELATION))
        healthy = str(uuid5(UUID(uid(21)), OAUTH_OPERATION_RELATION))
        events = self.f.events.list_events()
        for sql in (
            "DELETE FROM relation_adjacency WHERE relation_id = ?",
            "UPDATE relations SET weight = 2.0 WHERE id = ?",
            "UPDATE relation_participants SET role = 'changed' WHERE relation_id = ? AND position = 1",
        ):
            with self.subTest(sql=sql):
                before = SQLiteRelationStore(self.f.database).get_relation(healthy)
                self.f.database.execute(sql, (target,))
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    self.f.store.get_authorization(uid(2))
                deletes = []
                self.f.database.set_trace_callback(
                    lambda statement, deletes=deletes: (
                        deletes.append(statement)
                        if statement.startswith("DELETE FROM relations WHERE")
                        else None
                    )
                )
                try:
                    self.assertEqual(self.rebuild(), self.current_expected)
                finally:
                    self.f.database.set_trace_callback(None)
                self.assertGreaterEqual(len(deletes), 1)
                self.assertTrue(all(target in statement for statement in deletes))
                self.assertEqual(SQLiteRelationStore(self.f.database).get_relation(healthy), before)
                self.assertEqual(self.f.events.list_events(), events)
                self.assertEqual(self.f.store.get_authorization(uid(2)), self.expected)

    def test_repair_rollback_keeps_damage_and_does_not_publish_cached_proof(self):
        self.two_operations()
        events = self.f.events.list_events()
        target = str(uuid5(UUID(uid(1)), OAUTH_OPERATION_RELATION))
        self.f.database.execute("DELETE FROM relation_adjacency WHERE relation_id = ?", (target,))
        with (
            self.assertRaisesRegex(RuntimeError, "rollback probe"),
            self.f.transactions.transaction() as scope,
        ):
            self.assertEqual(
                self.f.store.rebuild(scope=scope, authorization_id=uid(2)), self.current_expected
            )
            raise RuntimeError("rollback probe")
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.f.store.get_authorization(uid(2))
        self.assertEqual(self.f.events.list_events(), events)
        self.assertEqual(self.rebuild(), self.current_expected)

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

    def test_duplicate_authorization_relation_and_malformed_foreign_relation_still_reject(self):
        for corruption in ("duplicate", "foreign_malformed"):
            with self.subTest(corruption=corruption):
                self.f.database.execute("SAVEPOINT graph_probe")
                try:
                    # create_relation owns its own savepoint, but the fixture's
                    # transaction helper deliberately forbids nested BEGIN.
                    relation = SQLiteRelationStore(self.f.database).create_relation(
                        relation_id=str(uuid4()),
                        relation_type=OAUTH_AUTHORIZATION_RELATION
                        if corruption == "duplicate"
                        else "fixture.foreign.relation",
                        participants=(
                            RelationParticipant(
                                "authorization", RelationTargetType.BRANE, uid(2), 1
                            ),
                            RelationParticipant(
                                "connection",
                                RelationTargetType.EVENT,
                                self.f.events.list_events()[0].id,
                                2,
                            ),
                        ),
                        source_event_id=self.f.events.list_events()[0].id,
                    )
                    if corruption == "foreign_malformed":
                        self.f.database.execute(
                            "DELETE FROM relation_participants WHERE relation_id = ? AND position = 2",
                            (relation.id,),
                        )
                    with self.assertRaises(AuthorizationCeremonyUnavailable):
                        self.f.store.get_authorization(uid(2))
                finally:
                    self.f.database.execute("ROLLBACK TO graph_probe")
                    self.f.database.execute("RELEASE graph_probe")
                self.assertEqual(self.f.store.get_authorization(uid(2)), self.expected)


class CurrentCeremonyGraphTests(unittest.TestCase):
    """Current graph checks never enumerate the authorization's old neighbors."""

    @classmethod
    def setUpClass(cls):
        journal_fixture.CeremonyJournalTests.setUpClass.__func__(cls)

    def setUp(self):
        self.f = journal_fixture.CeremonyJournalTests()
        self.f.root, self.f.base = self.root, self.base
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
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

    def test_supplied_graph_facts_are_validated_without_storage_callbacks(self):
        facts = {}
        original = self.graph._read

        def capture(statement, parameters, maximum):
            rows = original(statement, parameters, maximum)
            for table, name in (
                ("relation_participants", "participants"),
                ("relation_adjacency", "adjacency"),
                ("relations", "relations"),
                ("branes", "branes"),
                ("events", "connection_events"),
            ):
                if " FROM " + table + " " in statement:
                    facts[name] = rows
                    break
            return rows

        with patch.object(self.graph, "_read", side_effect=capture):
            self.graph.validate(self.state)
        with patch.object(
            self.graph, "_read", side_effect=AssertionError("pure graph validation read storage")
        ):
            self.graph.validate(self.state, facts)
            corrupt = dict(facts, participants=facts["participants"][:-1])
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.graph.validate(self.state, corrupt)

    def test_exact_graph_read_work_does_not_grow_with_one_thousand_old_neighbors(self):
        observations = []
        relation = self.f.store._graph._relations.get_relation(
            str(uuid5(UUID(self.f.operation.payload["operation_id"]), OAUTH_OPERATION_RELATION))
        )
        for count in (0, 1000):
            if count:
                with self.f.transactions.transaction():
                    for _ in range(count):
                        self.f.store._graph._relations.create_relation(
                            relation_id=str(uuid4()),
                            relation_type="fixture.unrelated.history",
                            participants=relation.participants,
                            source_event_id=self.state.previous_event.id,
                        )
            self.reads.clear()
            self.graph.validate(self.state)
            observations.append((len(self.reads), sum(row_count for _, _, row_count in self.reads)))
            plans = [
                tuple(row)
                for statement, parameters, _ in self.reads
                for row in self.f.database.execute("EXPLAIN QUERY PLAN " + statement, parameters)
            ]
            self.assertFalse(any("SCAN relations" in str(plan) for plan in plans), plans)
            self.assertFalse(
                any("SCAN relation_participants" in str(plan) for plan in plans), plans
            )
        self.assertEqual(observations, [(5, 14), (5, 14)])

    def test_exact_brane_participant_and_adjacency_corruption_fail_closed(self):
        relation_id = str(
            uuid5(UUID(self.f.operation.payload["operation_id"]), OAUTH_OPERATION_RELATION)
        )
        statements = (
            ("DELETE FROM branes WHERE id=?", (self.f.approval.payload["approval_id"],)),
            (
                "DELETE FROM relation_participants WHERE relation_id=? AND position=2",
                (relation_id,),
            ),
            ("DELETE FROM relation_adjacency WHERE relation_id=?", (relation_id,)),
        )
        for statement, parameters in statements:
            with self.subTest(statement=statement), self.f.transactions.transaction():
                self.f.database.execute("SAVEPOINT current_graph_damage")
                try:
                    self.f.database.execute(statement, parameters)
                    with self.assertRaises(AuthorizationCeremonyUnavailable):
                        self.graph.validate(self.state)
                finally:
                    self.f.database.execute("ROLLBACK TO SAVEPOINT current_graph_damage")
                    self.f.database.execute("RELEASE SAVEPOINT current_graph_damage")

    def test_introduce_never_rewrites_existing_coordinates_or_repairs_missing_parent(self):
        wrong = replace(
            self.state,
            preparations={
                self.f.approval.payload["approval_id"]: self.state.previous_event,
            },
        )
        with self.f.transactions.transaction(), self.assertRaises(AuthorizationCeremonyUnavailable):
            self.graph.introduce(self.state, wrong)
        with self.f.transactions.transaction():
            approval_id = self.f.approval.payload["approval_id"]
            self.f.database.execute("DELETE FROM branes WHERE id=?", (approval_id,))
            self.graph.introduce(self.state, self.state)
            self.assertIsNone(self.f.store._graph._branes.get_brane(approval_id))
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.graph.validate(self.state)

    def test_initial_authorization_uses_its_exact_event_without_loading_its_operation(self):
        self.graph.validate(replace(self.state, initial_operation_id=str(uuid4())))

    def test_introduce_rejects_identity_reuse_instead_of_overwriting_existing_graph(self):
        with self.f.transactions.transaction(), self.assertRaises(BraneValidationError):
            self.graph.introduce(None, self.state)
        self.graph.validate(self.state)
