from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential import (
    response_construction_local_http_execution as execution_module,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_local_http_production as production_module,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_production_launch_owner as launch_owner_module,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_http_production import (
    _open_production_sequential_http_response_construction_executor,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
)
from branespace.app.services.agent_runs.sequential.sqlite_http_command_metadata import (
    SQLiteSequentialHttpDurableMetadataAdapter,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
)
from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResultState,
)
from tests.integration.agents.runs.test_sequential_response_construction_http_approval_source import (
    _arranged_http_source,
)
from tests.integration.agents.runs.test_sequential_response_construction_local_http_production import (
    _approve_and_preflight,
    _start_executor,
    _start_inputs,
    _take_result,
)


class SequentialResponseConstructionLocalHttpProductionRecoveryTests(unittest.TestCase):
    def test_foreign_approved_custody_rejects_before_consumption(self) -> None:
        with (
            _arranged_http_source() as arranged_a,
            _arranged_http_source() as arranged_b,
        ):
            approved_a, input_a = _approve_and_preflight(arranged_a)
            approved_b, input_b = _approve_and_preflight(arranged_b)
            with _start_inputs(arranged_a, command_input=input_a) as started:
                with self.assertRaises(TypeError):
                    _start_executor(started, approved=approved_b, command_input=input_a)
                self.assertEqual(started.executor._state, "new")
                self.assertEqual(approved_b._state, "published")
                self.assertFalse(
                    started.lane._response_construction_release_state.terminal_attempted
                )
                _start_executor(started, approved=approved_a, command_input=input_a)
                started.executor.close()
                result = _take_result(started)
                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
                )
            self.assertFalse(
                approved_b._admits_local_http_start(
                    app_home=arranged_a.fixture.app_home,
                    command_input=input_a,
                )
            )
            self.assertTrue(
                approved_b._admits_local_http_start(
                    app_home=arranged_b.fixture.app_home,
                    command_input=input_b,
                )
            )
            arranged_b.source._complete_approval_abandon(approved_b)

    def test_executor_opener_drops_authority_inputs_from_error_traceback(self) -> None:
        canary = "PRIVATE_LOCAL_HTTP_EXECUTOR_PATH_CANARY"
        home = Path("/tmp") / canary
        gates = ComputerExecutionProcessGates()
        classifier = SQLiteSequentialHttpDurableMetadataAdapter(app_home=home)
        with self.assertRaises(TypeError) as captured:
            _open_production_sequential_http_response_construction_executor(
                app_home=home,
                verified_authority_scope=f"app_home:/different/{canary}",
                computer_process_gates=gates,
                metadata_classifier=classifier,
            )
        self.assertIsNone(captured.exception.__cause__)
        self.assertIsNone(captured.exception.__context__)
        traceback = captured.exception.__traceback__
        while traceback is not None:
            if traceback.tb_frame.f_globals.get("__name__", "").endswith(
                "response_construction_local_http_production"
            ):
                values = tuple(traceback.tb_frame.f_locals.values())
                self.assertNotIn(canary, repr(values))
                self.assertNotIn(home, values)
                self.assertNotIn(gates, values)
                self.assertNotIn(classifier, values)
            traceback = traceback.tb_next

    def test_initialized_ack_return_loss_replays_exact_live_adoption(self) -> None:
        with _arranged_http_source() as arranged:
            approved, command_input = _approve_and_preflight(arranged)
            with _start_inputs(arranged, command_input=command_input) as started:
                handoff_type = SequentialResponseConstructionSessionInitializationHandoff
                acknowledge = handoff_type.acknowledge_initialized
                attempts = 0

                def acknowledge_then_interrupt(owner, live) -> None:
                    nonlocal attempts
                    attempts += 1
                    acknowledge(owner, live)
                    if attempts == 1:
                        raise KeyboardInterrupt

                with patch.object(
                    handoff_type,
                    "acknowledge_initialized",
                    new=acknowledge_then_interrupt,
                ):
                    _start_executor(started, approved=approved, command_input=command_input)
                started.executor.close()
                result = _take_result(started)
                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
                )
                self.assertEqual(attempts, 1)
                self.assertIsNone(started.executor._session_handoff)
                self.assertFalse(started.executor._session_initialized_pending)

    def test_live_hook_open_failure_resumes_staged_foreground_construction(self) -> None:
        with _arranged_http_source() as arranged:
            approved, command_input = _approve_and_preflight(arranged)
            with _start_inputs(arranged, command_input=command_input) as started:
                opener = production_module._open_local_http_response_construction_live_control_hooks
                attempts = 0

                def interrupt_once(**values):
                    nonlocal attempts
                    attempts += 1
                    if attempts == 1:
                        raise KeyboardInterrupt
                    return opener(**values)

                with patch.object(
                    production_module,
                    "_open_local_http_response_construction_live_control_hooks",
                    new=interrupt_once,
                ):
                    _start_executor(started, approved=approved, command_input=command_input)
                    started.executor.close()
                result = _take_result(started)
                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
                )
                self.assertEqual(attempts, 2)
                self.assertEqual(started.executor._state, "closed")

    def test_post_adoption_interruption_reuses_exact_live_and_launch(self) -> None:
        with _arranged_http_source() as arranged:
            approved, command_input = _approve_and_preflight(arranged)
            with _start_inputs(arranged, command_input=command_input) as started:
                initialize = production_module._initialize_approved_sequential_response_construction_agent_session
                open_launch = launch_owner_module._open_sequential_response_construction_production_launch_owner
                execute = execution_module._execute_initialized_local_http_response_construction
                initialize_attempts = 0
                launch_attempts = 0
                transfers: list[tuple[object, object]] = []

                def count_initialize(**values):
                    nonlocal initialize_attempts
                    initialize_attempts += 1
                    return initialize(**values)

                def count_launch():
                    nonlocal launch_attempts
                    launch_attempts += 1
                    return open_launch()

                def interrupt_before_launch(owner) -> None:
                    transfers.append((owner._live, owner._launch))
                    if len(transfers) == 1:
                        self.assertIsNone(owner._session_handoff)
                        self.assertIsNone(owner._session_live_control)
                        raise KeyboardInterrupt
                    destination = owner._destination
                    live, launch = transfers[-1]
                    with self.assertRaises(RuntimeError):
                        destination._require_launch_for_execution(
                            source=owner,
                            live=object.__new__(type(live)),
                            launch=launch,
                        )
                    with self.assertRaises(RuntimeError):
                        destination._require_launch_for_execution(
                            source=owner,
                            live=live,
                            launch=object.__new__(type(launch)),
                        )
                    execute(owner)

                with (
                    patch.object(
                        production_module,
                        "_initialize_approved_sequential_response_construction_agent_session",
                        new=count_initialize,
                    ),
                    patch.object(
                        launch_owner_module,
                        "_open_sequential_response_construction_production_launch_owner",
                        new=count_launch,
                    ),
                    patch.object(
                        execution_module,
                        "_execute_initialized_local_http_response_construction",
                        new=interrupt_before_launch,
                    ),
                ):
                    _start_executor(started, approved=approved, command_input=command_input)
                    self.assertEqual(started.executor._state, "settling")
                    self.assertTrue(started.executor._session_initialized_pending)
                    started.executor.close()
                result = _take_result(started)
                self.assertIs(
                    result.state,
                    AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
                )
                self.assertEqual(initialize_attempts, 1)
                self.assertEqual(launch_attempts, 1)
                self.assertEqual(len(transfers), 2)
                self.assertIs(transfers[0][0], transfers[1][0])
                self.assertIs(transfers[0][1], transfers[1][1])


if __name__ == "__main__":
    unittest.main()
