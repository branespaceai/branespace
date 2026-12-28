"""Canonical route receipts share ordinary conversation admission's writer fence."""

import unittest
from contextlib import closing
from uuid import uuid4

from branespace.app.services.agents.sessions import AgentSessionBusy
from branespace.data_layer.sqlite.agents.routing.attempts import SQLiteRoutingAttemptStore
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.routing.attempts import (
    RoutingAttempt,
    RoutingTarget,
)
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE, managed_session_service


class RoutingAttemptTests(unittest.TestCase):
    def setUp(self):
        self.service, self.preset_id, self.revision = self.enterContext(managed_session_service())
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

    def test_readback_survives_connection_restart_without_dispatch_authority(self):
        self.dispatch()
        with closing(connect_database(database_path(self.service.app_home))) as other:
            self.assertEqual(
                SQLiteRoutingAttemptStore(other).get(self.record.attempt_id), self.record
            )


if __name__ == "__main__":
    unittest.main()
