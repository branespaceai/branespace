"""The same managed queue facts and transactions on real SQLite and PostgreSQL."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.conversations.messages.message_graph import (
    prepare_text_blocks_content,
    record_message_graph_in_current_transaction,
)
from branespace.app.services.agents.runs.managed.turns import brane_registry, node_registry
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ARCHIVE_COMMAND,
)
from branespace.app.services.agents.sessions.lifecycle.private_deletions import (
    delete_owned_conversation_in_transaction,
    reconcile_owned_content_deletions_in_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.private_mutations import (
    mutate_owned_conversation_in_transaction,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sessions.managed_input_content import ManagedInputCommand
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    ManagedPendingInputCapture,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    MANAGED_INPUT_CONTENT_SCHEMA_ID,
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    turn_event_payload,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectNotFoundError
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.agents.runs.lifecycle import test_managed_turn_admission as turn_fixture


class ManagedQueueStorageContract:
    # Reuse real membership, private conversation and enrolled-node setup without
    # inheriting or rerunning the unrelated direct-turn admission test methods.
    setUp = turn_fixture.ManagedTurnAdmissionContract.setUp

    @contextmanager
    def transaction(self):
        with self.provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            yield session, scope

    def input_command(self, text="Synthetic queued input"):
        return ManagedInputCommand(self.preset.preset_id, self.preset.revision, (text,))

    def command_id(self, text="Synthetic queued input"):
        return ObjectId.from_bytes(canonical_json_bytes(self.input_command(text).payload())).value

    def publish_edit(self, session, scope, record):
        command = self.input_command("Edited queued input")
        return session.managed_input_content.publish(
            brane_id=record.input_id, command=command, scope=scope
        ).object_id.value

    def record(self, *, position=1):
        value = PendingInput(
            input_id=str(uuid4()),
            session_id=self.conversation,
            mode="queue",
            revision=1,
            state="pending",
            position=position,
            command_object_id=self.command_id(),
            request_digest="b" * 64,
        )
        capture = ManagedPendingInputCapture(
            value.input_id,
            value.session_id,
            self.authority,
            self.node.node_id,
            self.node.enrollment_event_id,
        )
        return value, capture

    def create(self, *, position=1):
        record, capture = self.record(position=position)
        with self.transaction() as (session, scope):
            return session.pending_inputs.create(
                record, capture, command=self.input_command(), scope=scope
            )

    def test_caught_publication_failure_leaves_no_input_content_or_capture(self):
        record, capture = self.record()
        with self.transaction() as (session, scope):
            before = session.events.list_events()
            publish = session.managed_input_content.publish

            def fail_after_publication(**arguments):
                publish(**arguments)
                raise RuntimeError("Synthetic after-publication failure")

            with (
                patch.object(session.managed_input_content, "publish", fail_after_publication),
                self.assertRaisesRegex(RuntimeError, "after-publication"),
            ):
                session.pending_inputs.create(
                    record, capture, command=self.input_command(), scope=scope
                )
            self.assertEqual(session.events.list_events(), before)
            self.assertIsNone(session.branes.get_brane(record.input_id))
            self.assertIsNone(
                session.pending_inputs.get(self.conversation, record.input_id, scope=scope)
            )
            self.assertIsNone(
                session._connection.execute(
                    "SELECT object_id FROM structured_content_objects"
                ).fetchone()
            )
        with self.transaction() as (session, scope):
            self.assertIsNone(
                session.pending_inputs.get(self.conversation, record.input_id, scope=scope)
            )

    def resume(self):
        with self.transaction() as (session, scope):
            store = session.pending_inputs
            return store.set_control(
                self.conversation,
                expected_revision=store.control(self.conversation, scope=scope).revision,
                paused=False,
                principal_scope=self.authority.principal_scope,
                scope=scope,
            )

    def head(self, session, scope, fact, control):
        return session.pending_inputs.require_head(
            self.conversation,
            fact.record.input_id,
            expected_revision=fact.record.revision,
            expected_control_revision=control.revision,
            node_id=self.node.node_id,
            enrollment_event_id=self.node.enrollment_event_id,
            scope=scope,
        )

    def execute(self, session, sqlite_statement, postgres_statement, parameters=()):
        session._connection.execute(
            postgres_statement if self.postgresql else sqlite_statement, parameters
        )

    def test_every_public_operation_rejects_missing_or_foreign_transaction(self):
        record, capture = self.record()
        with (
            self.provider.session() as session,
            replace(self.provider, connection_owner=None).session() as other,
            other.transactions.transaction() as foreign,
        ):
            other.require_active(foreign)
            for scope in (None, foreign):
                operations = (
                    lambda scope=scope: session.pending_inputs.inspect(
                        self.conversation, record.input_id, scope=scope
                    ),
                    lambda scope=scope: session.pending_inputs.list_active_inspections(
                        self.conversation, scope=scope
                    ),
                    lambda scope=scope: session.pending_inputs.get(
                        self.conversation, record.input_id, scope=scope
                    ),
                    lambda scope=scope: session.pending_inputs.list_active(
                        self.conversation, scope=scope
                    ),
                    lambda scope=scope: session.pending_inputs.control(
                        self.conversation, scope=scope
                    ),
                    lambda scope=scope: session.pending_inputs.get_capture(
                        self.conversation, record.input_id, scope=scope
                    ),
                    lambda scope=scope: session.pending_inputs.create(
                        record, capture, command=self.input_command(), scope=scope
                    ),
                    lambda scope=scope: session.pending_inputs.update(
                        record, previous=None, scope=scope
                    ),
                    lambda scope=scope: session.pending_inputs.set_control(
                        self.conversation,
                        expected_revision=0,
                        paused=False,
                        principal_scope=self.authority.principal_scope,
                        scope=scope,
                    ),
                    lambda scope=scope: session.pending_inputs.require_head(
                        self.conversation,
                        record.input_id,
                        expected_revision=1,
                        expected_control_revision=0,
                        node_id=self.node.node_id,
                        enrollment_event_id=self.node.enrollment_event_id,
                        scope=scope,
                    ),
                )
                for operation in operations:
                    with self.assertRaises(TransactionScopeError):
                        operation()

    def test_enqueue_restart_duplicate_and_conflict_preserve_one_canonical_origin(self):
        record, capture = self.record()
        with self.transaction() as (session, scope):
            first = session.pending_inputs.create(
                record, capture, command=self.input_command(), scope=scope
            )
            events = len(session.events.list_events())
            self.assertEqual(
                session.pending_inputs.create(
                    record, capture, command=self.input_command(), scope=scope
                ),
                first,
            )
            self.assertEqual(len(session.events.list_events()), events)
            with self.assertRaises(PendingInputConflict):
                session.pending_inputs.create(
                    replace(record, request_digest="c" * 64),
                    capture,
                    command=self.input_command(),
                    scope=scope,
                )
        with self.transaction() as (session, scope):
            self.assertEqual(
                session.pending_inputs.get(self.conversation, record.input_id, scope=scope), first
            )
            actual = session.pending_inputs.get_capture(
                self.conversation, record.input_id, scope=scope
            )
            self.assertEqual(actual.payload(), capture.payload())
            self.assertLess(first.event_sequence, actual.source_event_sequence)

    def test_uninitialized_queue_is_paused_and_head_rechecks_revisions_and_order(self):
        first, second = self.create(), self.create(position=2)
        with self.transaction() as (session, scope):
            paused = session.pending_inputs.control(self.conversation, scope=scope)
            self.assertTrue(paused.paused)
            with self.assertRaises(PendingInputConflict):
                self.head(session, scope, first, paused)
        control = self.resume()
        with self.transaction() as (session, scope):
            proof = self.head(session, scope, first, control)
            self.assertIs(proof.scope, scope)
            with self.assertRaises(PendingInputConflict):
                self.head(session, scope, second, control)
            edited = session.pending_inputs.update(
                first.record.advance(
                    command_object_id=self.publish_edit(session, scope, first.record)
                ),
                previous=first,
                scope=scope,
            )
            with self.assertRaises(PendingInputConflict):
                self.head(session, scope, first, control)
            self.assertEqual(self.head(session, scope, edited, control).input, edited)
            session.pending_inputs.set_control(
                self.conversation,
                expected_revision=control.revision,
                paused=True,
                principal_scope=self.authority.principal_scope,
                scope=scope,
            )
            with self.assertRaises(PendingInputConflict):
                self.head(session, scope, edited, control)

    def test_held_intent_blocks_another_pending_head_until_removed(self):
        first, second = self.create(), self.create(position=2)
        control = self.resume()
        with self.transaction() as (session, scope):
            held = session.pending_inputs.update(
                first.record.advance(state="held", reason="test_review"),
                previous=first,
                scope=scope,
            )
            with self.assertRaises(PendingInputConflict):
                self.head(session, scope, second, control)
            session.pending_inputs.update(
                held.record.advance(state="removed"), previous=held, scope=scope
            )
            self.assertEqual(self.head(session, scope, second, control).input, second)

    def test_rotation_keeps_enrollment_custody_but_revocation_denies_new_enqueue(self):
        first = self.create()
        with self.transaction() as (session, scope):
            rotated = node_registry(session).rotate(
                self.node.node_id,
                credential_id=str(uuid4()),
                verifier_digest="e" * 64,
                expected_revision=1,
                actor_id="local.node.operator",
                scope=scope,
            )
            self.assertEqual(
                session.pending_inputs.get(self.conversation, first.record.input_id, scope=scope),
                first,
            )
            node_registry(session).revoke(
                self.node.node_id,
                expected_revision=rotated.revision,
                actor_id="local.node.operator",
                scope=scope,
            )
            self.assertEqual(
                session.pending_inputs.get(self.conversation, first.record.input_id, scope=scope),
                first,
            )
            record, capture = self.record(position=2)
            with self.assertRaises(PendingInputConflict):
                session.pending_inputs.create(
                    record, capture, command=self.input_command(), scope=scope
                )

    def test_capture_rejects_another_conversation_or_enrollment(self):
        first = self.create()
        with self.transaction() as (session, scope):
            with self.assertRaises(PendingInputConflict):
                session.pending_inputs.get_capture(str(uuid4()), first.record.input_id, scope=scope)
            control = session.pending_inputs.set_control(
                self.conversation,
                expected_revision=0,
                paused=False,
                principal_scope=self.authority.principal_scope,
                scope=scope,
            )
            with self.assertRaises(PendingInputConflict):
                session.pending_inputs.require_head(
                    self.conversation,
                    first.record.input_id,
                    expected_revision=1,
                    expected_control_revision=control.revision,
                    node_id=self.node.node_id,
                    enrollment_event_id=str(uuid4()),
                    scope=scope,
                )

    def test_capacity_is_bounded_and_terminal_history_does_not_consume_slots(self):
        with self.transaction() as (session, scope):
            records = []
            for position in range(1, 17):
                record, capture = self.record(position=position)
                records.append(
                    session.pending_inputs.create(
                        record, capture, command=self.input_command(), scope=scope
                    )
                )
            extra, capture = self.record(position=17)
            with self.assertRaises(PendingInputConflict):
                session.pending_inputs.create(
                    extra, capture, command=self.input_command(), scope=scope
                )
            session.pending_inputs.update(
                records[0].record.advance(state="removed"), previous=records[0], scope=scope
            )
            session.pending_inputs.create(extra, capture, command=self.input_command(), scope=scope)
            self.assertEqual(
                len(session.pending_inputs.list_active(self.conversation, scope=scope)), 16
            )

    def test_mutated_missing_and_rolled_back_projections_fail_closed(self):
        first = self.create()
        with self.transaction() as (session, scope):
            current = session.pending_inputs.update(
                first.record.advance(
                    command_object_id=self.publish_edit(session, scope, first.record)
                ),
                previous=first,
                scope=scope,
            )
        cases = (
            (
                "UPDATE conversation_pending_inputs SET state = 'removed' WHERE input_id = ?",
                "UPDATE conversation_pending_inputs SET state = 'removed' WHERE input_id = %s",
                (first.record.input_id,),
            ),
            (
                "UPDATE conversation_pending_inputs SET command_object_id = ?, revision = 1, "
                "latest_event_id = ? WHERE input_id = ?",
                "UPDATE conversation_pending_inputs SET command_object_id = %s, revision = 1, "
                "latest_event_id = %s WHERE input_id = %s",
                (first.record.command_object_id, first.event_id, first.record.input_id),
            ),
            (
                "DELETE FROM managed_pending_input_origins WHERE input_id = ?",
                "DELETE FROM managed_pending_input_origins WHERE input_id = %s",
                (first.record.input_id,),
            ),
        )
        for sqlite_statement, postgres_statement, parameters in cases:
            with (
                self.subTest(mutation=sqlite_statement.split()[0]),
                self.assertRaises(PendingInputConflict),
                self.transaction() as (session, scope),
            ):
                self.execute(session, sqlite_statement, postgres_statement, parameters)
                session.pending_inputs.list_active(self.conversation, scope=scope)
        with self.transaction() as (session, scope):
            self.assertEqual(
                session.pending_inputs.get(self.conversation, first.record.input_id, scope=scope),
                current,
            )
        with self.assertRaises(PendingInputConflict), self.transaction() as (session, scope):
            self.execute(
                session,
                "DELETE FROM managed_pending_input_origins WHERE input_id = ?",
                "DELETE FROM managed_pending_input_origins WHERE input_id = %s",
                (first.record.input_id,),
            )
            self.execute(
                session,
                "DELETE FROM conversation_pending_inputs WHERE input_id = ?",
                "DELETE FROM conversation_pending_inputs WHERE input_id = %s",
                (first.record.input_id,),
            )
            session.pending_inputs.list_active(self.conversation, scope=scope)

    def test_deleted_control_never_resumes_a_paused_queue(self):
        self.create()
        self.resume()
        with self.transaction() as (session, scope):
            session.pending_inputs.set_control(
                self.conversation,
                expected_revision=1,
                paused=True,
                principal_scope=self.authority.principal_scope,
                scope=scope,
            )
        with self.assertRaises(PendingInputConflict), self.transaction() as (session, scope):
            self.execute(
                session,
                "DELETE FROM conversation_input_controls WHERE session_id = ?",
                "DELETE FROM conversation_input_controls WHERE session_id = %s",
                (self.conversation,),
            )
            session.pending_inputs.control(self.conversation, scope=scope)

    def test_outer_rollback_removes_input_capture_and_graph_together(self):
        record, capture = self.record()
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.transaction() as (session, scope),
        ):
            session.pending_inputs.create(
                record, capture, command=self.input_command(), scope=scope
            )
            raise RuntimeError("rollback")
        with self.transaction() as (session, scope):
            self.assertIsNone(
                session.pending_inputs.get(self.conversation, record.input_id, scope=scope)
            )
            self.assertIsNone(
                session.pending_inputs.get_capture(self.conversation, record.input_id, scope=scope)
            )
            self.assertIsNone(session.branes.get_brane(record.input_id))

    def test_native_intake_revalidates_head_and_preserves_direct_submission_exclusion(self):
        first = self.create()
        control = self.resume()
        with self.transaction() as (session, scope):
            with self.assertRaises(AgentSessionTurnValidationError):
                session.intake.require_direct_submission_available(
                    self.conversation, str(uuid4()), scope=scope
                )
            proof = self.head(session, scope, first, control)
            session.intake.require_pending_submission_available(proof, scope=scope)
            updated = session.pending_inputs.update(
                first.record.advance(
                    command_object_id=self.publish_edit(session, scope, first.record)
                ),
                previous=first,
                scope=scope,
            )
            with self.assertRaises(PendingInputConflict):
                session.intake.require_pending_submission_available(proof, scope=scope)
        with self.transaction() as (session, scope):
            with self.assertRaises(PendingInputConflict):
                session.intake.require_pending_submission_available(proof, scope=scope)
            session.pending_inputs.update(
                updated.record.advance(state="removed"), previous=updated, scope=scope
            )
            session.intake.require_direct_submission_available(
                self.conversation, str(uuid4()), scope=scope
            )

    def test_idle_queue_deletion_retains_then_cleans_every_input_object_revision(self):
        self._assert_queue_content_cleanup()

    def test_deletion_uses_canonical_content_when_historical_relations_are_corrupt(self):
        self._assert_queue_content_cleanup(corrupt_historical_relations=True)

    def _assert_queue_content_cleanup(self, *, corrupt_historical_relations=False):
        objects = LocalObjectStore(root=self.home / "objects")
        original = ObjectId(self.command_id())
        edited = ObjectId(self.command_id("Edited queued input"))
        record, capture = self.record()
        record = replace(record, command_object_id=original.value)
        owner = self.authority.principal_scope
        with self.transaction() as (session, scope):
            fact = session.pending_inputs.create(
                record, capture, command=self.input_command(), scope=scope
            )
            self.publish_edit(session, scope, fact.record)
            session.pending_inputs.update(
                fact.record.advance(command_object_id=edited.value), previous=fact, scope=scope
            )
            for object_id in (original, edited):
                session.structured_content.inspect_reference(
                    brane_id=record.input_id,
                    schema_id=MANAGED_INPUT_CONTENT_SCHEMA_ID,
                    object_id=object_id,
                )
            unrelated = objects.put(b"Synthetic content unrelated to this queue").object_id
            if corrupt_historical_relations:
                from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
                    input_relation_id,
                )
                from branespace.kernel.domain.substrate.branes import (
                    RelationParticipant,
                    RelationTargetType,
                )

                relation_id = input_relation_id(record.input_id, "content:1")
                self.execute(
                    session,
                    "DELETE FROM relation_participants WHERE relation_id = ?",
                    "DELETE FROM relation_participants WHERE relation_id = %s",
                    (relation_id,),
                )
                self.execute(
                    session,
                    "DELETE FROM relations WHERE id = ?",
                    "DELETE FROM relations WHERE id = %s",
                    (relation_id,),
                )
                session.relations.create_relation(
                    relation_id=str(uuid4()),
                    relation_type="core.conversation.pending_input.content",
                    source_event_id=fact.event_id,
                    participants=(
                        RelationParticipant("input", RelationTargetType.BRANE, record.input_id, 1),
                        RelationParticipant(
                            "content", RelationTargetType.OBJECT, unrelated.value, 2
                        ),
                    ),
                )
            self.assertEqual(
                session.deletions.terminal_turn_facts(self.conversation, scope=scope), ()
            )
            session.pending_inputs.set_control(
                self.conversation,
                expected_revision=0,
                paused=True,
                principal_scope=owner,
                scope=scope,
            )
            mutate_owned_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=owner,
                clock=lambda: turn_fixture.NOW,
                conversation_id=self.conversation,
                title=None,
                archived=True,
                command_name=AGENT_SESSION_ARCHIVE_COMMAND,
                event_type=AGENT_SESSION_ARCHIVED_EVENT_TYPE,
                authority_scope="queue-proof",
                idempotency_key=str(uuid4()),
                actor_id=owner.principal_id,
                origin="managed.http",
            )
            result = delete_owned_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=owner,
                clock=lambda: turn_fixture.NOW,
                conversation_id=self.conversation,
                authority_scope="queue-proof",
                idempotency_key=str(uuid4()),
                actor_id=owner.principal_id,
                origin="managed.http",
            )
            self.assertTrue(result.content_cleanup_pending)
            candidates = session.deletions.list_pending_content_deletions(
                session_id=self.conversation,
                principal_scope=owner,
            )
            self.assertEqual(
                {item.content_object_id for item in candidates}, {original.value, edited.value}
            )
            for table in (
                "managed_pending_input_origins",
                "conversation_pending_inputs",
                "conversation_input_controls",
            ):
                self.assertIsNone(session._connection.execute(f"SELECT * FROM {table}").fetchone())
        with self.transaction() as (session, scope):
            for object_id in (original, edited):
                with self.assertRaises(ObjectNotFoundError):
                    session.structured_content.inspect_reference(
                        brane_id=record.input_id,
                        schema_id=MANAGED_INPUT_CONTENT_SCHEMA_ID,
                        object_id=object_id,
                    )
            self.assertEqual(
                reconcile_owned_content_deletions_in_transaction(
                    session=session,
                    transaction_scope=scope,
                    principal_scope=owner,
                    conversation_id=self.conversation,
                    objects=objects,
                ),
                0,
            )
        self.assertFalse(objects.exists(ObjectId(original.value)))
        self.assertFalse(objects.exists(ObjectId(edited.value)))
        self.assertTrue(objects.exists(unrelated))

    def test_latest_canonical_turn_includes_active_and_terminal_outcomes(self):
        with self.transaction() as (session, scope):
            self.assertIsNone(session.turns.latest_for_conversation(self.conversation))
        accepted = turn_fixture.ManagedTurnAdmissionContract.accept(self)
        with self.transaction() as (session, scope):
            self.assertEqual(
                session.turns.latest_for_conversation(self.conversation), accepted.turn
            )
        for state in (
            AgentSessionTurnState.COMPLETED,
            AgentSessionTurnState.FAILED,
            AgentSessionTurnState.OUTCOME_UNKNOWN,
        ):
            with (
                self.subTest(state=state),
                self.assertRaisesRegex(RuntimeError, "restore running fixture"),
                self.transaction() as (session, scope),
            ):
                terminal = self._terminal_turn(session, scope, accepted, state)
                self.assertEqual(session.turns.latest_for_conversation(self.conversation), terminal)
                # Context evidence is not a lifecycle transition, even when newer.
                session.events.append(
                    event_type="kernel.conversation.turn.context_selected",
                    source="kernel.conversation.runtime",
                    actor_id=accepted.turn.selection.agent_provider_plugin_id,
                    payload={"turn_id": terminal.turn_id, "conversation_id": self.conversation},
                )
                self.assertEqual(session.turns.latest_for_conversation(self.conversation), terminal)
                raise RuntimeError("restore running fixture")

    def test_latest_turn_rejects_missing_repointed_and_stale_projection(self):
        accepted = turn_fixture.ManagedTurnAdmissionContract.accept(self)
        turn_id = accepted.turn.turn_id
        mutations = (
            (
                "UPDATE conversation_agent_turns SET state = 'cancellation_requested' WHERE turn_id = ?",
                "UPDATE conversation_agent_turns SET state = 'cancellation_requested' WHERE turn_id = %s",
                (turn_id,),
            ),
            (
                "UPDATE conversation_agent_turns SET latest_event_id = accepted_event_id, "
                "latest_event_sequence = accepted_event_sequence WHERE turn_id = ?",
                "UPDATE conversation_agent_turns SET latest_event_id = accepted_event_id, "
                "latest_event_sequence = accepted_event_sequence WHERE turn_id = %s",
                (turn_id,),
            ),
            (
                "UPDATE conversation_agent_turns SET accepted_event_id = latest_event_id, "
                "accepted_event_sequence = latest_event_sequence WHERE turn_id = ?",
                "UPDATE conversation_agent_turns SET accepted_event_id = latest_event_id, "
                "accepted_event_sequence = latest_event_sequence WHERE turn_id = %s",
                (turn_id,),
            ),
            (
                "UPDATE conversation_agent_turns SET revision = revision + 1 WHERE turn_id = ?",
                "UPDATE conversation_agent_turns SET revision = revision + 1 WHERE turn_id = %s",
                (turn_id,),
            ),
            (
                "DELETE FROM conversation_agent_turns WHERE turn_id = ?",
                "DELETE FROM conversation_agent_turns WHERE turn_id = %s",
                (turn_id,),
            ),
        )
        for sqlite_statement, postgres_statement, parameters in mutations:
            # The native cohort source guard rejects repointing acceptance at
            # the write itself; other corruptions still exercise the reader.
            error = (
                ConversationStorageError
                if self.postgresql and "accepted_event_id = latest_event_id" in postgres_statement
                else AgentSessionTurnValidationError
            )
            with (
                self.subTest(mutation=sqlite_statement),
                self.assertRaises(error),
                self.transaction() as (session, scope),
            ):
                self.execute(session, sqlite_statement, postgres_statement, parameters)
                session.turns.latest_for_conversation(self.conversation)

    def test_latest_turn_never_falls_back_past_newer_canonical_facts(self):
        accepted = turn_fixture.ManagedTurnAdmissionContract.accept(self)
        with (
            self.assertRaises(AgentSessionTurnValidationError),
            self.transaction() as (
                session,
                scope,
            ),
        ):
            event = session.events.get_event(accepted.turn.accepted_event_id)
            message = self._message(session, scope)
            session.events.append(
                event_type=event.event_type,
                source=event.source,
                actor_id=event.actor_id,
                payload={
                    **event.payload,
                    "turn_id": str(uuid4()),
                    "submitted_message_id": message.message_id,
                    "submitted_content_object_id": message.content_object_id,
                },
            )
            session.turns.latest_for_conversation(self.conversation)
        for changed in (
            {"conversation_id": str(uuid4())},
            {"previous_revision": True},
        ):
            with (
                self.subTest(changed=changed),
                self.assertRaises(AgentSessionTurnValidationError),
                self.transaction() as (session, scope),
            ):
                self._terminal_turn(session, scope, accepted, AgentSessionTurnState.FAILED, changed)
                session.turns.latest_for_conversation(self.conversation)

    def _message(self, session, scope):
        stored = prepare_text_blocks_content(("Synthetic fixture text",))
        return record_message_graph_in_current_transaction(
            registry=brane_registry(session),
            scope=scope,
            conversation_id=self.conversation,
            content=stored,
            content_store=session.structured_content,
            actor_id=self.registered.agent_provider_plugin_id,
        )

    def test_latest_turn_requires_the_canonically_selected_terminal_actor(self):
        accepted = turn_fixture.ManagedTurnAdmissionContract.accept(self)
        for actor in (self.authority.principal_scope.principal_id, "plugin.unrelated"):
            with (
                self.subTest(actor=actor),
                self.assertRaises(AgentSessionTurnValidationError),
                self.transaction() as (session, scope),
            ):
                self._terminal_turn(
                    session, scope, accepted, AgentSessionTurnState.FAILED, actor_id=actor
                )
                session.turns.latest_for_conversation(self.conversation)

    def _terminal_turn(self, session, scope, accepted, state, changed=None, *, actor_id=None):
        lifecycle = accepted.lifecycle
        message = (
            self._message(session, scope) if state is AgentSessionTurnState.COMPLETED else None
        )
        output = (
            {
                "output_message_id": message.message_id,
                "output_content_object_id": message.content_object_id,
            }
            if message is not None
            else {"output_message_id": None, "output_content_object_id": None}
        )
        event = session.events.append(
            event_type="kernel.conversation.turn." + state.value,
            source="kernel.conversation.runtime",
            actor_id=accepted.turn.selection.agent_provider_plugin_id
            if actor_id is None
            else actor_id,
            payload=turn_event_payload(
                {
                    "turn_id": accepted.turn.turn_id,
                    "conversation_id": self.conversation,
                    "previous_revision": accepted.turn.revision,
                    "agent_run_invocation_id": self.arguments["operation_id"],
                    "job_id": lifecycle.job_id,
                    "run_id": lifecycle.run_id,
                    "move_id": lifecycle.move_id,
                    **output,
                    **(changed or {}),
                }
            ),
        )
        return session.turns.mark_terminal(
            turn_id=accepted.turn.turn_id,
            expected_revision=accepted.turn.revision,
            state=state,
            event_id=event.id,
            event_sequence=event.sequence,
            reason_code="test_terminal",
            reason="Synthetic terminal fixture.",
            timestamp=turn_fixture.STAMP,
            agent_run_invocation_id=self.arguments["operation_id"],
            job_id=lifecycle.job_id,
            run_id=lifecycle.run_id,
            move_id=lifecycle.move_id,
            **output,
        )

    def test_review_cannot_acknowledge_running_or_unrelated_future_turn(self):
        accepted = turn_fixture.ManagedTurnAdmissionContract.accept(self)
        with self.transaction() as (session, scope):
            with self.assertRaises(PendingInputConflict):
                session.pending_inputs.set_control(
                    self.conversation,
                    expected_revision=0,
                    paused=False,
                    reviewed_turn_id=accepted.turn.turn_id,
                    principal_scope=self.authority.principal_scope,
                    scope=scope,
                )
            event = session.events.append(
                event_type="kernel.conversation.turn.failed",
                source="kernel.conversation.runtime",
                actor_id=accepted.turn.selection.agent_provider_plugin_id,
                payload=turn_event_payload(
                    dict(
                        turn_id=accepted.turn.turn_id,
                        conversation_id=self.conversation,
                        previous_revision=accepted.turn.revision,
                        agent_run_invocation_id=self.arguments["operation_id"],
                        job_id=accepted.lifecycle.job_id,
                        run_id=accepted.lifecycle.run_id,
                        move_id=accepted.lifecycle.move_id,
                    )
                ),
            )
            session.turns.mark_terminal(
                turn_id=accepted.turn.turn_id,
                expected_revision=accepted.turn.revision,
                state=AgentSessionTurnState.FAILED,
                event_id=event.id,
                event_sequence=event.sequence,
                reason_code="test_failed",
                reason="Synthetic owner fixture failed.",
                timestamp=turn_fixture.STAMP,
                agent_run_invocation_id=self.arguments["operation_id"],
                job_id=accepted.lifecycle.job_id,
                run_id=accepted.lifecycle.run_id,
                move_id=accepted.lifecycle.move_id,
            )
            control = session.pending_inputs.set_control(
                self.conversation,
                expected_revision=0,
                paused=False,
                reviewed_turn_id=accepted.turn.turn_id,
                principal_scope=self.authority.principal_scope,
                scope=scope,
            )
            self.assertEqual(control.reviewed_turn_id, accepted.turn.turn_id)
            with self.assertRaises(PendingInputConflict):
                session.pending_inputs.set_control(
                    self.conversation,
                    expected_revision=control.revision,
                    paused=False,
                    reviewed_turn_id=str(uuid4()),
                    principal_scope=self.authority.principal_scope,
                    scope=scope,
                )


class ManagedQueueInspectionContract:
    setUp = ManagedQueueStorageContract.setUp
    transaction = ManagedQueueStorageContract.transaction
    input_command = ManagedQueueStorageContract.input_command
    command_id = ManagedQueueStorageContract.command_id
    record = ManagedQueueStorageContract.record
    create = ManagedQueueStorageContract.create

    def test_inspection_preserves_exact_origin_order_mutations_and_scope(self):
        from branespace.kernel.ports.agents.pending_inputs import PendingInputInspection

        first = self.create(position=2)
        second = self.create(position=1)
        with self.transaction() as (session, scope):
            store = session.pending_inputs
            inspected = store.inspect(self.conversation, first.record.input_id, scope=scope)
            self.assertIs(type(inspected), PendingInputInspection)
            self.assertEqual(inspected.input, first)
            self.assertEqual(
                inspected.capture,
                store.get_capture(self.conversation, first.record.input_id, scope=scope),
            )
            collection = store.list_active_inspections(self.conversation, scope=scope)
            self.assertEqual(tuple(item.input for item in collection), (second, first))
            self.assertEqual(
                tuple(item.input for item in collection),
                store.list_active(self.conversation, scope=scope),
            )
            updated = store.update(first.record.advance(position=3), previous=first, scope=scope)
            fresh = store.inspect(self.conversation, first.record.input_id, scope=scope)
            self.assertEqual(fresh.input, updated)
            self.assertEqual(fresh.capture, inspected.capture)
            self.assertEqual(inspected.input, first)
            self.assertIsNone(store.inspect(self.conversation, str(uuid4()), scope=scope))
            with self.assertRaises(PendingInputConflict):
                PendingInputInspection(first, replace(inspected.capture, input_id=str(uuid4())))
            with (
                patch.object(store, "get_capture", return_value=None),
                self.assertRaises(PendingInputConflict),
            ):
                store.inspect(self.conversation, first.record.input_id, scope=scope)
        with self.provider.session() as session:
            for operation in (
                lambda: session.pending_inputs.inspect(
                    self.conversation, first.record.input_id, scope=scope
                ),
                lambda: session.pending_inputs.list_active_inspections(
                    self.conversation, scope=scope
                ),
            ):
                with self.assertRaises(TransactionScopeError):
                    operation()


class SQLiteManagedQueueInspectionTests(ManagedQueueInspectionContract, unittest.TestCase):
    prepare_storage = turn_fixture.SQLiteManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLManagedQueueInspectionTests(ManagedQueueInspectionContract, unittest.TestCase):
    prepare_storage = turn_fixture.PostgreSQLManagedTurnAdmissionTests.prepare_storage


class SQLiteManagedQueueStorageTests(ManagedQueueStorageContract, unittest.TestCase):
    postgresql = False
    prepare_storage = turn_fixture.SQLiteManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLManagedQueueStorageTests(ManagedQueueStorageContract, unittest.TestCase):
    postgresql = True
    prepare_storage = turn_fixture.PostgreSQLManagedTurnAdmissionTests.prepare_storage
