"""Fresh SQL dependencies, detached replay values, and transaction-local mutations."""

from __future__ import annotations

import sqlite3
import unittest
from collections.abc import Mapping
from contextlib import closing
from json import dumps
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.ceremony.acquisition import (
    connection_lookup,
)
from branespace.data_layer.common.authorization_journal.ceremony.history import ceremony_replay
from branespace.data_layer.sqlite.database import _dependency_memo
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.authorizations import ceremonies, ceremony_read_memo
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray, to_json_compatible
from branespace.kernel.services.connections.oauth._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
)
from branespace.kernel.services.connections.oauth._journals.effect_events import (
    EFFECT_RESERVED_EVENT,
)
from branespace.kernel.services.connections.oauth._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    operation_reserved_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthAuthorizationOperation,
    OAuthMetadataDiscoveryApproval,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import EPOCH, uid
from tests.integration.extensions.authorization.lifecycle import test_ceremony_journal as fixture
from tests.integration.extensions.authorization.lifecycle import test_refresh as refresh_fixture


class _RollbackProbe(Exception):
    pass


def _spy(owner, method):
    return patch.object(owner, method, wraps=getattr(owner, method))


def _recorded_facts(store, authorization_id):
    with store._snapshot():
        reader = _dependency_memo._ReplayReader(
            store._db, maximum_queries=4096, maximum_entry_bytes=16 * 1024 * 1024
        )
        return ceremony_read_memo._recorded(store, reader)._facts(authorization_id)


def _expected_history(case, store, current):
    # The mutation returns bounded current facts. Reconstruct the full history
    # without a checkpoint as the independent reference for cached audit reads.
    with store._snapshot():
        history, _ = ceremony_replay.replay_ceremony(store, current.authorization_id)
    fixture.CeremonyJournalTests.assert_current_matches_history(case, history, current)
    return history


class CeremonyReadMemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.CeremonyJournalTests.setUpClass.__func__(cls)

    def setUp(self):
        self.f = fixture.CeremonyJournalTests()
        self.f.root, self.f.base = self.root, self.base
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.prepared = self.f.prepare()
        self.expected = _expected_history(self, self.f.store, self.prepared)
        ceremony_read_memo._memo.clear()
        self.addCleanup(ceremony_read_memo._memo.clear)

    def read(self, connection=None):
        store = (
            self.f.store
            if connection is None
            else self.f.make_store(connection, SQLiteUnitOfWork(connection))
        )
        return store.get_authorization(uid(2))

    def test_unchanged_fresh_connection_reuses_reconstruction_without_sharing_result(self):
        with _spy(ceremonies, "replay_ceremony") as replay:
            first = self.read()
            private = ceremony_read_memo._memo.get((uid(2), ceremonies.replay_ceremony)).result
            with (
                closing(connect_existing_database(self.f.path)) as other,
                _spy(_dependency_memo, "_detached") as detach,
            ):
                second = self.read(other)
            self.assertIs(detach.call_args_list[0].args[0], private)
            # Selecting just the snapshot from a retained replay leaves the
            # private event inventory untouched.
            with (
                self.f.store._snapshot(),
                _spy(_dependency_memo, "_detached") as selected,
            ):
                snapshot = ceremony_read_memo.replay_unchanged(
                    self.f.store, uid(2), ceremonies.replay_ceremony, snapshot_only=True
                )
            self.assertIs(selected.call_args_list[0].args[0], private[0])
            self.assertFalse(any(call.args[0] is private[1] for call in selected.call_args_list))
            self.assertEqual(snapshot, first)
            with self.f.store._snapshot():
                self.assertEqual(self.f.store._read(uid(2)), private)
            self.assertEqual(replay.call_count, 1)
        self.assertEqual(first, self.expected)
        self.assertEqual(second, first)
        self.assertIsNot(first, second)
        self.assertIsNot(first.approvals[0], second.approvals[0])
        self.assertEqual(self.f.calls, ["parents"])

    # Exercise prefix reuse when the optional dependency batch is unavailable.
    @patch.object(ceremonies.SQLiteAuthorizationCeremonyStore, "_history_dependencies", None)
    def test_appended_approval_folds_only_the_new_event_and_matches_full_replay(self):
        self.read()
        old_facts = self.f.store._facts(uid(2))
        approved = self.f.decide()
        with (
            _spy(ceremonies, "event_from_row") as parse,
            _spy(ceremony_replay, "replay_operation_event") as operations,
            _spy(ceremony_replay, "replay_approval_event") as approvals,
        ):
            audited = self.read()
        self.assertEqual(operations.call_count, 0)
        self.assertEqual(approvals.call_count, 1)
        old_ids = {fact.id for fact in old_facts if fact.event_type != OPERATION_RESERVED_EVENT}
        # Identity validation may still parse reservations; old fact parsing is gone.
        self.assertFalse(old_ids.intersection(call.args[0]["id"] for call in parse.call_args_list))
        self.assertIn(
            APPROVAL_TRANSITIONED_EVENT,
            [call.args[0]["event_type"] for call in parse.call_args_list],
        )
        ceremony_read_memo._memo.clear()
        self.assertEqual(self.read(), audited)
        self.assertEqual(audited, _expected_history(self, self.f.store, approved))

    def test_parsed_facts_require_all_historical_columns_and_complete_prefix(self):
        self.read()
        original = self.f.store._facts(uid(2))
        assignments = (
            "sequence=sequence+100000",
            "id='changed.id'",
            "event_type='fixture.changed'",
            "actor_id=NULL",
            "source='fixture.changed'",
            "created_at='changed.time'",
            "payload_json=json_set(payload_json, '$.fixture_extra', 1)",
        )
        mutations = [
            f"UPDATE events SET {value} WHERE sequence={original[0].sequence}"
            for value in assignments
        ]
        mutations += [
            f"DELETE FROM events WHERE sequence={original[-1].sequence}",
            "ALTER TABLE events ADD COLUMN fixture_column TEXT",
        ]
        for sql in mutations:
            with self.subTest(sql=sql):
                self.f.database.execute("SAVEPOINT changed_fact")
                try:
                    self.f.database.execute("PRAGMA defer_foreign_keys=ON")
                    self.f.database.execute("DROP TRIGGER events_no_update")
                    self.f.database.execute("DROP TRIGGER events_no_delete")
                    self.f.database.execute(sql)
                    with _spy(ceremonies, "event_from_row") as parse:
                        changed = _recorded_facts(self.f.store, uid(2))
                    self.assertEqual(parse.call_count, len(changed))
                    self.assertGreater(parse.call_count, 0)
                finally:
                    self.f.database.execute("ROLLBACK TO changed_fact")
                    self.f.database.execute("RELEASE changed_fact")
                with _spy(ceremonies, "event_from_row") as parse:
                    self.assertEqual(_recorded_facts(self.f.store, uid(2)), original)
                self.assertEqual(parse.call_count, 0)

    def test_parsed_facts_do_not_cross_authorizations_or_custom_readers(self):
        self.read()
        original = self.f.store._facts(uid(2))
        self.assertEqual(_recorded_facts(self.f.store, uid(90)), ())
        with _spy(ceremonies, "event_from_row") as parse:
            self.assertEqual(_recorded_facts(self.f.store, uid(2)), original)
        self.assertEqual(parse.call_count, 0)
        saved_factory = self.f.database.row_factory
        self.f.database.row_factory = lambda cursor, row: sqlite3.Row(cursor, row)
        try:
            with _spy(ceremonies, "event_from_row") as parse:
                self.assertEqual(self.read(), self.expected)
            self.assertTrue(
                {fact.id for fact in original}.issubset(
                    call.args[0]["id"] for call in parse.call_args_list
                )
            )
        finally:
            self.f.database.row_factory = saved_factory
        ceremony_read_memo._memo.clear()
        with _spy(ceremonies, "event_from_row") as parse:
            self.assertEqual(_recorded_facts(self.f.store, uid(2)), original)
        self.assertEqual(parse.call_count, len(original))

    # The unbatched repair reducer can reuse its prefix only after revalidation.
    @patch.object(ceremonies.SQLiteAuthorizationCeremonyStore, "_history_dependencies", None)
    def test_repair_reuses_fold_but_repairs_current_graph_without_appending_events(self):
        self.read()
        before = self.f.events.list_events()
        self.f.database.execute("DELETE FROM relation_adjacency")
        with (
            _spy(ceremony_replay, "replay_operation_event") as operations,
            self.f.transactions.transaction(),
        ):
            repaired, _ = self.f.store._read(uid(2), repair=True)
        self.assertEqual(operations.call_count, 0)
        self.assertEqual(repaired, self.expected)
        self.assertEqual(self.f.events.list_events(), before)
        self.assertEqual(self.read(), self.expected)

    def test_duplicate_prior_operation_in_foreign_history_rejects_reused_prefix(self):
        self.read()
        with self.f.transactions.transaction():
            self.f.events.append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=operation_reserved_event(self.f.operation) | {"authorization_id": uid(90)},
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()

    def test_duplicate_operation_appended_to_own_prefix_is_not_accepted(self):
        self.read()
        with self.f.transactions.transaction():
            self.f.events.append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=operation_reserved_event(self.f.operation),
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()

    def test_rolled_back_prefix_cannot_authorize_a_different_same_length_successor(self):
        self.read()
        with self.assertRaises(_RollbackProbe), self.f.transactions.transaction() as scope:
            approved = self.f.store.decide(
                scope=scope, expected=self.f.approval, successor="approved"
            )
            self.assertEqual(self.read(), _expected_history(self, self.f.store, approved))
            raise _RollbackProbe
        denied = self.f.decide("denied")
        self.assertEqual(denied.approvals[0].payload["state"], "denied")
        ceremony_read_memo._memo.clear()
        self.assertEqual(self.read(), _expected_history(self, self.f.store, denied))

    def test_custom_instance_validator_bypasses_previous_fold_and_whole_result(self):
        self.read()
        for method in ("_reservation", "_read", "_replay"):
            with (
                self.subTest(method=method),
                patch.object(self.f.store, method, side_effect=AuthorizationCeremonyUnavailable),
                self.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                self.read()

    def test_same_authorization_cannot_change_its_profile_in_an_appended_reservation(self):
        denied = self.f.decide("denied")
        self.f.cancel(denied.operations[0], "denied")
        self.read()
        changed = OAuthAuthorizationOperation(
            dict(
                self.f.operation.payload,
                operation_id=uid(21),
                lease_generation=2,
            )
        )
        payload = to_json_compatible(operation_reserved_event(changed))
        payload["operation_record"]["authorization_profile_id"] = "fixture.other.profile"
        # The typed contract itself forbids a foreign profile; corrupt raw storage
        # must not turn that impossible record into a usable appended successor.
        with self.assertRaises(ValueError):
            OAuthAuthorizationOperation(payload["operation_record"])
        with self.f.transactions.transaction():
            self.f.events.append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()
        ceremony_read_memo._memo.clear()
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()

    def test_eight_distinct_histories_retain_the_previous_warm_capacity(self):
        histories = []
        for number in range(8):
            f = fixture.CeremonyJournalTests()
            f.root, f.base = self.root, self.base
            self.addCleanup(f.doCleanups)
            f.setUp()
            auth, connection_id = uid(100 + number), f"conn_{200 + number:032x}"
            original = fixture.SQLiteConnectionStore(f.database).get(
                f.operation.payload["connection_id"]
            )
            fields = {
                name: getattr(original, name)
                for name in (
                    "display_name",
                    "connection_type_id",
                    "declaring_plugin_id",
                    "connection_type_digest",
                    "settings",
                    "secret_refs",
                )
            } | {"connection_id": connection_id}
            with f.transactions.transaction():
                connection = fixture.SQLiteConnectionStore(f.database).create(**fields)
                event = f.events.append(
                    event_type=fixture.CONNECTION_CREATED_EVENT_TYPE,
                    source=fixture.CONNECTION_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload=fixture.connection_created_payload(
                        **fields, origin=fixture.ConnectionOrigin("cli", "trusted_local_command")
                    ),
                )
            binding = fixture.connection_binding_digest(connection)
            f.operation = OAuthAuthorizationOperation(
                dict(
                    f.operation.payload,
                    connection_id=connection_id,
                    connection_binding_digest=binding,
                    expected_connection_revision=event.sequence,
                )
            )
            approval = to_json_compatible(f.approval.payload)
            approval["parents"].update(
                connection_id=connection_id,
                connection_binding_digest=binding,
                connection_revision=event.sequence,
            )
            f.approval = OAuthMetadataDiscoveryApproval(approval)
            expected = f.prepare(
                OAuthAuthorizationOperation(dict(f.operation.payload, authorization_id=auth)),
                OAuthMetadataDiscoveryApproval(dict(f.approval.payload, authorization_id=auth)),
            )
            histories.append((f, auth, _expected_history(self, f.store, expected)))
        ceremony_read_memo._memo.clear()
        retained = set()
        with _spy(ceremonies, "replay_ceremony") as replay:
            for _ in range(2):
                for f, auth, expected in histories:
                    connection = f.operation.payload["connection_id"]
                    profile = f.operation.payload["authorization_profile_id"]
                    retained.add((type(f.store)._lookup_authorization_id, connection, profile))
                    retained.add((auth, replay))
                    self.assertEqual(f.store.get_for_connection(connection, profile), expected)
            self.assertEqual(replay.call_count, 8)
        self.assertEqual(set(ceremony_read_memo._memo._entries), retained)
        self.assertLessEqual(ceremony_read_memo._memo._bytes, 64 * 1024 * 1024)

    def test_lookup_renews_reservations_and_rollback_without_repeating_constructors(self):
        connection, profile = (
            self.f.operation.payload[name] for name in ("connection_id", "authorization_profile_id")
        )

        def lookup():
            return self.f.store.authorization_id_for_connection(connection, profile)

        with _spy(connection_lookup, "replay_operation_event") as replay:
            self.assertEqual(lookup(), uid(2))
            self.assertEqual(lookup(), uid(2))
            self.assertEqual(replay.call_count, 1)
        self.f.database.execute("SAVEPOINT corrupt_lookup")
        try:
            self.f.database.execute("DROP TRIGGER events_no_update")
            self.f.database.execute(
                "UPDATE events SET actor_id = 'foreign.actor' WHERE event_type = ?",
                (OPERATION_RESERVED_EVENT,),
            )
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                lookup()
        finally:
            self.f.database.execute("ROLLBACK TO corrupt_lookup")
            self.f.database.execute("RELEASE corrupt_lookup")
        self.assertEqual(lookup(), uid(2))
        denied = self.f.decide("denied")
        self.f.cancel(denied.operations[0], "denied")
        self.f.prepare(
            OAuthAuthorizationOperation(
                dict(self.f.operation.payload, operation_id=uid(21), lease_generation=2)
            ),
            OAuthMetadataDiscoveryApproval(
                dict(self.f.approval.payload, approval_id=uid(24), operation_id=uid(21))
            ),
        )
        with _spy(connection_lookup, "replay_operation_event") as replay:
            self.assertEqual(lookup(), uid(2))
            self.assertEqual(lookup(), uid(2))
            self.assertEqual(replay.call_count, 2)

    def test_lookup_preserves_custom_reader_and_selector_semantics(self):
        connection, profile = (
            self.f.operation.payload[name] for name in ("connection_id", "authorization_profile_id")
        )
        self.assertEqual(self.f.store.authorization_id_for_connection(connection, profile), uid(2))
        original_factory = self.f.database.row_factory
        self.f.database.row_factory = lambda cursor, row: sqlite3.Row(cursor, row)
        try:
            with _spy(connection_lookup, "replay_operation_event") as replay:
                for _ in range(2):
                    self.assertEqual(
                        self.f.store.authorization_id_for_connection(connection, profile), uid(2)
                    )
                self.assertEqual(replay.call_count, 2)
        finally:
            # Assign explicitly: deleting sqlite3's C descriptor is not a restore.
            self.f.database.row_factory = original_factory
        # The pre-existing lookup accepts nonmatching selectors by returning no identity.
        self.assertIsNone(self.f.store.authorization_id_for_connection(connection, []))

    def test_cached_missing_lookup_is_invalidated_by_a_new_reservation(self):
        profile = self.f.operation.payload["authorization_profile_id"]
        connection_id = f"conn_{90:032x}"
        self.assertIsNone(self.f.store.authorization_id_for_connection(connection_id, profile))
        operation = OAuthAuthorizationOperation(
            dict(
                self.f.operation.payload,
                connection_id=connection_id,
                authorization_id=uid(91),
                operation_id=uid(92),
            )
        )
        with self.f.transactions.transaction():
            self.f.events.append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=operation_reserved_event(operation),
            )
        self.assertEqual(
            self.f.store.authorization_id_for_connection(connection_id, profile), uid(91)
        )
        # Identity discovery alone never proves the graph or readiness.
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.f.store.get_for_connection(connection_id, profile)

    def test_small_capture_budget_falls_back_without_changing_the_result(self):
        for limits in ({"maximum_queries": 1}, {"maximum_entry_bytes": 1024}):
            with self.subTest(limits=limits):
                memo = CeremonyReadMemoBoundaryTests.memo(**limits)
                with patch.object(ceremony_read_memo, "_memo", memo):
                    self.assertEqual(self.read(), self.expected)
                    with self.f.transactions.transaction() as scope:
                        self.assertEqual(
                            self.f.store.rebuild(scope=scope, authorization_id=uid(2)),
                            self.prepared,
                        )
                    self.assertEqual(memo._bytes, 0)
                    self.assertEqual(len(memo._entries), 0)

    def test_graph_and_projection_changes_reject_without_advancing_event_head(self):
        self.assertEqual(self.read(), self.expected)
        head = self.f.database.execute("SELECT MAX(sequence) FROM events").fetchone()[0]
        for sql in (
            "DELETE FROM relation_adjacency",
            "UPDATE relations SET weight = 2.0",
            "UPDATE relation_participants SET role = 'wrong'",
            "UPDATE branes SET brane_type = 'fixture.foreign'",
        ):
            with self.subTest(sql=sql):
                self.f.database.execute("SAVEPOINT corrupt_projection")
                try:
                    self.f.database.execute(sql)
                    self.assertEqual(
                        self.f.database.execute("SELECT MAX(sequence) FROM events").fetchone()[0],
                        head,
                    )
                    with self.assertRaises(AuthorizationCeremonyUnavailable):
                        self.read()
                finally:
                    self.f.database.execute("ROLLBACK TO corrupt_projection")
                    self.f.database.execute("RELEASE corrupt_projection")
                self.assertEqual(self.read(), self.expected)

    def test_changed_canonical_payload_rejects_even_with_unchanged_head(self):
        self.read()
        head = self.f.database.execute("SELECT MAX(sequence) FROM events").fetchone()[0]
        # Simulate damaged canonical storage in this disposable database.
        self.f.database.execute("DROP TRIGGER events_no_update")
        self.f.database.execute(
            "UPDATE events SET payload_json = json_set(payload_json, '$.record_digest', ?) "
            "WHERE event_type = ?",
            ("sha256:" + "f" * 64, APPROVAL_TRANSITIONED_EVENT),
        )
        self.assertEqual(
            self.f.database.execute("SELECT MAX(sequence) FROM events").fetchone()[0], head
        )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()

    def test_other_authorization_identity_is_part_of_the_read_dependencies(self):
        self.read()
        facts_before = self.f.store._facts(uid(2))
        value = to_json_compatible(self.f.operation.payload)
        value.update(operation_id=uid(31), authorization_id=uid(32))
        with (
            closing(connect_existing_database(self.f.path)) as other,
            SQLiteUnitOfWork(other).transaction(),
        ):
            SQLiteEventStore(other).append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=operation_reserved_event(OAuthAuthorizationOperation(value)),
            )
        self.assertEqual(self.f.store._facts(uid(2)), facts_before)
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.read()

    def test_uncommitted_replay_cannot_survive_rollback_as_current_state(self):
        self.read()
        with self.assertRaises(_RollbackProbe), self.f.transactions.transaction() as scope:
            approved = self.f.store.decide(
                scope=scope, expected=self.f.approval, successor="approved"
            )
            self.assertEqual(self.read(), _expected_history(self, self.f.store, approved))
            raise _RollbackProbe
        with closing(connect_existing_database(self.f.path)) as other:
            self.assertEqual(self.read(other), self.expected)

    def test_existing_wal_snapshot_is_not_replaced_with_a_newer_connections_result(self):
        self.f.database.execute("PRAGMA journal_mode = WAL")
        with closing(sqlite3.connect(self.f.path, isolation_level=None)) as old:
            old.row_factory = sqlite3.Row
            old.execute("BEGIN")
            self.assertEqual(self.read(old), self.expected)
            approved = self.f.decide()
            self.assertEqual(self.read(), _expected_history(self, self.f.store, approved))
            self.assertEqual(self.read(old), self.expected)
            old.execute("ROLLBACK")
            self.assertEqual(self.read(old), _expected_history(self, self.f.store, approved))

    def test_repair_executes_owned_graph_rebuild_and_does_not_add_events(self):
        self.read()
        before = self.f.events.list_events()
        self.f.database.execute("DELETE FROM relation_adjacency")
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()
        with self.f.transactions.transaction() as scope:
            result = self.f.store.rebuild(scope=scope, authorization_id=uid(2))
        self.assertEqual(result, self.prepared)
        self.assertEqual(self.f.events.list_events(), before)
        self.assertEqual(self.read(), self.expected)

    def test_a_cached_historical_approval_does_not_extend_its_live_deadline(self):
        approved = self.f.decide()
        self.assertEqual(self.read(), _expected_history(self, self.f.store, approved))
        self.f.clock.return_value = (EPOCH + 121_000) * 1_000_000
        self.assertEqual(self.read(), _expected_history(self, self.f.store, approved))
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.f.consume(approved.approvals[0])

    def test_equal_python_scalars_with_different_sqlite_types_do_not_validate_a_hit(self):
        self.f.database.execute("CREATE TABLE memo_probe(value)")
        self.f.database.execute("INSERT INTO memo_probe VALUES (1)")

        def replay(journal, authorization_id):
            row = journal._db.execute("SELECT value FROM memo_probe").fetchone()
            if type(row[0]) is not int:
                raise ValueError("noninteger replay input")
            return row[0], ()

        with self.f.store._snapshot():
            self.assertEqual(
                ceremony_read_memo.replay_unchanged(self.f.store, uid(90), replay), (1, ())
            )
        self.f.database.execute("UPDATE memo_probe SET value = 1.0")
        with self.f.store._snapshot(), self.assertRaisesRegex(ValueError, "noninteger"):
            ceremony_read_memo.replay_unchanged(self.f.store, uid(90), replay)

    def test_column_rename_cannot_reuse_equal_positional_query_results(self):
        self.f.database.execute("CREATE TABLE memo_probe(value INTEGER)")
        self.f.database.execute("INSERT INTO memo_probe VALUES (1)")

        def replay(journal, authorization_id):
            row = journal._db.execute("SELECT * FROM memo_probe").fetchone()
            if tuple(row.keys()) != ("value",):
                raise ValueError("changed replay columns")
            return row[0], ()

        with self.f.store._snapshot():
            self.assertEqual(
                ceremony_read_memo.replay_unchanged(self.f.store, uid(91), replay), (1, ())
            )
        self.f.database.execute("ALTER TABLE memo_probe RENAME COLUMN value TO other")
        with self.f.store._snapshot(), self.assertRaisesRegex(ValueError, "changed replay columns"):
            ceremony_read_memo.replay_unchanged(self.f.store, uid(91), replay)


