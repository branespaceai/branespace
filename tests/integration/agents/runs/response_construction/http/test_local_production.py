from __future__ import annotations

import json
import multiprocessing
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.local_http import (
    production as production_module,
)
from branespace.app.services.agents.runs.sequential.construction.local_http.production import (
    ProductionSequentialHttpResponseConstructionExecutor,
    _open_production_sequential_http_response_construction_executor,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    failure_cleanup as session_failure_cleanup_module,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    initialization as session_module,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpResponseConstructionStartCommand,
)
from branespace.app.services.agents.runs.sequential.http.challenge.idempotency_gates import (
    _new_response_construction_start_preflight,
)
from branespace.app.services.agents.runs.sequential.http.challenge.live_control import (
    SequentialHttpLiveControlPublication,
    _SequentialHttpLiveControlSlot,
)
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.construction.transport_destination import (
    _acknowledge_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_lane_producer,
    _open_sequential_http_response_construction_response_destination,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResultState,
    parse_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.agents.runs.response_construction.http.test_approval_source import (
    _arranged_http_source,
    _published_http_approval,
)
from tests.integration.agents.runs.response_construction.http.test_release_custody import (
    _lane,
)
from tests.support.agents.storage_inspection.commands import (
    SQLiteSequentialHttpDurableMetadataAdapter,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class _LiveLane:
    def __init__(self) -> None:
        self.control = None

    def _live_control_published(self, control) -> None:
        if self.control is not None:
            raise AssertionError("live control was published twice")
        self.control = control


class SequentialResponseConstructionLocalHttpProductionTests(unittest.TestCase):
    def test_precommit_failure_settles_abandon_before_one_failed_cas(self) -> None:
        with _arranged_http_source() as arranged:
            approved, command_input = _published_http_approval(arranged)
            with _start_inputs(arranged, command_input=command_input) as started:
                settle = SequentialResponseConstructionSessionInitializationHandoff.settle_pre_lifecycle_abandon
                settle_attempts = 0

                def settle_then_interrupt(owner) -> bool:
                    nonlocal settle_attempts
                    settle_attempts += 1
                    settled = settle(owner)
                    if settle_attempts == 1:
                        raise KeyboardInterrupt
                    return settled

                with (
                    patch.object(
                        type(arranged.prepared.live_currentness),
                        "inspect_before_consumption",
                        side_effect=RuntimeError("injected precommit failure"),
                    ),
                    patch.object(
                        SequentialResponseConstructionSessionInitializationHandoff,
                        "settle_pre_lifecycle_abandon",
                        new=settle_then_interrupt,
                    ),
                ):
                    _start_executor(started, approved=approved, command_input=command_input)
                    self.assertEqual(started.executor._state, "settling")
                    started.executor.close()
                result = _take_result(started)
                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
                )
                self.assertFalse(result.lifecycle_present)
                self.assertIsNone(result.disclosure)
                evidence = started.lane._response_construction_release_state.terminal_evidence
                self.assertEqual(evidence.record.state.value, "failed")
                self.assertTrue(evidence.finalization_proven)
                self.assertEqual(settle_attempts, 2)
                self.assertEqual(arranged.source._state, "abandoned")
                self.assertEqual(approved._state, "abandoned")

    def test_commit_unknown_cleanup_stays_retained_until_readback_classifies(self) -> None:
        with _arranged_http_source() as arranged:
            approved, command_input = _published_http_approval(arranged)
            with _start_inputs(arranged, command_input=command_input) as started:
                with (
                    patch.object(
                        SequentialResponseConstructionSessionInitializationHandoff,
                        "_mark_lifecycle_committed",
                        side_effect=KeyboardInterrupt,
                    ),
                    patch.object(
                        session_failure_cleanup_module,
                        "_strict_session_initialization_readback",
                        side_effect=RuntimeError("injected unresolved commit readback"),
                    ),
                ):
                    _start_executor(started, approved=approved, command_input=command_input)
                    self.assertEqual(started.executor._state, "settling")
                    self.assertIsNotNone(started.executor._session_cleanup)
                    with self.assertRaises(RuntimeError):
                        started.executor.close()
                    self.assertFalse(
                        started.lane._response_construction_release_state.terminal_attempted
                    )
                    self.assertIsNone(
                        started.lane._response_construction_release_state.terminal_evidence
                    )
                    with self.assertRaises(RuntimeError):
                        _claim_sequential_http_response_construction_handoff(started.destination)
                started.executor.close()
                result = _take_result(started)
                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
                )
                self.assertTrue(result.lifecycle_present)

    def test_initial_outcome_unknown_reenters_only_the_retained_session_classifier(self) -> None:
        with _arranged_http_source() as arranged:
            approved, command_input = _published_http_approval(arranged)
            with _start_inputs(arranged, command_input=command_input) as started:
                initialize = production_module._initialize_approved_sequential_response_construction_agent_session
                handoffs: list[object] = []

                def record_initializer(*, approved, handoff):
                    handoffs.append(handoff)
                    return initialize(approved=approved, handoff=handoff)

                with (
                    patch.object(
                        production_module,
                        "_initialize_approved_sequential_response_construction_agent_session",
                        new=record_initializer,
                    ),
                    patch.object(
                        SQLiteConversationSession,
                        "transaction_utc_timestamp",
                        side_effect=TransactionOutcomeUnknownError(
                            "injected transaction uncertainty"
                        ),
                    ),
                ):
                    _start_executor(started, approved=approved, command_input=command_input)
                result = _take_result(started)
                self.assertGreaterEqual(len(handoffs), 2)
                self.assertEqual(len({id(handoff) for handoff in handoffs}), 1)
                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
                )
                self.assertFalse(result.lifecycle_present)
                evidence = started.lane._response_construction_release_state.terminal_evidence
                self.assertEqual(evidence.record.state.value, "failed")
                self.assertTrue(evidence.finalization_proven)

    def test_postcommit_cleanup_publishes_exact_lifecycle_metadata_without_cas(self) -> None:
        with _arranged_http_source() as arranged:
            approved, command_input = _published_http_approval(arranged)
            with _start_inputs(arranged, command_input=command_input) as started:
                with patch.object(
                    session_module,
                    "_strict_session_initialization_readback",
                    side_effect=RuntimeError("injected postcommit readback failure"),
                ):
                    _start_executor(started, approved=approved, command_input=command_input)
                started.executor.close()
                result = _take_result(started)
                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
                )
                self.assertTrue(result.lifecycle_present)
                self.assertEqual(result.challenge_id, command_input.challenge_id)
                self.assertEqual(result.invocation_id, command_input.invocation_id)
                self.assertIsNotNone(result.job_id)
                self.assertIsNotNone(result.run_id)
                self.assertIsNotNone(result.delegation_id)
                self.assertIsNone(result.disclosure)
                self.assertFalse(
                    started.lane._response_construction_release_state.terminal_attempted
                )
                self.assertIsNone(
                    started.lane._response_construction_release_state.terminal_evidence
                )

    @unittest.skipUnless(hasattr(multiprocessing, "get_context"), "fork unavailable")
    def test_executor_rejects_fork_child_before_parent_lock_or_close(self) -> None:
        try:
            context = multiprocessing.get_context("fork")
        except ValueError:
            self.skipTest("fork unavailable")
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            executor = _open_production_sequential_http_response_construction_executor(
                app_home=home,
                verified_authority_scope=f"app_home:{home}",
                computer_process_gates=ComputerExecutionProcessGates(),
                metadata_classifier=SQLiteSequentialHttpDurableMetadataAdapter(app_home=home),
            )
            parent, child = context.Pipe(duplex=False)
            process = context.Process(target=_child_close, args=(executor, child))
            process.start()
            self.assertEqual(parent.recv(), "rejected")
            process.join(timeout=5)
            self.assertEqual(process.exitcode, 0)
            executor.close()
            self.assertEqual(executor._state, "closed")


