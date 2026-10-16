"""Canonical restore history separates queued intent without rewriting old work."""

import os
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

from branespace.app.services.agents.runs.managed.turns import node_registry
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
)
from branespace.app.services.governance.identity.managed import registry_for_session
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    ManagedPendingInputCapture,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.managed_identity import (
    ExternalIdentityKey,
    NodeAuthorityScope,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from tests.integration.substrate.restore.native import fixture
from tests.support.substrate.structured_content import create_managed_command


class PostgreSQLQueueCohortTests(fixture.PostgreSQLRestoreFixture):
    def setUp(self):
        if not os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"):
            self.skipTest("requires explicitly supplied disposable PostgreSQL")
        super().setUp()
        self.history = self.enroll()
        self.key = ExternalIdentityKey("work", "https://id.example.test", "queue-owner")
        with self.transaction() as (session, scope):
            membership = registry_for_session(session).provision(
                self.key,
                actor_id="local.node.operator",
                scope=scope,
            )
            self.principal = membership.principal_scope
            conversation, _ = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.principal,
                clock=lambda: datetime(2026, 10, 5, tzinfo=UTC),
                authority_scope="proof",
                idempotency_key=str(uuid4()),
            )
            self.conversation = conversation.conversation_id
            self.input_command = create_managed_command(session, scope)
        self.enroll_node()

    @contextmanager
    def transaction(self):
        with (
            self.provider(self.history).session() as session,
            session.transactions.transaction() as scope,
        ):
            session.require_participants(scope)
            yield session, scope

    def enroll_node(self):
        self.authority = NodeAuthorityScope(
            self.identity.store_id, self.history.history_id, "work", self.principal
        )
        with self.transaction() as (session, scope):
            if self.history.transition_sequence is not None:
                # The captain explicitly renews membership using existing owner
                # commands; a restored active projection grants no new authority.
                registry = registry_for_session(session)
                membership = session.managed_identities.get_binding(self.key)
                for state in ("revoked", "active"):
                    membership = registry.set_state(
                        self.key,
                        state=state,
                        expected_revision=membership.revision,
                        actor_id="local.node.operator",
                        scope=scope,
                    )
            self.node = node_registry(session).enroll(
                self.authority,
                credential_id=str(uuid4()),
                verifier_digest=uuid4().hex * 2,
                actor_id="local.node.operator",
                scope=scope,
            )

    def enqueue(self, position=1):
        record = PendingInput(
            str(uuid4()),
            self.conversation,
            "queue",
            1,
            "pending",
            position,
            ObjectId.from_bytes(canonical_json_bytes(self.input_command.payload())).value,
            "b" * 64,
        )
        capture = ManagedPendingInputCapture(
            record.input_id,
            self.conversation,
            self.authority,
            self.node.node_id,
            self.node.enrollment_event_id,
        )
        with self.transaction() as (session, scope):
            return session.pending_inputs.create(
                record, capture, command=self.input_command, scope=scope
            )

    def resume(self):
        with self.transaction() as (session, scope):
            store = session.pending_inputs
            return store.set_control(
                self.conversation,
                expected_revision=store.control(self.conversation, scope=scope).revision,
                paused=False,
                principal_scope=self.principal,
                scope=scope,
            )

    def restore_history(self):
        namespace = self.bound_namespace(self.history)
        departed = namespace.drain()
        transition = self.transition(self.history, departed)
        with (
            namespace.restoration(expected_history=self.history, departed=departed) as lease,
            lease.transaction() as (_session, scope),
        ):
            current = lease.publish_history(transition, scope=scope)
        self.history = current

    def test_historical_intent_stays_inspectable_but_cannot_block_or_resume_current_queue(self):
        old = self.enqueue()
        old_control = self.resume()
        self.restore_history()
        with self.transaction() as (session, scope):
            store = session.pending_inputs
            self.assertEqual(store.get(self.conversation, old.record.input_id, scope=scope), old)
            self.assertEqual(store.list_active(self.conversation, scope=scope), ())
            current = store.control(self.conversation, scope=scope)
            self.assertEqual(
                (current.revision, current.paused, current.history_id),
                (0, True, self.history.history_id),
            )
            self.assertNotEqual(current.history_id, old_control.history_id)
            session.intake.require_direct_submission_available(
                self.conversation, "new", scope=scope
            )
            with self.assertRaises(PendingInputConflict):
                store.update(
                    replace(old.record, revision=2, state="removed"), previous=old, scope=scope
                )
            with self.assertRaises(PendingInputConflict):
                store.require_head(
                    self.conversation,
                    old.record.input_id,
                    expected_revision=1,
                    expected_control_revision=old_control.revision,
                    node_id=self.node.node_id,
                    enrollment_event_id=self.node.enrollment_event_id,
                    scope=scope,
                )
        self.enroll_node()
        new = self.enqueue()
        control = self.resume()
        with self.transaction() as (session, scope):
            head = session.pending_inputs.require_head(
                self.conversation,
                new.record.input_id,
                expected_revision=1,
                expected_control_revision=control.revision,
                node_id=self.node.node_id,
                enrollment_event_id=self.node.enrollment_event_id,
                scope=scope,
            )
            self.assertEqual(head.control.history_id, self.history.history_id)
            session.intake.require_pending_submission_available(head, scope=scope)
            with self.assertRaises(AgentSessionTurnValidationError):
                session.intake.require_direct_submission_available(
                    self.conversation, "new", scope=scope
                )

    def test_prior_history_capacity_and_control_do_not_consume_current_capacity(self):
        for position in range(1, 17):
            self.enqueue(position)
        self.resume()
        self.restore_history()
        self.enroll_node()
        for position in range(1, 17):
            self.enqueue(position)
        with self.assertRaises(PendingInputConflict):
            self.enqueue(17)
        with self.transaction() as (session, scope):
            self.assertEqual(
                len(session.pending_inputs.list_active(self.conversation, scope=scope)), 16
            )
            self.assertTrue(session.pending_inputs.control(self.conversation, scope=scope).paused)

    def test_missing_historical_capture_is_not_hidden_by_current_history_filter(self):
        old = self.enqueue()
        self.restore_history()
        with self.transaction() as (session, scope):
            session._connection.execute(
                "DELETE FROM managed_pending_input_origins WHERE input_id = %s",
                (old.record.input_id,),
            )
        for operation in (
            lambda session, scope: session.pending_inputs.list_active(
                self.conversation, scope=scope
            ),
            lambda session, scope: session.intake.require_direct_submission_available(
                self.conversation, "new", scope=scope
            ),
        ):
            with self.transaction() as (session, scope), self.assertRaises(PendingInputConflict):
                operation(session, scope)

    def test_rollback_keeps_current_control_and_inputs_unchanged(self):
        self.enqueue()
        self.restore_history()
        self.enroll_node()
        new = self.enqueue()
        with (
            self.assertRaisesRegex(RuntimeError, "abort cohort"),
            self.transaction() as (session, scope),
        ):
            session.pending_inputs.set_control(
                self.conversation,
                expected_revision=0,
                paused=False,
                principal_scope=self.principal,
                scope=scope,
            )
            session.pending_inputs.update(
                replace(new.record, revision=2, position=2), previous=new, scope=scope
            )
            raise RuntimeError("abort cohort")
        with self.transaction() as (session, scope):
            self.assertEqual(
                session.pending_inputs.get(self.conversation, new.record.input_id, scope=scope), new
            )
            self.assertEqual(
                session.pending_inputs.control(self.conversation, scope=scope).revision, 0
            )
