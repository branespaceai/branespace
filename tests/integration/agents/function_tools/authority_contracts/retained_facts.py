"""Retained currentness facts across changed grants, steering and transaction cleanup."""

from dataclasses import replace
from uuid import uuid4


class RetainedCurrentnessChecks:
    def retaining_facts_provider(self):
        provider = getattr(self.provider, "native", self.provider)
        if self.dialect == "postgresql":
            from branespace.data_layer.postgresql.database.connection import (
                PostgreSQLConnectionOwner,
            )
            from branespace.kernel.domain.substrate.storage import CoreStorageRevision

            revision = CoreStorageRevision(
                self.history.identity,
                1,
                "a" * 64,
                self.history.identity.bootstrap_digest,
            )
            owner = PostgreSQLConnectionOwner(
                provider.destination,
                expected_revision=revision,
                expected_history=self.history,
            )
            self.addCleanup(owner.close)
            provider = replace(provider, expected_revision=revision, connection_owner=owner)
        elif self.dialect == "mysql":
            from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

            owner = MySQLRuntimeConnections(
                provider.destination,
                expected_revision=provider.expected_revision,
            )
            self.addCleanup(owner.close)
            provider = replace(provider, resources=owner)
        provider = replace(provider, expected_history=self.history)
        if hasattr(self.provider, "native"):
            return replace(self.provider, native=provider)
        return provider

    def test_steering_inventory_preserves_unrelated_input_and_run_join_validation(self):
        from branespace.kernel.domain.agents.sessions.pending_inputs import (
            INPUT_EVENT,
            PendingInputConflict,
        )

        request = replace(self.request_facts(), read_steering_inputs=True)
        provider = self.retaining_facts_provider()
        self.assertEqual(provider.function_tool_currentness_facts(request).steering_inputs, ())
        with self.reopen().session() as writer, writer.transaction():
            writer.events.append(
                event_type=INPUT_EVENT,
                source="fixture.malformed",
                actor_id=None,
                payload={
                    "input_id": str(uuid4()),
                    "session_id": self.turn.conversation_id,
                    "mode": "queue",
                    "target_turn_id": None,
                },
            )
        # A target-only absence probe would incorrectly skip this corruption.
        with self.assertRaises(PendingInputConflict):
            provider.function_tool_currentness_facts(request)
        with self.reopen().session() as writer, writer.transaction():
            writer.events.append(
                event_type="kernel.conversation.turn.fixture_contradiction",
                source="fixture.malformed",
                actor_id=None,
                payload={"run_id": request.run_id, "turn_id": str(uuid4())},
            )
        # The pending-input Run join is deliberately broader than the known
        # function-tool lifecycle event set; it must still reject ambiguity.
        with self.assertRaisesRegex(PendingInputConflict, "conflicting personal turns"):
            provider.function_tool_currentness_facts(request)
