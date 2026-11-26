"""Real selected initial consent and computer fact owner; synthetic effect only."""

from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.contracts import (
    SequentialComputerCallbackPersistence,
    computer_move_metadata,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.facts import (
    KnownSequentialComputerEffect,
    SequentialComputerMoveFacts,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveEffect,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from tests.integration.agents.runs.sequential.storage.test_initialization import (
    SelectedInitializationContract,
)


class SelectedComputerOperationFixture:
    def arrange_operations(self):
        initial = SelectedInitializationContract()
        initial.home, initial.provider = self.home, self.storage
        initial.assertEqual, initial.assertTrue = self.assertEqual, self.assertTrue
        initial.enterContext = self.enterContext
        initial.arrange()
        result = initial.consume(initial.seal())
        self.assertEqual(result.state, "initialized", result.reason)
        self.claim = result.custody.claim_for_worker_launch()
        self.initial = initial
        self.run_storage = self.enterContext(
            closing(
                RunStorage(
                    self.storage,
                    self.claim._history,
                )
            )
        )
        self.operation_id = str(uuid4())
        bound = self.claim.binding.computer_binding
        # Outer callback/currentness and provider dispatch remain outside this
        # persistence proof. All durable parents come from actual initialization.
        identity = SimpleNamespace(
            **dict(self.claim.job.payload),
            job_id=self.claim.job.id,
            run_id=self.claim.run.id,
            computer_binding_digest=self.claim.binding.computer_binding_digest,
        )
        self.metadata = computer_move_metadata(
            identity=identity,
            binding=bound,
            delegation_revision_at_admission=self.claim.delegation.revision + 1,
            allowance_ordinal=1,
        )
        self.lock_id = bound["physical_resource_lock_id"]
        self.facts = SequentialComputerMoveFacts(
            identity=identity,
            persistence=SequentialComputerCallbackPersistence(storage=self.run_storage),
            preparation=SimpleNamespace(
                binding=bound,
                policy=initial.consent.policy,
                limits=initial.consent.limits,
                physical_resource_lock_id=self.lock_id,
            ),
            handoff=Mock(invoke=Mock(side_effect=AssertionError("No computer dispatch in proof"))),
            expected_delegation=self.claim.delegation,
            expected_callback_ordinal=1,
            approval_custody=None,
            operation_id=self.operation_id,
            operation_request_commitment="hmac-sha256:" + "c" * 64,
            expected_metadata=self.metadata,
            request=ComputerExecutionRequest.from_payload(
                {"schema_version": 1, "executable": "/bin/printf", "arguments": [], "cwd": "/tmp"},
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            ),
            timestamp_now=iter(("2026-08-01T12:01:00Z", "2026-08-01T12:02:00Z")).__next__,
            monotonic_now=lambda: 1,
        )

    def reserve_in(self, phase):
        scope = phase.scope
        runtime = phase.session.runtime_commands
        move = runtime.create_move_in_current_transaction(
            scope=scope,
            run_id=self.claim.run.id,
            move_type="agent.run.computer_execution.v1",
            payload=self.metadata,
            actor_id=self.claim.binding.payload["agent_provider_plugin_id"],
        )
        move = runtime.transition_move_in_current_transaction(
            scope=scope,
            move_id=move.id,
            state=MoveState.RUNNING,
            actor_id=self.claim.binding.payload["agent_provider_plugin_id"],
        )
        intent = self.facts.append_computer_execution_intent_in_current_transaction(
            scope=scope, storage_phase=phase, move=move, callback_ordinal=1
        )
        return move, intent

    def reserve(self):
        with self.run_storage.write("fixture.computer.intent") as phase:
            self.move, self.intent = self.reserve_in(phase)
            self.facts.require_computer_execution_intent_readback(
                move=self.move,
                evidence=self.intent,
                storage_phase=phase,
            )
        self.facts.acknowledge_intent_commit(move=self.move, intent=self.intent)
        self.effect = SequentialMoveEffect(
            terminal_state=MoveState.COMPLETED,
            value=KnownSequentialComputerEffect(
                move_id=self.move.id,
                callback_ordinal=1,
                intent_event_id=self.intent.intent_event_id,
                allowance_ordinal=1,
                response=ComputerExecutionResponse.from_payload(
                    {"schema_version": 1, "outcome": "launch_failed"},
                    contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
                ),
            ),
        )

    def settle_in(self, phase):
        scope = phase.scope
        terminal = self.facts.append_computer_execution_terminal_in_current_transaction(
            scope=scope, storage_phase=phase, move=self.move, intent=self.intent, effect=self.effect
        )
        phase.session.runtime_commands.transition_move_in_current_transaction(
            scope=scope,
            move_id=self.move.id,
            state=MoveState.COMPLETED,
            actor_id=self.claim.binding.payload["agent_provider_plugin_id"],
        )
        return terminal

    def settle(self):
        with self.run_storage.write("fixture.computer.settle") as phase:
            terminal = self.settle_in(phase)
            self.facts.require_computer_execution_terminal_readback(
                move=self.move,
                intent=self.intent,
                effect=self.effect,
                terminal=terminal,
                storage_phase=phase,
            )
        self.facts.acknowledge_terminal_commit(
            move=self.move, intent=self.intent, terminal=terminal
        )

    def operation(self):
        with self.run_storage.read("fixture.inspect.operation") as phase:
            return phase.session.sequential_computer_operations.get_operation(self.operation_id)

    def reservation(self):
        with self.run_storage.read("fixture.inspect.reservation") as phase:
            return phase.session.sequential_computer_operations.get_physical_resource_reservation(
                self.lock_id
            )

    def events(self):
        with self.run_storage.read("fixture.inspect.events") as phase:
            return phase.session.events.list_events()

    def moves(self):
        with self.run_storage.read("fixture.inspect.moves") as phase:
            return phase.session.runtime.list_moves_for_run(self.claim.run.id)

    def delegation(self):
        with self.run_storage.read("fixture.inspect.delegation") as phase:
            return phase.session.sequential_delegations.get(self.claim.delegation.delegation_id)

    def quarantine(self):
        with self.run_storage.read("fixture.inspect.quarantine") as phase:
            return phase.session.computer_quarantine.list_quarantining_physical_resource_lock_ids()
