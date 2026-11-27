"""Real SQLite restart, exact consent CAS, writer exclusion and partial-commit faults."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4, uuid5

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.governance.authorizations.writer import SQLiteAuthorizationWriter
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    ConnectionOrigin,
    connection_binding_digest,
    connection_created_payload,
    connection_updated_payload,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthAuthorizationOperation,
    OAuthMetadataDiscoveryApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
    approval_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    operation_reserved_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
    OAUTH_OPERATION_RELATION,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import (
    CONNECTION_ID,
    EPOCH,
    approval_payload,
    operation_payload,
    uid,
)


class CeremonyJournalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="branespace-ceremony-journal-")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.base = cls.root / "base"
        initialize_database(cls.base)

    def setUp(self):
        self.path = database_path(self.root / str(uuid4()))
        self.path.parent.mkdir(parents=True)
        shutil.copyfile(database_path(self.base), self.path)
        self.database = connect_existing_database(self.path)
        self.addCleanup(self.database.close)
        self.transactions = SQLiteUnitOfWork(self.database)
        self.events = SQLiteEventStore(self.database)
        review = approval_payload()
        fields = {
            "connection_id": CONNECTION_ID,
            "display_name": "Disposable metadata discovery",
            "connection_type_id": review["parents"]["connection_type_id"],
            "declaring_plugin_id": "ai.branespace.integration.mcp",
            "connection_type_digest": review["parents"]["connection_type_declaration_digest"],
            "settings": {"endpoint": "https://resource.example/workspace"},
            "secret_refs": {},
        }
        with self.transactions.transaction():
            connection = SQLiteConnectionStore(self.database).create(**fields)
            event = self.events.append(
                event_type=CONNECTION_CREATED_EVENT_TYPE,
                source=CONNECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=connection_created_payload(
                    **fields,
                    origin=ConnectionOrigin("cli", "trusted_local_command"),
                ),
            )
        self.operation = OAuthAuthorizationOperation(
            operation_payload()
            | {
                "expected_connection_revision": event.sequence,
                "connection_binding_digest": connection_binding_digest(connection),
            }
        )
        review["parents"] |= {
            "connection_revision": event.sequence,
            "connection_binding_digest": connection_binding_digest(connection),
        }
        self.approval = OAuthMetadataDiscoveryApproval(review)
        self.calls = []
        self.fail_participant = None
        self.store = self.make_store(self.database, self.transactions)
        clock = patch(
            "branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies.time.time_ns",
            return_value=EPOCH * 1_000_000,
        )
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def make_store(self, database, transactions):
        def participant(name, *args):
            transactions.require_active_for_connection(args[-1], connection=database)
            self.calls.append(name)
            if self.fail_participant == name:
                raise RuntimeError("synthetic_participant_unavailable")

        return SQLiteAuthorizationCeremonyStore(
            database,
            transactions=transactions,
            require_parents_current=lambda *args: participant("parents", *args),
            require_presenter_decision=lambda *args: participant("presenter", *args),
            require_coordinator_start=lambda *args: participant("coordinator", *args),
        )

    def prepare(self, operation=None, approval=None):
        with self.transactions.transaction() as scope:
            return self.store.prepare(
                scope=scope,
                operation=operation or self.operation,
                approval=approval or self.approval,
            )

    def decide(self, successor="approved", expected=None):
        with self.transactions.transaction() as scope:
            return self.store.decide(
                scope=scope, expected=expected or self.approval, successor=successor
            )

    def consume(self, expected):
        with self.transactions.transaction() as scope:
            return self.store.consume(scope=scope, expected=expected)

    def test_reservation_lookup_uses_exact_subject_index_as_unrelated_history_grows(self):
        self.prepare()
        operation_id = self.operation.payload["operation_id"]
        expected = self.store._reservation(operation_id)

        def work():
            instructions = []
            self.database.set_progress_handler(lambda: instructions.append(1) or 0, 1)
            try:
                self.assertEqual(self.store._reservation(operation_id), expected)
            finally:
                self.database.set_progress_handler(None, 0)
            return len(instructions)

        before = work()
        with self.transactions.transaction():
            for _ in range(1000):
                self.events.append(
                    event_type="test.unrelated.ceremony.fact",
                    source=OPERATION_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload={"subject_id": str(uuid4())},
                )
        self.assertLessEqual(work(), before + 10)
        plan = self.database.execute(
            "EXPLAIN QUERY PLAN SELECT * FROM events WHERE oauth_ceremony_subject_id=? "
            "ORDER BY sequence LIMIT 1",
            (operation_id,),
        ).fetchall()
        self.assertTrue(any("oauth_ceremony_subject_idx" in row[3] for row in plan))

    def test_reservation_lookup_distinguishes_absence_from_malformed_first_witness(self):
        operation_id = self.operation.payload["operation_id"]
        self.assertIsNone(self.store._reservation(operation_id))
        with self.transactions.transaction():
            self.events.append(
                event_type="test.invalid.ceremony.reservation",
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload={"subject_id": operation_id},
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.store._reservation(operation_id)
        self.assertIsNone(self.store._reservation(str(uuid4())))

    def test_reservation_first_witness_requires_the_exact_envelope_and_identity(self):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
            operation_reservation,
        )

        self.prepare()
        operation_id = self.operation.payload["operation_id"]
        event = self.store._reservation(operation_id)
        for altered in (
            replace(event, source="test.foreign.source"),
            replace(event, actor_id="ai.branespace.core.connections"),
            replace(event, event_type=APPROVAL_TRANSITIONED_EVENT),
        ):
            with (
                self.subTest(envelope=altered.event_type, actor=altered.actor_id),
                self.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                operation_reservation(altered, operation_id)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            operation_reservation(event, str(uuid4()))

    def count(self):
        return self.database.execute(
            "SELECT count(*) FROM events WHERE source = ?", (OPERATION_EVENT_SOURCE,)
        ).fetchone()[0]

    def cancel(self, operation, diagnostic="cancelled"):
        with self.transactions.transaction() as scope:
            return self.store.cancel_before_exchange(
                scope=scope, expected_operation=operation, diagnostic_code=diagnostic
            )

    def assert_current_matches_history(self, history, current):
        for field in (
            "authorization_id",
            "lifecycle",
            "lease",
            "binding",
            "pointer",
            "binding_revision",
            "pointer_revision",
            "disconnect_requested",
        ):
            self.assertEqual(getattr(history, field), getattr(current, field), field)
        for field in (
            "operations",
            "approvals",
            "effects",
            "custody",
            "callbacks",
            "validations",
            "quarantines",
            "disconnects",
        ):
            for item in getattr(current, field):
                self.assertIn(item, getattr(history, field), field)
        self.assertEqual(
            current.initial_operation_id, history.operations[0].record.payload["operation_id"]
        )
        self.assertEqual(
            current.latest_operation_id, history.operations[-1].record.payload["operation_id"]
        )
        self.assertEqual(
            current.maximum_generation,
            max((item.record["generation"] for item in history.custody), default=0),
        )

    def test_current_reads_do_not_replay_history_or_cache_live_approval_expiry(self):
        self.prepare()
        with (
            self.transactions.transaction() as scope,
            self.store.coherent_reads(scope),
            patch.object(self.store, "_replay", wraps=self.store._replay) as replay,
        ):
            before = self.store.get_current(uid(2))
            self.assertEqual(self.store.get_current(uid(2)), before)
            self.assertEqual(replay.call_count, 0)
            approved = self.store.decide(scope=scope, expected=self.approval, successor="approved")
            self.assertEqual(self.store.get_current(uid(2)), approved)
            self.assertEqual(replay.call_count, 0)
            self.assert_current_matches_history(self.store.get_authorization(uid(2)), approved)
            self.assertEqual(replay.call_count, 1)
            self.clock.return_value = (EPOCH + 121_000) * 1_000_000
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.store.consume(scope=scope, expected=approved.approvals[0])
        self.assert_current_matches_history(self.store.get_authorization(uid(2)), approved)
        with (
            closing(connect_existing_database(self.path)) as other,
            SQLiteUnitOfWork(other).transaction(),
        ):
            SQLiteEventStore(other).append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="forged.actor",
                payload=operation_reserved_event(self.operation),
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.store.get_authorization(uid(2))

    def test_writer_uses_current_projection_and_rechecks_live_expiry(self):
        prepared = self.prepare()
        writer = SQLiteAuthorizationWriter(self.database)
        with patch.object(self.store, "_replay", wraps=self.store._replay) as replay:
            for _ in range(3):
                with writer.transaction(self.store):
                    self.assertEqual(self.store.get_current(uid(2)), prepared)
            self.assertEqual(replay.call_count, 0)
            with writer.transaction(self.store) as scope:
                approved = self.store.decide(
                    scope=scope, expected=self.approval, successor="approved"
                )
            self.assertEqual(replay.call_count, 0)
            with writer.transaction(self.store):
                self.assertEqual(self.store.get_current(uid(2)), approved)
            self.assertEqual(replay.call_count, 0)
            self.assert_current_matches_history(self.store.get_authorization(uid(2)), approved)
            self.assertEqual(replay.call_count, 1)
            self.clock.return_value = (EPOCH + 121_000) * 1_000_000
            with (
                self.assertRaises(AuthorizationCeremonyConflict),
                writer.transaction(self.store) as scope,
            ):
                self.store.consume(scope=scope, expected=approved.approvals[0])

    def test_writer_current_reads_reject_other_connection_graph_changes(self):
        self.prepare()
        writer = SQLiteAuthorizationWriter(self.database)
        with writer.transaction(self.store):
            self.store.get_current(uid(2))
        with closing(connect_existing_database(self.path)) as other:
            with (
                self.assertRaises(AuthorizationCeremonyConflict),
                writer.transaction(self.make_store(other, SQLiteUnitOfWork(other))),
            ):
                pass
            with SQLiteUnitOfWork(other).transaction():
                other.execute("DELETE FROM relation_adjacency")
        with self.assertRaises(AuthorizationCeremonyUnavailable), writer.transaction(self.store):
            self.store.get_current(uid(2))
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.store.get_authorization(uid(2))

    def test_writer_discards_uncommitted_current_state_after_rollback(self):
        prepared = self.prepare()
        writer = SQLiteAuthorizationWriter(self.database)
        with writer.transaction(self.store):
            self.assertEqual(self.store.get_current(uid(2)), prepared)
        with (
            self.assertRaisesRegex(RuntimeError, "fixture rollback"),
            writer.transaction(self.store) as scope,
        ):
            approved = self.store.decide(scope=scope, expected=self.approval, successor="approved")
            self.assertEqual(self.store.get_current(uid(2)), approved)
            self.assert_current_matches_history(self.store.get_authorization(uid(2)), approved)
            raise RuntimeError("fixture rollback")
        with writer.transaction(self.store):
            self.assertEqual(self.store.get_current(uid(2)), prepared)
            self.assert_current_matches_history(self.store.get_authorization(uid(2)), prepared)

    def test_restart_retains_prepared_approved_consumed_and_exact_predecessor(self):
        prepared = self.prepare()
        self.assertEqual(self.count(), 3)
        self.assertEqual((prepared.lifecycle.state, prepared.lifecycle.revision), ("absent", 0))
        self.assertEqual(prepared.lease.operation_id, uid(1))
        self.assertEqual(prepared.operations[0].state.stage, "discovery_approval")
        self.assertEqual(self.calls, ["parents"])
        approved = self.decide()
        self.assertEqual(self.count(), 4)
        with closing(connect_existing_database(self.path)) as reopened:
            store = self.make_store(reopened, SQLiteUnitOfWork(reopened))
            self.assertEqual(store.get_current(uid(2)), approved)
        consumed = self.consume(approved.approvals[0])
        self.assertEqual(self.count(), 7)
        self.assertEqual(
            (consumed.lifecycle.state, consumed.lifecycle.revision), ("authorizing", 1)
        )
        self.assertEqual(consumed.operations[0].state.stage, "discovering")
        self.assertEqual(consumed.approvals[0].payload["state"], "consumed")
        ended = self.cancel(consumed.operations[0])
        self.assertEqual(self.count(), 9)
        self.assertEqual((ended.lifecycle.state, ended.lifecycle.revision), ("absent", 2))
        self.assertIsNone(ended.lease.operation_id)
        self.assertEqual(ended.lease.generation, 1)

    def test_prepare_replay_is_historical_and_consumption_is_never_idempotent(self):
        self.prepare()
        approved = self.decide().approvals[0]
        current = self.consume(approved)
        calls = list(self.calls)
        self.assertEqual(self.prepare(), current)
        self.assertEqual(self.calls, calls)
        for old in (self.approval, approved, current.approvals[0]):
            with self.assertRaises(
                (AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)
            ):
                self.consume(old)
        self.assertEqual(self.count(), 7)

    def test_no_raw_boolean_skipped_or_unverified_decision_changes_durable_state(self):
        self.prepare()
        for expected in (
            True,
            self.approval,
            self.approval.transition(expected=self.approval, successor="approved"),
        ):
            with self.assertRaises(
                (AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)
            ):
                self.consume(expected)
        self.fail_participant = "presenter"
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.decide()
        self.assertEqual(self.count(), 3)
        self.fail_participant = None
        approved = self.decide().approvals[0]
        self.fail_participant = "coordinator"
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.consume(approved)
        self.assertEqual(self.count(), 4)
        self.assertEqual(self.store.get_authorization(uid(2)).approvals[0], approved)

    def test_single_writer_and_authorization_identity_cannot_be_stolen_on_expiry(self):
        self.prepare()
        self.clock.return_value = (EPOCH + 121_000) * 1_000_000
        for auth_id in (uid(2), uid(22)):
            operation = OAuthAuthorizationOperation(
                dict(
                    self.operation.payload,
                    operation_id=uid(21),
                    authorization_id=auth_id,
                    deadline_epoch_ms=EPOCH + 240_000,
                )
            )
            approval = OAuthMetadataDiscoveryApproval(
                dict(
                    self.approval.payload,
                    approval_id=uid(24),
                    operation_id=uid(21),
                    authorization_id=auth_id,
                    issued_at_epoch_ms=EPOCH + 121_000,
                    deadline_epoch_ms=EPOCH + 240_000,
                )
            )
            with self.assertRaises(
                (AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)
            ):
                self.prepare(operation, approval)
        self.assertEqual(self.store.get_authorization(uid(2)).lease.operation_id, uid(1))
        self.assertEqual(self.count(), 3)

    def test_explicit_expiry_releases_only_proven_pre_exchange_attempt(self):
        prepared = self.prepare()
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.cancel(prepared.operations[0], "expired")
        self.clock.return_value = (EPOCH + 120_000) * 1_000_000
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.decide()
        ended = self.cancel(prepared.operations[0], "expired")
        self.assertEqual(ended.approvals[0].payload["state"], "expired")
        self.assertIsNone(ended.lease.operation_id)
        self.assertEqual(self.count(), 5)

    def test_denial_and_new_attempt_do_not_reuse_an_emptied_writer_generation(self):
        self.prepare()
        denied = self.decide("denied")
        with self.assertRaises((AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)):
            self.consume(denied.approvals[0])
        ended = self.cancel(denied.operations[0], "denied")
        self.assertIsNone(ended.lease.operation_id)
        new_op = OAuthAuthorizationOperation(
            dict(self.operation.payload, operation_id=uid(21), lease_generation=2)
        )
        new_approval = OAuthMetadataDiscoveryApproval(
            dict(self.approval.payload, approval_id=uid(24), operation_id=uid(21))
        )
        next_attempt = self.prepare(new_op, new_approval)
        self.assertEqual(next_attempt.lease.generation, 2)
        self.assertEqual(len(next_attempt.operations), 2)
        self.assertEqual(self.prepare(), next_attempt)
        self.assertEqual(next_attempt.approvals[0].payload["state"], "denied")

    def test_parent_drift_fails_before_decision_or_consumption(self):
        self.prepare()
        self.fail_participant = "parents"
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.decide()
        self.fail_participant = None
        approved = self.decide().approvals[0]
        self.fail_participant = "parents"
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.consume(approved)
        self.assertEqual(self.count(), 4)

    def test_partial_consume_rolls_back_even_if_outer_writer_catches_error(self):
        self.prepare()
        approved = self.decide().approvals[0]
        original = self.store._events.append

        def fail_lifecycle(**kwargs):
            if kwargs["event_type"].endswith("lifecycle.transitioned"):
                raise RuntimeError("synthetic_lifecycle_write_failure")
            return original(**kwargs)

        with (
            self.transactions.transaction() as scope,
            patch.object(self.store._events, "append", side_effect=fail_lifecycle),
            self.assertRaises(AuthorizationCeremonyUnavailable),
        ):
            self.store.consume(scope=scope, expected=approved)
        self.assertEqual(self.count(), 4)
        self.assertEqual(self.store.get_authorization(uid(2)).approvals[0], approved)

        # A separately injected incomplete canonical prefix cannot be read as
        # a valid coordinator start or cleaned up by guessing what was omitted.
        with self.transactions.transaction():
            self.events.append(
                event_type=APPROVAL_TRANSITIONED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=approval_event(
                    approved,
                    approved.transition(expected=approved, successor="consumed"),
                ),
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.store.get_authorization(uid(2))

    def test_foreign_scope_cannot_mutate(self):
        with closing(connect_existing_database(self.path)) as other:
            transactions = SQLiteUnitOfWork(other)
            with transactions.transaction() as scope, self.assertRaises(TransactionScopeError):
                self.store.prepare(scope=scope, operation=self.operation, approval=self.approval)
        self.assertEqual(self.count(), 0)

    def test_deadline_crossed_during_presenter_validation_cannot_commit_approval(self):
        self.prepare()

        def late(*_args):
            self.clock.return_value = (EPOCH + 120_000) * 1_000_000

        with (
            patch.object(self.store, "_decision", side_effect=late),
            self.assertRaises(AuthorizationCeremonyConflict),
        ):
            self.decide()
        self.assertEqual(self.count(), 3)
        self.assertEqual(self.store.get_authorization(uid(2)).approvals[0], self.approval)

    def test_deadline_crossed_during_start_admission_cannot_consume_approval(self):
        self.prepare()
        approved = self.decide().approvals[0]

        def late(*_args):
            self.clock.return_value = (EPOCH + 120_000) * 1_000_000

        with (
            patch.object(self.store, "_start", side_effect=late),
            self.assertRaises(AuthorizationCeremonyConflict),
        ):
            self.consume(approved)
        self.assertEqual(self.count(), 4)
        self.assertEqual(self.store.get_authorization(uid(2)).approvals[0], approved)

    def test_connection_change_during_review_invalidates_its_exact_binding(self):
        self.prepare()
        parents = self.approval.payload["parents"]
        fields = {
            "connection_id": CONNECTION_ID,
            "display_name": "Changed disposable connection",
            "connection_type_id": parents["connection_type_id"],
            "declaring_plugin_id": "ai.branespace.integration.mcp",
            "connection_type_digest": parents["connection_type_declaration_digest"],
            "settings": {"endpoint": "https://other.example/workspace"},
            "secret_refs": {},
        }
        with self.transactions.transaction():
            SQLiteConnectionStore(self.database).update(**fields)
            self.events.append(
                event_type=CONNECTION_UPDATED_EVENT_TYPE,
                source=CONNECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=connection_updated_payload(
                    **fields,
                    origin=ConnectionOrigin("cli", "trusted_local_command"),
                ),
            )
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.decide()
        self.assertEqual(self.count(), 3)

    def test_rebuild_repairs_only_owned_graph_without_new_canonical_facts(self):
        before = self.prepare()
        relation_id = str(uuid5(UUID(uid(1)), OAUTH_OPERATION_RELATION))
        with self.transactions.transaction():
            self.database.execute(
                "DELETE FROM relation_adjacency WHERE relation_id = ?", (relation_id,)
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.store.get_authorization(uid(2))
        with self.transactions.transaction() as scope:
            self.assertEqual(self.store.rebuild(scope=scope, authorization_id=uid(2)), before)
        self.assertEqual(self.count(), 3)
        self.assert_current_matches_history(self.store.get_authorization(uid(2)), before)

    def test_unrelated_identity_is_not_overwritten_and_prepare_rolls_back(self):
        with self.transactions.transaction():
            SQLiteBraneStore(self.database).create_brane(
                brane_id=uid(4),
                brane_type="fixture.unrelated",
                source_event_id=self.events.list_events()[0].id,
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.prepare()
        self.assertEqual(self.count(), 0)
        self.assertEqual(
            SQLiteBraneStore(self.database).get_brane(uid(4)).brane_type, "fixture.unrelated"
        )

    def test_unknown_effect_fact_prevents_false_no_effect_cleanup(self):
        prepared = self.prepare()
        with self.transactions.transaction():
            self.events.append(
                event_type="kernel.connection_authorization.oauth.effect.traced",
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload={"authorization_id": uid(2), "operation_id": uid(1)},
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.cancel(prepared.operations[0])
        self.assertEqual(self.count(), 4)

    def test_malformed_full_intent_cannot_be_admitted_by_replay(self):
        self.prepare()
        replacement = OAuthAuthorizationOperation(
            dict(self.operation.payload, operation_id=uid(21), authorization_id=uid(22))
        )
        malformed = to_json_compatible(operation_reserved_event(replacement))
        malformed["operation_record"]["owner_digest"] = "sha256:" + "9" * 64
        with self.transactions.transaction():
            self.events.append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=malformed,
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.store.get_authorization(uid(22))

    def test_lost_commit_acknowledgement_retains_consumption_without_reentry(self):
        self.prepare()
        approved = self.decide().approvals[0]
        with closing(connect_existing_database(self.path)) as database:
            transactions = SQLiteUnitOfWork(database)
            store = self.make_store(database, transactions)
            writer = SQLiteAuthorizationWriter(database)
            with writer.transaction(store):
                self.assertEqual(store.get_authorization(uid(2)).approvals[0], approved)
            transaction = transactions.transaction

            @contextmanager
            def lost_acknowledgement():
                # Keep the real adapter's trustworthy write witness. Inject
                # only the caller's lost acknowledgement after durable COMMIT.
                with transaction() as scope:
                    yield scope
                raise TransactionCommitOutcomeUnknownError("synthetic commit acknowledgement lost")

            with (
                patch.object(transactions, "transaction", lost_acknowledgement),
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                writer.transaction(store) as scope,
            ):
                store.consume(scope=scope, expected=approved)
                self.assertEqual(
                    store.get_authorization(uid(2)).approvals[0].payload["state"], "consumed"
                )
            with (
                patch.object(store, "_replay", wraps=store._replay) as replay,
                writer.transaction(store),
            ):
                self.assertEqual(
                    store.get_authorization(uid(2)).approvals[0].payload["state"], "consumed"
                )
                self.assertEqual(replay.call_count, 1)
        current = self.store.get_authorization(uid(2))
        self.assertEqual(current.approvals[0].payload["state"], "consumed")
        self.assertEqual(current.lease.operation_id, uid(1))
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.consume(approved)
        self.assertEqual(self.count(), 7)


class CurrentCeremonyProjectionOwnerTests(unittest.TestCase):
    """Atomic current projection prefixes never escape or survive rollback."""

    @classmethod
    def setUpClass(cls):
        CeremonyJournalTests.setUpClass.__func__(cls)

    def setUp(self):
        self.f = CeremonyJournalTests()
        self.f.root, self.f.base = self.root, self.base
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_nested_projection_write_failure_restores_private_reducer_and_saved_state(self):
        prepared = self.f.prepare()
        owner = self.f.store._projection
        original = owner._write

        def fail_head(statement, parameters):
            if statement.startswith("UPDATE oauth_ceremony_heads"):
                raise RuntimeError("synthetic projection failure")
            return original(statement, parameters)

        with self.f.transactions.transaction() as scope, self.f.store._mutation(scope):
            self.assertEqual(self.f.store.get_current(uid(2)), prepared)
            with (
                patch.object(owner, "_write", side_effect=fail_head),
                self.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                self.f.store.decide(scope=scope, expected=self.f.approval, successor="approved")
            self.assertEqual(self.f.store.get_current(uid(2)), prepared)
            approved = self.f.store.decide(
                scope=scope, expected=self.f.approval, successor="approved"
            )
        self.assertEqual(self.f.store.get_current(uid(2)), approved)
        self.assertEqual(self.f.count(), 4)
        self.assertEqual(owner._entries, {})

    def test_incomplete_prefix_is_not_visible_through_another_owner(self):
        self.f.prepare()
        approved = self.f.decide()
        approval = approved.approvals[0]
        other = self.f.make_store(self.f.database, self.f.transactions)

        with self.f.transactions.transaction() as scope:
            try:
                with self.f.store._mutation(scope):
                    self.f.store._append(
                        APPROVAL_TRANSITIONED_EVENT,
                        approval_event(
                            approval, approval.transition(expected=approval, successor="consumed")
                        ),
                    )
                    with self.assertRaises(AuthorizationCeremonyUnavailable):
                        other.get_current(uid(2))
                    raise AuthorizationCeremonyConflict
            except AuthorizationCeremonyConflict:
                pass
            self.assertEqual(self.f.store.get_current(uid(2)), approved)
        self.assertEqual(self.f.count(), 4)

    def test_changed_projection_predecessor_cannot_be_overwritten(self):
        prepared = self.f.prepare()
        with (
            self.f.transactions.transaction() as scope,
            self.assertRaises(AuthorizationCeremonyConflict),
            self.f.store._mutation(scope),
        ):
            self.assertEqual(self.f.store.get_current(uid(2)), prepared)
            self.f.database.execute("UPDATE oauth_ceremony_heads SET complete=0")
            self.f.store._append(
                APPROVAL_TRANSITIONED_EVENT,
                approval_event(
                    self.f.approval,
                    self.f.approval.transition(expected=self.f.approval, successor="approved"),
                ),
            )
        self.assertEqual(self.f.store.get_current(uid(2)), prepared)
        self.assertEqual(self.f.count(), 3)
