from __future__ import annotations

import json
import multiprocessing
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
    _open_approved_sequential_response_construction_initial_challenge,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_persistence import (
    apply_verified_web_sequential_run_response_construction_challenge_decision_with_receipt,
)
from branespace.app.services.agents.runs.sequential.construction.local_http import (
    destination as destination_module,
)
from branespace.app.services.agents.runs.sequential.construction.local_http import (
    production as production_module,
)
from branespace.app.services.agents.runs.sequential.construction.local_http import (
    production_cleanup as production_cleanup_module,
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
from branespace.app.services.agents.runs.sequential.construction.session.failure_cleanup import (
    _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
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
from branespace.app.services.agents.runs.sequential.http.construction.ceremony import (
    _preflight_local_http_response_construction_start,
)
from branespace.app.services.agents.runs.sequential.http.construction.release_custody import (
    _SequentialHttpResponseConstructionStartReleaseCustody,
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
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.agents.runs.response_construction.http.test_approval_source import (
    _arranged_http_source,
    _later,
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
    def test_exact_postapproval_owner_publishes_one_request_thread_handoff(self) -> None:
        with _arranged_http_source() as arranged:
            approved, command_input = _approve_and_preflight(arranged)
            with _start_inputs(arranged, command_input=command_input) as started:
                executor, destination, live_lane = (
                    started.executor,
                    started.destination,
                    started.live_lane,
                )
                settle_control = production_module._settle_local_http_response_construction_control
                interrupted = False

                def interrupt_once(owner):
                    nonlocal interrupted
                    if not interrupted:
                        interrupted = True
                        return False
                    return settle_control(owner)

                with patch.object(
                    production_module,
                    "_settle_local_http_response_construction_control",
                    new=interrupt_once,
                ):
                    _start_executor(started, approved=approved, command_input=command_input)
                    self.assertEqual(executor._state, "settling")
                    internal_destination = executor._destination
                executor.close()

                handoff = _claim_sequential_http_response_construction_handoff(destination)
                _acknowledge_sequential_http_response_construction_handoff(
                    destination,
                    handoff=handoff,
                )
                transport = handoff.take()
                result = parse_agent_run_sequential_response_construction_command_result(
                    json.loads(transport.body)
                )

                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
                )
                self.assertEqual(transport.cache_control, "no-store")
                self.assertIsNotNone(live_lane.control)
                with self.assertRaises(RuntimeError):
                    handoff.take()
                executor.close()
                self.assertEqual(
                    started.lane._response_construction_release_state.terminal_evidence.record.state.value,
                    "completed",
                )
                self.assertEqual(executor._state, "closed")
                self.assertIsNone(executor._destination)
                self.assertEqual(internal_destination._state, "retired")
                self.assertIsNone(internal_destination._command_input)
                self.assertIsNone(internal_destination._release_custody)
                self.assertIsNone(internal_destination._response_producer)

    def test_operation_ack_return_loss_replays_without_a_second_terminal_attempt(self) -> None:
        with _arranged_http_source() as arranged:
            approved, command_input = _approve_and_preflight(arranged)
            with _start_inputs(arranged, command_input=command_input) as started:
                original = destination_module._LocalHttpSequentialResponseConstructionDestination._acknowledge_operation
                original_claim = (
                    _SequentialHttpResponseConstructionStartReleaseCustody.claim_release
                )
                interrupted = False
                terminal_attempts = 0

                def acknowledge(destination, *, source, operation):
                    nonlocal interrupted
                    original(destination, source=source, operation=operation)
                    if not interrupted:
                        interrupted = True
                        raise KeyboardInterrupt

                def claim_release(custody, *, now):
                    nonlocal terminal_attempts
                    terminal_attempts += 1
                    return original_claim(custody, now=now)

                with (
                    patch.object(
                        destination_module._LocalHttpSequentialResponseConstructionDestination,
                        "_acknowledge_operation",
                        new=acknowledge,
                    ),
                    patch.object(
                        _SequentialHttpResponseConstructionStartReleaseCustody,
                        "claim_release",
                        new=claim_release,
                    ),
                ):
                    started.executor.start(
                        approved=approved,
                        command_input=command_input,
                        release_custody=started.release_custody,
                        live_control=SequentialHttpLiveControlPublication(
                            _SequentialHttpLiveControlSlot(started.live_lane)
                        ),
                        response_producer=started.response_producer,
                    )
                started.executor.close()

                handoff = _claim_sequential_http_response_construction_handoff(started.destination)
                _acknowledge_sequential_http_response_construction_handoff(
                    started.destination,
                    handoff=handoff,
                )
                result = parse_agent_run_sequential_response_construction_command_result(
                    json.loads(handoff.take().body)
                )
                self.assertTrue(interrupted)
                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
                )
                self.assertEqual(terminal_attempts, 1)

    def test_precommit_failure_settles_abandon_before_one_failed_cas(self) -> None:
        with _arranged_http_source() as arranged:
            approved, command_input = _approve_and_preflight(arranged)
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
            approved, command_input = _approve_and_preflight(arranged)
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
            approved, command_input = _approve_and_preflight(arranged)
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
            approved, command_input = _approve_and_preflight(arranged)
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

    def test_pre_live_commit_marker_loss_uses_exact_cleanup_union(self) -> None:
        with _arranged_http_source() as arranged:
            approved, command_input = _approve_and_preflight(arranged)
            with _start_inputs(arranged, command_input=command_input) as started:
                mark = SequentialResponseConstructionSessionInitializationHandoff._mark_lifecycle_committed
                settle = production_cleanup_module._settle_sequential_response_construction_session_cleanup
                mark_attempts = 0
                cleanup_types: list[type] = []

                def interrupt_commit_marker(owner) -> None:
                    nonlocal mark_attempts
                    mark_attempts += 1
                    if mark_attempts == 1:
                        raise KeyboardInterrupt
                    mark(owner)

                def record_cleanup_type(custody) -> bool:
                    cleanup_types.append(type(custody))
                    return settle(custody)

                with (
                    patch.object(
                        SequentialResponseConstructionSessionInitializationHandoff,
                        "_mark_lifecycle_committed",
                        new=interrupt_commit_marker,
                    ),
                    patch.object(
                        production_cleanup_module,
                        "_settle_sequential_response_construction_session_cleanup",
                        new=record_cleanup_type,
                    ),
                ):
                    _start_executor(started, approved=approved, command_input=command_input)
                started.executor.close()
                result = _take_result(started)
                self.assertIn(
                    _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
                    cleanup_types,
                )
                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
                )
                self.assertTrue(result.lifecycle_present)
                self.assertFalse(
                    started.lane._response_construction_release_state.terminal_attempted
                )

    def test_cleanup_and_projection_ack_return_loss_replays_without_republication(self) -> None:
        with _arranged_http_source() as arranged:
            approved, command_input = _approve_and_preflight(arranged)
            with _start_inputs(arranged, command_input=command_input) as started:
                handoff_type = SequentialResponseConstructionSessionInitializationHandoff
                cleanup_ack = handoff_type.acknowledge_cleanup_required
                projection_ack = handoff_type.acknowledge_cleanup_terminal_projection
                publish = production_module._publish_local_http_session_terminal_outcome_unknown
                cleanup_ack_attempts = 0
                projection_ack_attempts = 0
                publication_attempts = 0

                def cleanup_ack_then_interrupt(owner, cleanup) -> None:
                    nonlocal cleanup_ack_attempts
                    cleanup_ack_attempts += 1
                    cleanup_ack(owner, cleanup)
                    if cleanup_ack_attempts == 1:
                        raise KeyboardInterrupt

                def projection_ack_then_interrupt(owner, result) -> None:
                    nonlocal projection_ack_attempts
                    projection_ack_attempts += 1
                    projection_ack(owner, result)
                    if projection_ack_attempts == 1:
                        raise KeyboardInterrupt

                def count_publication(**values):
                    nonlocal publication_attempts
                    publication_attempts += 1
                    return publish(**values)

                with (
                    patch.object(
                        session_module,
                        "_strict_session_initialization_readback",
                        side_effect=RuntimeError("injected postcommit readback failure"),
                    ),
                    patch.object(
                        SequentialResponseConstructionSessionInitializationHandoff,
                        "acknowledge_cleanup_required",
                        new=cleanup_ack_then_interrupt,
                    ),
                    patch.object(
                        SequentialResponseConstructionSessionInitializationHandoff,
                        "acknowledge_cleanup_terminal_projection",
                        new=projection_ack_then_interrupt,
                    ),
                    patch.object(
                        production_module,
                        "_publish_local_http_session_terminal_outcome_unknown",
                        new=count_publication,
                    ),
                ):
                    _start_executor(started, approved=approved, command_input=command_input)
                    self.assertEqual(started.executor._state, "settling")
                    started.executor.close()
                result = _take_result(started)
                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
                )
                self.assertTrue(result.lifecycle_present)
                self.assertEqual(cleanup_ack_attempts, 2)
                self.assertEqual(projection_ack_attempts, 2)
                self.assertEqual(publication_attempts, 1)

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


def _approve_and_preflight(arranged):
    source = arranged.source
    approved_destination = _open_approved_sequential_response_construction_initial_challenge()
    source._bind_for_verified_approval(approved_destination)
    approved = (
        apply_verified_web_sequential_run_response_construction_challenge_decision_with_receipt(
            app_home=arranged.fixture.app_home,
            storage_provider=sqlite_storage_provider(arranged.fixture.app_home),
            expected_history=None,
            expected=arranged.prepared.challenge,
            prepare_result=arranged.prepare_result,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
            transitioned_at=_later(arranged.prepared.challenge.payload["issued_at"], 1),
        ).challenge
    )
    source._deposit_approved(approved_destination, approved)
    source._publish_approved(approved_destination)
    command_input = _preflight_local_http_response_construction_start(
        source=source,
        destination=approved_destination,
        challenge_packet=arranged.prepare_result.challenge_packet,
        verified_authority_scope=approved.payload["authority_scope"],
        now=_later(approved.payload["approved_at"], 1),
    )
    return approved_destination, command_input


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