def _first_array(value):
    if type(value) is FrozenJsonArray:
        return value
    if isinstance(value, Mapping):
        for child in value.values():
            found = _first_array(child)
            if found is not None:
                return found
    return None


class CeremonyReadMemoResourceTests(
    refresh_fixture.fixture.OAuthDiscoveryScenario, unittest.TestCase
):
    initial = refresh_fixture.OAuthRefreshTests.initial
    refresh = refresh_fixture.OAuthRefreshTests.refresh

    def test_refresh_history_keeps_external_dependencies_and_detached_nested_arrays(self):
        previous, vault = self.initial()
        with self.network(
            ({"access_token": "read.memo.fixture", "token_type": "Bearer", "expires_in": 3600},)
        ):
            expected = self.refresh(previous, vault)
        self.assertEqual(expected.lifecycle.state, "ready")
        self.assertEqual(expected.operations[-1].state.kind, "refresh")
        ceremony_read_memo._memo.clear()
        self.addCleanup(ceremony_read_memo._memo.clear)
        with closing(connect_existing_database(database_path(self.home))) as db:
            store = ceremonies.SQLiteAuthorizationCeremonyStore(
                db,
                transactions=SQLiteUnitOfWork(db),
                require_parents_current=refresh_fixture.fixture.forbidden,
                require_presenter_decision=refresh_fixture.fixture.forbidden,
                require_coordinator_start=refresh_fixture.fixture.forbidden,
            )
            expected = _expected_history(self, store, expected)
            self.assertEqual(store.get_authorization(expected.authorization_id), expected)
            original_facts = store._facts(expected.authorization_id)
            detached_facts = _recorded_facts(store, expected.authorization_id)
            nested = next(
                array
                for fact in detached_facts
                if (array := _first_array(fact.payload)) is not None
            )
            nested._values = ("fixture.mutated.event.array",)
            self.assertNotEqual(detached_facts, original_facts)
            self.assertEqual(_recorded_facts(store, expected.authorization_id), original_facts)
            result = store.get_authorization(expected.authorization_id)
            arrays = [_first_array(item.payload) for item in result.approvals]
            array = next((item for item in arrays if item is not None), None)
            self.assertIsNotNone(array)
            array._values = ("fixture.mutated.array",)
            self.assertNotEqual(result, expected)
            # The batched history retains its complete result and typed facts.
            # Both external changes below must invalidate that warmed result.
            key = (expected.authorization_id, ceremonies.replay_ceremony)
            self.assertEqual(ceremony_read_memo._memo.get(key).result[1], original_facts)
            self.assertEqual(store.get_authorization(expected.authorization_id), expected)
            facts = store._facts(expected.authorization_id)
            for corruption in ("duplicate_effect", "historical_grant"):
                with self.subTest(corruption=corruption):
                    db.execute("SAVEPOINT corrupt_external_dependency")
                    try:
                        if corruption == "duplicate_effect":
                            db.execute(
                                "INSERT INTO events (id, event_type, actor_id, source, payload_json) "
                                "SELECT ?, event_type, actor_id, source, "
                                "json_set(payload_json, '$.authorization_id', ?) FROM events "
                                "WHERE event_type = ? "
                                "AND json_extract(payload_json, '$.effect_id') = ?",
                                (
                                    str(uuid4()),
                                    str(uuid4()),
                                    EFFECT_RESERVED_EVENT,
                                    expected.effects[-1].record.payload["effect_id"],
                                ),
                            )
                        else:
                            db.execute("DROP TRIGGER events_no_update")
                            changed = db.execute(
                                "UPDATE events SET source = ? WHERE sequence = ?",
                                (
                                    "fixture.forged.grant.source",
                                    expected.effects[-1].record.payload["grant_event_revision"],
                                ),
                            )
                            self.assertEqual(changed.rowcount, 1)
                        self.assertEqual(store._facts(expected.authorization_id), facts)
                        with self.assertRaises(
                            (AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)
                        ):
                            store.get_authorization(expected.authorization_id)
                    finally:
                        db.execute("ROLLBACK TO corrupt_external_dependency")
                        db.execute("RELEASE corrupt_external_dependency")
                    self.assertEqual(store.get_authorization(expected.authorization_id), expected)


class CeremonyReadMemoBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("BEGIN")
        self.journal = SimpleNamespace(_db=self.db)
        self.addCleanup(self.db.close)
        ceremony_read_memo._memo.clear()
        self.addCleanup(ceremony_read_memo._memo.clear)

    @staticmethod
    def memo(**overrides):
        limits = dict(
            maximum_queries=4096,
            maximum_entry_bytes=16 * 1024 * 1024,
            maximum_total_bytes=64 * 1024 * 1024,
            maximum_entries=8,
        )
        return _dependency_memo._DependencyMemo(**(limits | overrides))

    def history_reads(self):
        self.db.execute(
            "CREATE TABLE events (sequence INTEGER PRIMARY KEY, id, event_type, source, payload_json)"
        )
        keys = (
            "caller_plugin_id",
            "capability_name",
            "risk_class",
            "authority_scope_schema_id",
            "authority_scope_digest",
        )
        for sequence, event_type, selector in (
            (2, "grant", "a"),
            (5, "revoke", "a"),
            (8, "grant", "a"),
            (12, "grant", "b"),
        ):
            self.db.execute(
                "INSERT INTO events VALUES (?, ?, ?, ?, ?)",
                (
                    sequence,
                    str(sequence),
                    event_type,
                    "fixture",
                    dumps(dict.fromkeys(keys, selector)),
                ),
            )
        for sequence, payload in enumerate(
            ({"effect_id": "one"}, {"effect_id": "two"}, {"effect_id": 1}, {"effect_id": None}, {}),
            start=20,
        ):
            self.db.execute(
                "INSERT INTO events VALUES (?, ?, 'effect', 'fixture', ?)",
                (sequence, str(sequence), dumps(payload)),
            )
        reader = _dependency_memo._ReplayReader(
            self.db, maximum_queries=4096, maximum_entry_bytes=16 * 1024 * 1024
        )
        for selector in ("a", "b"):
            for cutoff in (1, 2, 3, 5, 6, 8, 9, 12, 13, 30):
                reader.execute(
                    ceremony_read_memo._GRANT_READ, (cutoff, "grant", "revoke", *((selector,) * 5))
                )
        for effect in ("one", "two"):
            reader.execute(ceremony_read_memo._EFFECT_READ, ("effect", effect))
        reader.execute("SELECT 42 AS ordinary_dependency")
        return tuple(reader.reads.items())

    def test_history_batch_preserves_cutoffs_and_captures_original_dependencies(self):
        reads = self.history_reads()
        queries = []
        self.db.set_trace_callback(queries.append)
        try:
            reader = _dependency_memo._ReplayReader(
                self.db, maximum_queries=4096, maximum_entry_bytes=16 * 1024 * 1024
            )
            self.assertTrue(reader.renew(reads, ceremony_read_memo._renew_history))
        finally:
            self.db.set_trace_callback(None)
        self.assertEqual(len(queries), 4)
        self.assertEqual(tuple(reader.reads.items()), reads)
        self.assertTrue(_dependency_memo._matches(self.db, reads))
        # Events after all captured cutoffs do not alter historical decisions.
        self.db.execute(
            "INSERT INTO events SELECT 40, '40', 'revoke', source, payload_json FROM events WHERE sequence=8"
        )
        self.assertTrue(ceremony_read_memo._renew_history(self.db, reads))

    def test_history_batch_detects_changed_grants_foreign_duplicates_and_rollback(self):
        reads = self.history_reads()
        mutations = (
            "UPDATE events SET source='changed' WHERE sequence=2",
            "UPDATE events SET event_type='revoke' WHERE sequence=8",
            "UPDATE events SET payload_json=json_set(payload_json, '$.extra', 1) WHERE sequence=12",
            "DELETE FROM events WHERE sequence=5",
            "INSERT INTO events SELECT 7, '7', 'grant', source, payload_json FROM events WHERE sequence=2",
            "INSERT INTO events SELECT 50, 'foreign', event_type, source, payload_json FROM events WHERE sequence=20",
            "UPDATE events SET id=20 WHERE sequence=20",
        )
        for sql in mutations:
            with self.subTest(sql=sql):
                self.db.execute("SAVEPOINT changed")
                try:
                    self.db.execute(sql)
                    self.assertFalse(_dependency_memo._matches(self.db, reads))
                    self.assertFalse(ceremony_read_memo._renew_history(self.db, reads))
                finally:
                    self.db.execute("ROLLBACK TO changed")
                    self.db.execute("RELEASE changed")
                self.assertTrue(ceremony_read_memo._renew_history(self.db, reads))

    def test_history_batch_overflow_and_broader_json_errors_use_original_queries(self):
        reads = self.history_reads()
        for bound in ("_MAX_BATCH_ROWS", "_MAX_BATCH_BYTES", "_MAX_BATCH_PARAMETER_BYTES"):
            with self.subTest(bound=bound), patch.object(ceremony_read_memo, bound, 1):
                self.assertTrue(ceremony_read_memo._renew_history(self.db, reads))
        # A newer matching grant makes the old LIMIT 1 skip this malformed row.
        self.db.execute("UPDATE events SET payload_json='{' WHERE sequence=2")
        latest = tuple(
            item
            for item in reads
            if item[0][0] == ceremony_read_memo._GRANT_READ
            and item[0][1][0][1] == 30
            and item[0][1][3][1] == "a"
        )
        self.assertTrue(_dependency_memo._matches(self.db, latest))
        self.assertTrue(ceremony_read_memo._renew_history(self.db, latest))
        # When an original query sees the error, renewal preserves that failure.
        with self.assertRaises(sqlite3.OperationalError):
            _dependency_memo._matches(self.db, reads)
        with self.assertRaises(sqlite3.OperationalError):
            ceremony_read_memo._renew_history(self.db, reads)

    def test_history_batch_retains_columns_types_and_unbatched_empty_effects(self):
        reads = self.history_reads()
        for kind in ("columns", "types"):
            changed = []
            for key, (columns, rows) in reads:
                if key[0] == ceremony_read_memo._EFFECT_READ:
                    if kind == "columns":
                        columns = (("wrong", *columns[0][1:]),)
                    else:
                        rows = (((int, 20),),)
                changed.append((key, (columns, rows)))
            with self.subTest(kind=kind):
                self.assertFalse(ceremony_read_memo._renew_history(self.db, changed))
        reader = _dependency_memo._ReplayReader(
            self.db, maximum_queries=4096, maximum_entry_bytes=16 * 1024 * 1024
        )
        reader.execute(ceremony_read_memo._EFFECT_READ, ("effect", "missing"))
        self.assertTrue(ceremony_read_memo._renew_history(self.db, tuple(reader.reads.items())))

    def test_reader_renew_enforces_limits_and_existing_observation_consistency(self):
        reads = self.history_reads()
        for queries, size in ((1, 16 * 1024 * 1024), (4096, 1)):
            reader = _dependency_memo._ReplayReader(
                self.db, maximum_queries=queries, maximum_entry_bytes=size
            )
            self.assertFalse(reader.renew(reads, ceremony_read_memo._renew_history))
            self.assertFalse(reader.cacheable)
            self.assertEqual(reader.reads, {})
        reader = _dependency_memo._ReplayReader(
            self.db, maximum_queries=4096, maximum_entry_bytes=16 * 1024 * 1024
        )
        reader.reads[reads[0][0]] = ((), ())
        with self.assertRaises(_dependency_memo._Uncacheable):
            reader.renew(reads, ceremony_read_memo._renew_history)
        self.db.execute("DELETE FROM events WHERE sequence=20")
        empty = _dependency_memo._ReplayReader(
            self.db, maximum_queries=4096, maximum_entry_bytes=16 * 1024 * 1024
        )
        self.assertFalse(empty.renew(reads, ceremony_read_memo._renew_history))
        self.assertEqual(empty.reads, {})

    def test_entry_count_evicts_least_recently_used_and_accounts_replacement(self):
        memo = self.memo(maximum_entries=2)
        with self.subTest(limit="entries"):
            memo.put("first", _dependency_memo._Entry((), (1, ()), 3))
            memo.put("second", _dependency_memo._Entry((), (2, ()), 3))
            self.assertIsNotNone(memo.get("first"))
            memo.put("third", _dependency_memo._Entry((), (3, ()), 3))
            self.assertIsNone(memo.get("second"))
            self.assertIsNotNone(memo.get("first"))
            self.assertIsNotNone(memo.get("third"))
            self.assertEqual(memo._bytes, 6)
            memo.put("first", _dependency_memo._Entry((), (4, ()), 5))
            self.assertEqual(memo.get("first").result, (4, ()))
            self.assertEqual(memo._bytes, 8)
        memo.clear()
        self.assertEqual(memo._bytes, 0)
        self.assertIsNone(memo.get("first"))

    def test_total_bytes_evicts_least_recently_used_even_below_entry_limit(self):
        memo = self.memo(maximum_total_bytes=10)
        with self.subTest(limit="total_bytes"):
            memo.put("first", _dependency_memo._Entry((), (1, ()), 4))
            memo.put("second", _dependency_memo._Entry((), (2, ()), 4))
            self.assertIsNotNone(memo.get("first"))
            memo.put("third", _dependency_memo._Entry((), (3, ()), 4))
            self.assertIsNone(memo.get("second"))
            self.assertEqual(memo._bytes, 8)
            memo.put("first", _dependency_memo._Entry((), (4, ()), 7))
            self.assertIsNone(memo.get("third"))
            self.assertEqual(memo._bytes, 7)

    def test_oversized_readset_finishes_without_retaining_a_partial_entry(self):
        calls = 0

        def replay(journal, authorization_id):
            nonlocal calls
            calls += 1
            first = journal._db.execute("SELECT ?", (1,)).fetchone()[0]
            second = journal._db.execute("SELECT ?", (2,)).fetchone()[0]
            return first + second, ()

        for limit, value in (("maximum_queries", 1), ("maximum_entry_bytes", 1)):
            with (
                self.subTest(limit=limit),
                patch.object(ceremony_read_memo, "_memo", self.memo(**{limit: value})),
            ):
                before = calls
                for _ in range(2):
                    self.assertEqual(
                        ceremony_read_memo.replay_unchanged(
                            self.journal, "probe", replay, snapshot_only=True
                        ),
                        3,
                    )
                    self.assertIsNone(ceremony_read_memo._memo.get(("probe", replay)))
                    self.assertEqual(ceremony_read_memo._memo._bytes, 0)
                self.assertEqual(calls - before, 2)

    def test_oversized_result_finishes_without_retaining_an_entry(self):
        def replay(journal, authorization_id):
            journal._db.execute("SELECT 1").fetchone()
            return "fixture" * 1000, ()

        with patch.object(ceremony_read_memo, "_memo", self.memo(maximum_entry_bytes=4096)):
            self.assertEqual(
                ceremony_read_memo.replay_unchanged(self.journal, "probe", replay),
                ("fixture" * 1000, ()),
            )
            self.assertIsNone(ceremony_read_memo._memo.get(("probe", replay)))
            self.assertEqual(ceremony_read_memo._memo._bytes, 0)

    def test_unsupported_reader_or_cursor_operation_falls_back_to_ordinary_replay(self):
        for operation in ("cursor", "description", "fetchmany"):
            with self.subTest(operation=operation):
                calls = []

                def replay(journal, authorization_id, operation=operation, calls=calls):
                    calls.append(journal._db is self.db)
                    if operation == "cursor":
                        with closing(journal._db.cursor()) as cursor:
                            return cursor.execute("SELECT 1").fetchone()[0], ()
                    cursor = journal._db.execute("SELECT 1 AS value")
                    if operation == "description":
                        return cursor.description[0][0], ()
                    return cursor.fetchmany(1)[0][0], ()

                self.assertEqual(
                    ceremony_read_memo.replay_unchanged(
                        self.journal, "probe", replay, snapshot_only=True
                    ),
                    "value" if operation == "description" else 1,
                )
                self.assertEqual(calls, [False, True])
                self.assertIsNone(ceremony_read_memo._memo.get(("probe", replay)))

    def test_unsupported_hit_scalar_uses_ordinary_replay_without_changing_its_error(self):
        failure = None

        def replay(journal, authorization_id):
            if failure is not None:
                raise failure
            return journal._db.execute("SELECT 1").fetchone()[0], ()

        self.assertEqual(
            ceremony_read_memo.replay_unchanged(self.journal, "probe", replay), (1, ())
        )
        with patch.object(_dependency_memo, "_typed", side_effect=_dependency_memo._Uncacheable):
            self.assertEqual(
                ceremony_read_memo.replay_unchanged(self.journal, "probe", replay), (1, ())
            )
            failure = ValueError("ordinary replay failure")
            with self.assertRaises(ValueError) as caught:
                ceremony_read_memo.replay_unchanged(self.journal, "probe", replay)
            self.assertIs(caught.exception, failure)
