"""Selected-engine contracts for Memory's owned event and observation writers."""

from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.memory.execution import observation_adapter
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
)
from branespace.app.services.memory.operation_authority import invocation_events
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE as INTENT,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE as OUTCOME,
)


class MemoryWriteOwnershipContract:
    def test_observe_writes_use_only_their_owning_transactions(self):
        custody = self.consume()
        append, read = invocation_events._append_and_confirm, RunStorage.read
        writes = []

        def own_event(**values):
            provider = values["storage_provider"]
            phase_session, acquisitions = type(provider).phase_session, []

            @contextmanager
            def acquire(selected, **options):
                acquisitions.append(options.get("readonly", False))
                with phase_session(selected, **options) as owner:
                    yield owner

            with (
                patch.object(type(provider), "phase_session", acquire),
                patch.object(type(provider), "preparation_reader",
                             side_effect=AssertionError("independent event confirmation")),
            ):
                event = append(**values)
            self.assertEqual(acquisitions, [False])
            writes.append(event.event_type)
            return event

        @contextmanager
        def owned_receipt(storage, operation):
            self.assertNotIn(operation, {
                "memory_observation_claim_readback", "memory_observation_effect_readback",
                "memory_observation_terminal_readback",
            })
            with read(storage, operation) as phase:
                yield phase

        with (
            patch.object(invocation_events, "_append_and_confirm", own_event),
            patch.object(RunStorage, "read", owned_receipt),
        ):
            self.assert_published(self.execute(custody))
        self.assertEqual(writes, [INTENT, OUTCOME])

    def test_memory_receipt_validator_write_rolls_back_before_observe(self):
        custody = self.consume()
        append = invocation_events._append_and_confirm
        validate = invocation_events._require_exact_event
        attempted = []

        def own_event(**values):
            provider = values["storage_provider"]
            phase_session, sessions = type(provider).phase_session, []

            @contextmanager
            def acquire(selected, **options):
                with phase_session(selected, **options) as owner:
                    sessions.append(owner._session)
                    try:
                        yield owner
                    finally:
                        sessions.pop()

            def mutate(*args, **kwargs):
                validate(*args, **kwargs)
                if kwargs["expected"] is not None:
                    event = sessions[-1].events.append(
                        event_type="tests.receipt.unexpected_write", actor_id=None,
                        source="tests.receipt", payload={},
                    )
                    attempted.append(event.id)

            with (
                patch.object(type(provider), "phase_session", acquire),
                patch.object(invocation_events, "_require_exact_event", mutate),
            ):
                return append(**values)

        with patch.object(invocation_events, "_append_and_confirm", own_event):
            turn = self.execute(custody)
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(len(attempted), 1)
        self.assertEqual(self.observations[0].observation_lane_state, "failed")
        self.assertEqual(self.memory_log.read_text().splitlines(), ["recall provider call sentinel"])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.events.get_event(attempted[0]))
            self.assertEqual(reader.events.list_events_by_type(
                event_types=(INTENT,), capability_name="memory.observe",
            ), ())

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
                    event_type="tests.receipt.unexpected_write", actor_id=None,
                    source="tests.receipt", payload={},
                )
                attempted.append(event.id)

        with (
            patch.object(RunStorage, "write", acquire),
            patch.object(observation_adapter, "_require_exact_observation_event", mutate),
        ):
            turn = self.execute(custody)
        self.assertEqual(len(attempted), 1)
        self.assertEqual(self.observations[0].observation_lane_state, "outcome_unknown")
        self.assertEqual(self.memory_log.read_text().splitlines(),
                         ["recall provider call sentinel", "observe provider call sentinel"])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.events.get_event(attempted[0]))
            self.assertEqual(reader.events.list_events_by_type(
                event_types=(SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,), run_id=turn.run_id,
            ), ())
