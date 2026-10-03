"""Canonical route receipts share ordinary conversation admission's writer fence."""

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from branespace.app.services.agents.sessions import AgentSessionBusy
from branespace.data_layer.sqlite.agents.routing.attempts import SQLiteRoutingAttemptStore
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_EVENT,
    ROUTING_ATTEMPT_SOURCE,
    RoutingAttempt,
    RoutingAttemptConflict,
    RoutingTarget,
)
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE, configured_service


class RoutingAttemptTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.service, self.preset_id, self.revision = configured_service(Path(temporary.name))
        self.session = self.service.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="create-routing-session",
        ).session
        self.connection = connect_database(database_path(self.service.app_home))
        self.addCleanup(self.connection.close)
        self.store = SQLiteRoutingAttemptStore(self.connection)
        self.uow = SQLiteUnitOfWork(self.connection)
        self.record = RoutingAttempt(
            attempt_id=str(uuid4()),
            session_id=self.session.session_id,
            router_profile_id="preset_" + "a" * 32,
            router_profile_revision="rev_" + "b" * 32,
            request_key_digest="sha256:" + "c" * 64,
            request_digest="sha256:" + "d" * 64,
            submitted_content_object_id=ObjectId.from_bytes(
                message_content_bytes_from_text_blocks(("task",))
            ).value,
        )
        self.target = RoutingTarget(
            "basic", "agent.run.composition_preset.model_only.v1", self.preset_id, self.revision
        )

    def reserve(self):
        with self.uow.transaction():
            self.record, created = self.store.reserve(self.record)
        self.assertTrue(created)
        return self.record

    def dispatch(self):
        self.reserve()
        with self.uow.transaction():
            self.record = self.store.advance(
                self.record, state="classifying", router_invocation_id=str(uuid4())
            )
            self.record = self.store.advance(
                self.record, state="selected", selected_target=self.target
            )
            self.record = self.store.advance(self.record, state="dispatching")
        return self.record

    def submit(self, **changes):
        values = dict(
            session_id=self.session.session_id,
            preset_id=self.preset_id,
            preset_revision=self.revision,
            model_id=None,
            text_blocks=("task",),
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key=self.record.target_idempotency_key,
        )
        values.update(changes)
        return self.service.submit_turn(**values)

    def test_original_key_reuses_exact_receipt_and_changed_input_conflicts(self):
        self.reserve()
        with self.uow.transaction():
            duplicate, created = self.store.reserve(replace(self.record, attempt_id=str(uuid4())))
            self.assertFalse(created)
            self.assertEqual(duplicate, self.record)
            with self.assertRaises(RoutingAttemptConflict):
                self.store.reserve(replace(self.record, request_digest="sha256:" + "f" * 64))

    def test_direct_turn_cannot_overtake_active_routing_and_cancel_releases_it(self):
        self.reserve()
        with self.assertRaises(AgentSessionBusy):
            self.submit(idempotency_key="ordinary-send")
        with self.uow.transaction():
            self.store.advance(
                self.record,
                state="cancelled",
                cancellation_requested=True,
                reason_code="operator_cancelled",
            )
        self.assertFalse(self.submit(idempotency_key="ordinary-send").duplicate)

    def test_target_acceptance_and_routing_link_commit_together(self):
        self.dispatch()
        submitted = self.submit(_routing_attempt_id=self.record.attempt_id)
        current = self.store.get(self.record.attempt_id)
        self.assertEqual(current.state, "submitted")
        self.assertEqual(current.turn_id, submitted.turn.turn_id)
        self.assertEqual(submitted.turn.selection.preset_id, self.preset_id)
        self.assertNotEqual(submitted.turn.selection.preset_id, self.record.router_profile_id)
        self.assertEqual(self.store.for_turn(submitted.turn.turn_id), current)
        duplicate = self.submit(_routing_attempt_id=self.record.attempt_id)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.turn_id, current.turn_id)
        self.assertEqual(self.store.get(self.record.attempt_id), current)

    def test_mismatched_family_or_input_cannot_claim_router_reservation(self):
        self.dispatch()
        with self.uow.transaction(), self.assertRaises(RoutingAttemptConflict):
            self.store.require_target(
                attempt_id=self.record.attempt_id,
                session_id=self.record.session_id,
                family="agent.run.composition_preset.sequential_function_tools_trusted_host.v1",
                preset_id=self.preset_id,
                preset_revision=self.revision,
                submitted_content_object_id=self.record.submitted_content_object_id,
                idempotency_key=self.record.target_idempotency_key,
            )
        with self.assertRaises(AgentSessionBusy):
            self.submit(_routing_attempt_id=self.record.attempt_id, text_blocks=("different",))

    def test_cancellation_wins_before_target_acceptance(self):
        self.dispatch()
        with self.uow.transaction():
            self.store.advance(
                self.record,
                state="cancelled",
                cancellation_requested=True,
                reason_code="operator_cancelled",
            )
        with self.assertRaises(AgentSessionBusy):
            self.submit(_routing_attempt_id=self.record.attempt_id)
        self.assertEqual(self.store.get(self.record.attempt_id).state, "cancelled")

    def test_rollback_cannot_leave_a_selected_decision_or_release_reservation(self):
        self.reserve()
        with self.assertRaises(RuntimeError), self.uow.transaction():
            current = self.store.advance(self.record, state="classifying")
            self.store.advance(current, state="selected", selected_target=self.target)
            raise RuntimeError("rollback")
        self.assertEqual(self.store.get(self.record.attempt_id), self.record)
        self.assertEqual(self.store.active_for_conversation(self.record.session_id), self.record)

    def test_extra_canonical_event_or_modified_projection_is_rejected(self):
        self.reserve()
        with self.uow.transaction():
            SQLiteEventStore(self.connection).append(
                event_type=ROUTING_ATTEMPT_EVENT,
                actor_id="local.node.operator",
                source=ROUTING_ATTEMPT_SOURCE,
                payload=self.record.payload(),
            )
        with self.assertRaises(RoutingAttemptConflict):
            self.store.get(self.record.attempt_id)

    def test_readback_survives_connection_restart_without_dispatch_authority(self):
        self.dispatch()
        with closing(connect_database(database_path(self.service.app_home))) as other:
            self.assertEqual(
                SQLiteRoutingAttemptStore(other).get(self.record.attempt_id), self.record
            )


if __name__ == "__main__":
    unittest.main()