def _start_executor(started, *, approved, command_input) -> None:
    started.executor.start(
        approved=approved,
        command_input=command_input,
        release_custody=started.release_custody,
        live_control=SequentialHttpLiveControlPublication(
            _SequentialHttpLiveControlSlot(started.live_lane)
        ),
        response_producer=started.response_producer,
    )


def _take_result(started):
    handoff = _claim_sequential_http_response_construction_handoff(started.destination)
    _acknowledge_sequential_http_response_construction_handoff(
        started.destination,
        handoff=handoff,
    )
    return parse_agent_run_sequential_response_construction_command_result(
        json.loads(handoff.take().body)
    )


class _StartedInputs:
    def __init__(
        self,
        *,
        executor,
        release_custody,
        response_producer,
        destination,
        live_lane,
        lane,
    ) -> None:
        self.executor = executor
        self.release_custody = release_custody
        self.response_producer = response_producer
        self.destination = destination
        self.live_lane = live_lane
        self.lane = lane


@contextmanager
def _start_inputs(arranged, *, command_input) -> Iterator[_StartedInputs]:
    packet = arranged.prepare_result.challenge_packet
    key = "selected-v2-local-http-production"
    preflight = _new_response_construction_start_preflight(
        command=SequentialHttpResponseConstructionStartCommand(packet),
        idempotency_input=command_input,
        expected_idempotency_input=command_input,
        idempotency_key=key,
        verified_authority_scope=command_input.authority_scope,
    )
    idempotency = SequentialHttpIdempotencyCoordinator(
        storage_provider=sqlite_storage_provider(arranged.fixture.app_home)
    )
    reservation = idempotency.reserve_construction_start(
        value=command_input,
        idempotency_key=key,
        now=arranged.prepared.challenge.payload["issued_at"],
    )
    lane = _lane(packet)
    lane._register_response_construction_start_preflight(preflight)
    release_custody = lane._mint_response_construction_start_release_custody(
        preflight=preflight,
        reservation=reservation,
        idempotency_coordinator=idempotency,
    )
    destination = _open_sequential_http_response_construction_response_destination(
        command_input=command_input
    )
    response_producer = _claim_sequential_http_response_construction_lane_producer(destination)
    executor = _open_production_sequential_http_response_construction_executor(
        app_home=arranged.fixture.app_home,
        verified_authority_scope=command_input.authority_scope,
        computer_process_gates=arranged.fixture.computer_process_gates,
        metadata_classifier=SQLiteSequentialHttpDurableMetadataAdapter(
            app_home=arranged.fixture.app_home
        ),
    )
    yield _StartedInputs(
        executor=executor,
        release_custody=release_custody,
        response_producer=response_producer,
        destination=destination,
        live_lane=_LiveLane(),
        lane=lane,
    )


def _child_close(
    executor: ProductionSequentialHttpResponseConstructionExecutor,
    connection,
) -> None:
    try:
        executor.close()
    except RuntimeError:
        connection.send("rejected")
    else:
        connection.send("closed")
    finally:
        connection.close()


if __name__ == "__main__":
    unittest.main()
