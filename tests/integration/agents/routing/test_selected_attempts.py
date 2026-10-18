"""Routing receipt lifecycle through supplied native transaction participants."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_EVENT,
    RoutingAttempt,
    RoutingAttemptConflict,
    RoutingTarget,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.agents.routing import test_selected_storage as native
from tests.integration.substrate.persistence.test_conversation_storage import (
    ConversationStorageContract,
)


class RoutingAttemptStorageContract:
    prepare_target = native.RoutingStorageContract.prepare_target
    create = ConversationStorageContract.create

    def initial(self, key="routing-conversation"):
        return RoutingAttempt(
            attempt_id=str(uuid4()),
            session_id=self.create(key).session.session_id,
            router_profile_id="preset_" + "a" * 32,
            router_profile_revision="rev_" + "b" * 32,
            request_key_digest="sha256:" + uuid4().hex * 2,
            request_digest="sha256:" + "c" * 64,
            submitted_content_object_id=ObjectId.from_bytes(b"task").value,
        )

    def reserve(self, record):
        with self.provider.session() as session, session.transaction() as scope:
            return session.routing_attempts.reserve(record, scope=scope)

    def test_lifecycle_and_all_lookup_interfaces_survive_reopen(self):
        initial = self.initial()
        record, created = self.reserve(initial)
        self.assertTrue(created)
        self.assertEqual(record, initial)
        target = RoutingTarget(
            "basic",
            "agent.run.composition_preset.model_only.v1",
            "preset_" + "d" * 32,
            "rev_" + "e" * 32,
        )
        with self.provider.session() as session, session.transaction() as scope:
            store = session.routing_attempts
            record = store.advance(record, state="classifying", scope=scope)
            record = store.advance(record, state="selected", selected_target=target, scope=scope)
            record = store.advance(record, state="dispatching", scope=scope)
            self.assertEqual(
                store.require_target(
                    attempt_id=record.attempt_id,
                    session_id=record.session_id,
                    family=target.family,
                    preset_id=target.preset_id,
                    preset_revision=target.preset_revision,
                    submitted_content_object_id=record.submitted_content_object_id,
                    idempotency_key=record.target_idempotency_key,
                    scope=scope,
                ),
                record,
            )
            event = session.events.append(
                event_type="test.turn", actor_id="local.node.operator", source="test", payload={}
            )
            turn_id = str(uuid4())
            session.branes.create_brane(
                brane_id=turn_id,
                brane_type="core.conversation.agent_turn.v1",
                source_event_id=event.id,
            )
            record = store.advance(record, state="submitted", turn_id=turn_id, scope=scope)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            store = session.routing_attempts
            self.assertEqual(store.get(record.attempt_id), record)
            self.assertEqual(store.by_request(record.request_key_digest), record)
            self.assertEqual(store.for_turn(turn_id), record)
            self.assertEqual(store.previous_submission(record.session_id), record)
            self.assertIsNone(store.active_for_conversation(record.session_id))
            self.assertEqual(store.pending(), ())

    def test_duplicate_is_exact_and_competing_reservations_publish_once(self):
        record = self.initial()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = tuple(
                pool.map(self.reserve, (record, replace(record, attempt_id=str(uuid4()))))
            )
        self.assertEqual(sum(created for _, created in results), 1)
        self.assertEqual(results[0][0], results[1][0])
        with self.assertRaises(RoutingAttemptConflict):
            self.reserve(replace(record, request_digest="sha256:" + "f" * 64))

    def test_writer_scope_and_participant_identity_are_required(self):
        record = self.initial()
        with self.provider.session() as owner, self.provider.session() as other:
            with owner.transaction() as scope:
                with self.assertRaises(TransactionScopeError):
                    other.routing_attempts.reserve(record, scope=scope)
                original = owner.routing_attempts
                owner.routing_attempts = other.routing_attempts
                with self.assertRaises(TransactionScopeError):
                    owner.require_participants(scope)
                owner.routing_attempts = original
            with self.assertRaises(TransactionScopeError):
                owner.routing_attempts.reserve(record, scope=scope)

    def test_rollback_keeps_reservation_and_rejects_stale_revision(self):
        record, _ = self.reserve(self.initial())
        with self.provider.session() as session:
            with self.assertRaises(LookupError), session.transaction() as scope:
                session.routing_attempts.advance(record, state="classifying", scope=scope)
                raise LookupError("injected")
            self.assertEqual(session.routing_attempts.get(record.attempt_id), record)
            with session.transaction() as scope:
                current = session.routing_attempts.advance(record, state="cancelled", scope=scope)
                with self.assertRaises(RoutingAttemptConflict):
                    session.routing_attempts.advance(record, state="classifying", scope=scope)
                self.assertEqual(session.routing_attempts.get(record.attempt_id), current)

    def test_missing_projection_cannot_hide_active_canonical_attempt(self):
        record, _ = self.reserve(self.initial())
        with self.provider.session() as session, session.transaction():
            session._connection.execute("DELETE FROM conversation_routing_attempts")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            for operation in (
                lambda: session.routing_attempts.get(record.attempt_id),
                lambda: session.routing_attempts.by_request(record.request_key_digest),
                lambda: session.routing_attempts.active_for_conversation(record.session_id),
                lambda: session.routing_attempts.pending(),
            ):
                with self.subTest(operation=operation), self.assertRaises(RoutingAttemptConflict):
                    operation()

    def test_private_routing_reads_and_recovery_reject_unowned_conversation(self):
        from branespace.app.services.agents.routing.storage import routing_session
        from branespace.app.services.agents.sessions.contracts.errors import AgentSessionNotFound
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )

        record, _ = self.reserve(self.initial())
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        execution = PersonalExecutionStorage(self.provider)
        with routing_session(execution, readonly=True) as (store, _):
            for operation in (
                lambda: store.get(record.attempt_id),
                lambda: store.by_request(record.request_key_digest),
                lambda: store.previous_submission(record.session_id),
                lambda: store.pending(),
            ):
                with self.subTest(operation=operation), self.assertRaises(AgentSessionNotFound):
                    operation()
        with self.assertRaises(AgentSessionNotFound), routing_session(execution) as (store, _):
            store.advance(record, state="failed", reason_code="routing_runtime_restarted")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.routing_attempts.get(record.attempt_id), record)

    def test_wrong_source_canonical_append_is_rejected(self):
        record, _ = self.reserve(self.initial())
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=ROUTING_ATTEMPT_EVENT,
                source="wrong.source",
                actor_id="local.node.operator",
                payload=record.advance(state="classifying").payload(),
            )
        with (
            self.provider.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(RoutingAttemptConflict),
        ):
            session.routing_attempts.get(record.attempt_id)


class SQLiteRoutingAttemptStorageTests(RoutingAttemptStorageContract, unittest.TestCase):
    setUp = native.SQLiteRoutingStorageTests.setUp
    reopen = native.SQLiteRoutingStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLRoutingAttemptStorageTests(RoutingAttemptStorageContract, unittest.TestCase):
    setUp = native.PostgreSQLRoutingStorageTests.setUp
    reopen = native.PostgreSQLRoutingStorageTests.reopen
    drop_namespace = native.PostgreSQLRoutingStorageTests.drop_namespace
