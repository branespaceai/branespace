"""Selected-engine contracts for Memory turn persistence and result delivery."""

from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
    SequentialAgentRunTerminalIntegrityFence,
)
from branespace.app.services.agents.runs.sequential.memory.execution import observation_adapter
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
)
from branespace.app.services.memory.operation_invocations import recall_execution
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE as INTENT,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE as OUTCOME,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tools.memory_contracts.embedding_ownership import (
    EmbeddingOwnershipChecks,
)


class MemoryOwnershipContract(EmbeddingOwnershipChecks):
    def test_recall_revocation_during_inert_handle_preparation_blocks_provider(self):
        self._recall_entry_revocation("recall")

    def _recall_entry_revocation(self, role):
        custody, revoked = self.consume(), []
        prepare = recall_execution._prepare_memory_recall_profile_database_facet
        binding = self.prepared.binding.payload

        def prepare_then_revoke(**values):
            result = prepare(**values)
            with self.provider.session() as writer:
                changed = ScopedPermissionGrantService(
                    grants=writer.scoped_permissions,
                    events=writer.events,
                    transactions=writer,
                ).revoke(
                    caller_plugin_id=binding["agent_provider_plugin_id"],
                    capability_name=f"memory.{role}",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=f"memory.{role}.authority_scope.v1",
                    authority_scope_digest=binding[f"memory_{role}_authority_scope_digest"],
                    actor_id="fixture.admin",
                )
            self.assertTrue(changed.grant_found)
            self.assertFalse(changed.already_revoked)
            revoked.append(True)
            return result

        with patch.object(
            recall_execution, "_prepare_memory_recall_profile_database_facet", prepare_then_revoke
        ):
            turn = self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertIsNot(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertFalse(self.memory_log.exists())
        self.assertEqual(self.source.requests(), [])

    def test_turn_cancellation_before_terminal_writer_wins_without_replaying_effects(self):
        self._require_terminal_cancellation_wins(revoke_model=False)

    def test_turn_cancellation_precedes_revoked_model_at_terminal_writer(self):
        self._require_terminal_cancellation_wins(revoke_model=True)

    def _require_terminal_cancellation_wins(
        self,
        *,
        revoke_model,
        expected_state=AgentSessionTurnState.CANCELLED,
    ):
        custody = self.consume()
        writer, requested = RunStorage.terminal_commit_writer, []
        controls = []

        def ready(control):
            controls.append(control)
            self.assertFalse(control._currentness._turn_cancellation_requested())

        @contextmanager
        def cancel(owner):
            if not requested:
                self.sessions.cancel_turn(
                    session_id=self.turn.conversation_id,
                    turn_id=self.turn.turn_id,
                    command_origin="local.cli",
                    authority_scope=f"app_home:{self.home}",
                    idempotency_key=str(uuid4()),
                )
                requested.append(True)
                self.assertTrue(controls[0]._currentness._turn_cancellation_requested())
                if revoke_model:
                    binding = self.prepared.binding.payload
                    with self.reopen().session() as session:
                        revoked = ScopedPermissionGrantService(
                            grants=session.scoped_permissions,
                            events=session.events,
                            transactions=session,
                        ).revoke(
                            actor_id="fixture.admin",
                            caller_plugin_id=binding["agent_provider_plugin_id"],
                            capability_name="model.infer",
                            risk_class=RiskClass.HIGH,
                            authority_scope_schema_id=binding["model_authority_scope_schema_id"],
                            authority_scope_digest=binding["model_authority_scope_digest"],
                        )
                    self.assertTrue(revoked.grant_found)
                    self.assertFalse(revoked.already_revoked)
            with writer(owner) as phase:
                yield phase

        with (
            patch.object(RunStorage, "terminal_commit_writer", cancel),
            self._terminal_decisions() as decisions,
        ):
            turn = self.execute(custody, live_control_ready=ready)
        self.assertEqual(requested, [True])
        self.assertEqual(
            (decisions[0].state, decisions[0].reason_code),
            ("unavailable", "cancellation_requested"),
        )
        self.assertIs(turn.state, expected_state)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(
                reader.runtime.get_run(turn.run_id).state,
                RunState.CANCELLED
                if expected_state is AgentSessionTurnState.CANCELLED
                else RunState.RUNNING,
            )
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(len(moves), 2)
            self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
        return turn

    def test_run_terminal_receipt_mutation_rolls_back_without_replaying_effects(self):
        custody = self.consume()
        receipt, inserted = SequentialAgentRunTerminalIntegrityFence.require_terminal_readback, []

        def mutate(fence, **values):
            receipt(fence, **values)
            event = fence._events.append_in_current_transaction(
                scope=values["scope"],
                event_type="fixture.terminal_receipt_mutation",
                actor_id="fixture.admin",
                source="fixture",
                payload={},
            )
            inserted.append(event.id)

        with patch.object(
            SequentialAgentRunTerminalIntegrityFence, "require_terminal_readback", mutate
        ):
            turn = self.execute(custody)
        self.assertEqual(len(inserted), 1)
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.RUNNING)
            self.assertIsNone(reader.events.get_event(inserted[0]))

    def test_run_terminal_commit_ack_loss_withholds_publication_without_replay(self):
        custody = self.consume()
        writer, lost = RunStorage.terminal_commit_writer, []

        @contextmanager
        def lose_ack(owner):
            with writer(owner) as phase:
                yield phase
            lost.append(True)
            raise TransactionCommitOutcomeUnknownError(
                "synthetic terminal commit acknowledgement loss"
            )

        with patch.object(RunStorage, "terminal_commit_writer", lose_ack):
            turn = self.execute(custody)
        self.assertEqual(lost, [True])
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)
        self.assertEqual(self.observations, [])

    def test_observe_terminal_receipt_write_rolls_back_without_replaying_effect(self):
        custody = self.consume()
        write, sessions, attempted = RunStorage.write, [], []
        validate = observation_adapter._require_exact_observation_event

        @contextmanager
        def acquire(storage, operation):
            with write(storage, operation) as phase:
                sessions.append(phase.session)
                try:
                    yield phase
                finally:
                    sessions.pop()

        def mutate(actual, expected, **kwargs):
            validate(actual, expected, **kwargs)
            if kwargs["event_type"] == SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE:
                event = sessions[-1].events.append(
                    event_type="tests.receipt.unexpected_write",
                    actor_id=None,
                    source="tests.receipt",
                    payload={},
                )
                attempted.append(event.id)

        with (
            patch.object(RunStorage, "write", acquire),
            patch.object(observation_adapter, "_require_exact_observation_event", mutate),
        ):
            turn = self.execute(custody)
        self.assertEqual(len(attempted), 1)
        self.assertEqual(self.observations[0].observation_lane_state, "outcome_unknown")
        self.assertEqual(
            self.memory_log.read_text().splitlines(),
            ["recall provider call sentinel", "observe provider call sentinel"],
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.events.get_event(attempted[0]))
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=(OUTCOME,),
                    capability_name="memory.observe",
                ),
                (),
            )
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=(SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,),
                    run_id=turn.run_id,
                ),
                (),
            )

    def lose_observe_acknowledgement(self, event_type):
        custody = self.consume()
        write, lost = RunStorage.write, []
        operation = (
            "memory_observation_claim" if event_type == INTENT else "memory_observation_terminal"
        )

        @contextmanager
        def uncertain(storage, name):
            with write(storage, name) as phase:
                yield phase
                if name == operation:
                    (event,) = phase.session.events.list_events_by_type(
                        event_types=(event_type,),
                        capability_name="memory.observe",
                    )
                    lost.append(event.id)
            if name == operation:
                raise TransactionCommitOutcomeUnknownError("synthetic lost Memory receipt")

        with patch.object(RunStorage, "write", uncertain):
            turn = self.execute(custody)
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(lost), 1)
        self.assertEqual(self.observations[0].observation_lane_state, "outcome_unknown")
        self.assertEqual(
            self.memory_log.read_text().splitlines(),
            ["recall provider call sentinel"]
            + (["observe provider call sentinel"] if event_type == OUTCOME else []),
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNotNone(reader.events.get_event(lost[0]))
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)
            claims = reader.events.list_events_by_type(
                event_types=(SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,),
                run_id=turn.run_id,
            )
            terminals = reader.events.list_events_by_type(
                event_types=(SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,),
                run_id=turn.run_id,
            )
            self.assertEqual(len(claims), 1)
            self.assertEqual(len(terminals), int(event_type == OUTCOME))

    def test_lost_observe_intent_acknowledgement_never_dispatches_observe(self):
        self.lose_observe_acknowledgement(INTENT)

    def test_lost_observe_outcome_acknowledgement_preserves_uncertainty_without_retry(self):
        self.lose_observe_acknowledgement(OUTCOME)
