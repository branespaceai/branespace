from __future__ import annotations

import io
import os
import signal
import time
import unittest
from unittest.mock import patch

from branespace.app.cli.sequential.sequential_agent_run_runtime import (
    _SequentialRunLiveSigintControl,
)
from branespace.app.cli.sequential.sequential_response_construction_output import (
    LocalCliSequentialResponseConstructionOutput,
)
from branespace.app.cli.sequential.sequential_response_construction_runtime import (
    _canonical_source_roots,
    _complete_construction_output,
    _emit_projected_result,
    _settle_control,
    _validated_prepare_request,
)
from branespace.app.cli.sequential.sequential_response_construction_sink import (
    LocalCliSequentialResponseConstructionCompletion,
    LocalCliSequentialResponseConstructionCompletionState,
)
from branespace.app.cli.sequential.sequential_response_construction_terminal import (
    _best_effort_close,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    _open_sequential_agent_foreground_execution_owner,
    create_sequential_agent_run_live_cancellation,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
    AgentRunSequentialPublicResponseDisclosure,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    canonical_agent_run_sequential_response_construction_command_result_bytes,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialObservationLaneState,
)


class _AttemptStream(io.BytesIO):
    def __init__(self, *, mode: str = "full") -> None:
        super().__init__()
        self.mode = mode
        self.write_calls = 0
        self.flush_calls = 0

    def write(self, value: bytes) -> int:
        self.write_calls += 1
        if self.mode == "unknown":
            raise BaseException("PRIVATE_OUTPUT_CANARY")
        if self.mode == "short":
            return super().write(value[:1])
        return super().write(value)

    def flush(self) -> None:
        self.flush_calls += 1
        super().flush()


class SequentialResponseConstructionCliRuntimeTerminalTests(unittest.TestCase):
    def test_armed_prelaunch_sigint_closes_without_cancellation_effect_or_handler_leak(
        self,
    ) -> None:
        previous_handler = signal.getsignal(signal.SIGINT)
        control = _SequentialRunLiveSigintControl()
        live_cancellation = create_sequential_agent_run_live_cancellation()
        cancellation_slot = live_cancellation._claim_for_invocation()
        foreground = _open_sequential_agent_foreground_execution_owner(
            cancellation_slot=cancellation_slot,
        )
        settled = False
        try:
            control.start()
            control.bind_live_cancellation(live_cancellation)
            interrupt_event = live_cancellation.interrupt_event_for_owner()
            os.kill(os.getpid(), signal.SIGINT)
            deadline = time.monotonic() + 1.0
            while not interrupt_event.is_set() and time.monotonic() < deadline:
                time.sleep(0.001)
            self.assertTrue(interrupt_event.is_set())

            foreground._close_before_response_construction_run()
            self.assertFalse(control.settle())
            settled = True

            self.assertEqual(cancellation_slot._state, "closed")
            self.assertIsNone(cancellation_slot._control)
            self.assertEqual(cancellation_slot._interrupt_resolution.state, "unavailable")
            self.assertIs(signal.getsignal(signal.SIGINT), previous_handler)
        finally:
            if not settled:
                foreground._close_before_response_construction_run()
                control.settle()

    def test_sticky_live_control_failure_is_observed_once_without_retry_loop(self) -> None:
        class StickyFailure:
            calls = 0

            def settle(self) -> bool:
                self.calls += 1
                return True

        control = StickyFailure()

        self.assertTrue(_settle_control(control))
        self.assertEqual(control.calls, 1)

    def test_projected_non_success_makes_one_exact_output_attempt(self) -> None:
        result = _projected_result(
            AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE
        )
        stream = _AttemptStream()
        diagnostic = io.StringIO()

        exit_code = _emit_projected_result(
            result=result,
            output=LocalCliSequentialResponseConstructionOutput(stream),
            diagnostic_stream=diagnostic,
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(
            stream.getvalue(),
            canonical_agent_run_sequential_response_construction_command_result_bytes(result)
            + b"\n",
        )
        self.assertEqual((stream.write_calls, stream.flush_calls), (1, 1))
        self.assertEqual(diagnostic.getvalue(), "")

    def test_projected_outcome_unknown_uses_exact_semantic_diagnostic(self) -> None:
        stream = _AttemptStream()
        diagnostic = io.StringIO()

        exit_code = _emit_projected_result(
            result=_projected_result(
                AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
            ),
            output=LocalCliSequentialResponseConstructionOutput(stream),
            diagnostic_stream=diagnostic,
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual((stream.write_calls, stream.flush_calls), (1, 1))
        self.assertEqual(
            diagnostic.getvalue(),
            "Sequential agent response disclosure outcome is unknown.\n",
        )

    def test_projected_withheld_makes_one_content_free_handoff_and_diagnostic(self) -> None:
        result = _withheld_result()
        stream = _AttemptStream()
        diagnostic = io.StringIO()

        exit_code = _emit_projected_result(
            result=result,
            output=LocalCliSequentialResponseConstructionOutput(stream),
            diagnostic_stream=diagnostic,
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(
            stream.getvalue(),
            canonical_agent_run_sequential_response_construction_command_result_bytes(result)
            + b"\n",
        )
        self.assertEqual((stream.write_calls, stream.flush_calls), (1, 1))
        self.assertEqual(
            diagnostic.getvalue(),
            "Sequential agent response disclosure was withheld.\n",
        )

    def test_short_or_unknown_output_never_attempts_a_replacement(self) -> None:
        for mode, expected_flushes in (("short", 1), ("unknown", 0)):
            with self.subTest(mode=mode):
                stream = _AttemptStream(mode=mode)
                diagnostic = io.StringIO()

                exit_code = _emit_projected_result(
                    result=_projected_result(
                        AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE
                    ),
                    output=LocalCliSequentialResponseConstructionOutput(stream),
                    diagnostic_stream=diagnostic,
                )

                self.assertEqual(exit_code, 1)
                self.assertEqual((stream.write_calls, stream.flush_calls), (1, expected_flushes))
                self.assertEqual(
                    diagnostic.getvalue(),
                    "Sequential agent response disclosure failed.\n",
                )
                self.assertNotIn(b"PRIVATE_OUTPUT_CANARY", stream.getvalue())

    def test_thrown_handoff_is_content_free_and_never_retried(self) -> None:
        stream = _AttemptStream()
        output = LocalCliSequentialResponseConstructionOutput(stream)
        diagnostic = io.StringIO()

        with patch.object(
            LocalCliSequentialResponseConstructionOutput,
            "handoff",
            side_effect=BaseException("PRIVATE_HANDOFF_CANARY"),
        ) as handoff:
            exit_code = _emit_projected_result(
                result=_projected_result(
                    AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE
                ),
                output=output,
                diagnostic_stream=diagnostic,
            )

        self.assertEqual(exit_code, 1)
        handoff.assert_called_once()
        self.assertEqual((stream.write_calls, stream.flush_calls, stream.getvalue()), (0, 0, b""))
        self.assertEqual(
            diagnostic.getvalue(),
            "Sequential agent response disclosure failed.\n",
        )
        self.assertNotIn("PRIVATE_HANDOFF_CANARY", diagnostic.getvalue())

    def test_operation_completion_matrix_never_writes_a_replacement(self) -> None:
        cases = (
            (LocalCliSequentialResponseConstructionCompletionState.RELEASED, 0, ""),
            (
                LocalCliSequentialResponseConstructionCompletionState.WITHHELD,
                1,
                "Sequential agent response disclosure was withheld.\n",
            ),
            (
                LocalCliSequentialResponseConstructionCompletionState.FAILED,
                1,
                "Sequential agent response disclosure failed.\n",
            ),
            (
                LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN,
                1,
                "Sequential agent response disclosure failed.\n",
            ),
        )
        for state, expected_exit, expected_diagnostic in cases:
            with self.subTest(state=state):
                diagnostic = io.StringIO()

                exit_code = _complete_construction_output(
                    LocalCliSequentialResponseConstructionCompletion(state),
                    diagnostic_stream=diagnostic,
                )

                self.assertEqual(exit_code, expected_exit)
                self.assertEqual(diagnostic.getvalue(), expected_diagnostic)

    def test_direct_projector_rejects_disclosure_state_before_output(self) -> None:
        stream = _AttemptStream()
        diagnostic = io.StringIO()

        exit_code = _emit_projected_result(
            result=_released_result(),
            output=LocalCliSequentialResponseConstructionOutput(stream),
            diagnostic_stream=diagnostic,
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual((stream.write_calls, stream.flush_calls, stream.getvalue()), (0, 0, b""))
        self.assertEqual(
            diagnostic.getvalue(),
            "Sequential agent response disclosure failed.\n",
        )

    def test_post_output_close_failure_cannot_reclassify_or_write_again(self) -> None:
        stream = _AttemptStream()
        diagnostic = io.StringIO()
        exit_code = _emit_projected_result(
            result=_projected_result(
                AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE
            ),
            output=LocalCliSequentialResponseConstructionOutput(stream),
            diagnostic_stream=diagnostic,
        )

        class FailingClose:
            calls = 0

            def close(self) -> None:
                self.calls += 1
                raise BaseException("PRIVATE_DB_CLOSE_CANARY")

        connection = FailingClose()
        _best_effort_close(connection)

        self.assertEqual(exit_code, 1)
        self.assertEqual(connection.calls, 1)
        self.assertEqual((stream.write_calls, stream.flush_calls), (1, 1))
        self.assertEqual(diagnostic.getvalue(), "")
        self.assertNotIn(b"PRIVATE_DB_CLOSE_CANARY", stream.getvalue())

    def test_input_failures_clear_private_exception_context(self) -> None:
        canary = "PRIVATE_REQUEST_OR_PATH_CANARY"

        def failing_binder(_resource_reference: str):
            raise BaseException(canary)

        with self.assertRaises(ValueError) as binder_error:
            _validated_prepare_request(
                failing_binder,
                resource_reference="00000000-0000-4000-8000-000000000010",
            )
        self.assertIsNone(binder_error.exception.__cause__)
        self.assertIsNone(binder_error.exception.__context__)
        self.assertNotIn(canary, repr(binder_error.exception))

        def failing_roots():
            raise BaseException(canary)
            yield  # pragma: no cover

        with self.assertRaises(ValueError) as roots_error:
            _canonical_source_roots(failing_roots())
        self.assertIsNone(roots_error.exception.__cause__)
        self.assertIsNone(roots_error.exception.__context__)
        self.assertNotIn(canary, repr(roots_error.exception))


def _projected_result(
    state: AgentRunSequentialResponseConstructionCommandResultState,
) -> AgentRunSequentialResponseConstructionCommandResult:
    return AgentRunSequentialResponseConstructionCommandResult(
        schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
        schema_version=(AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION),
        state=state,
        lifecycle_present=False,
        challenge_id=None,
        invocation_id=None,
        job_id=None,
        run_id=None,
        delegation_id=None,
        reason_code=state.value,
        duplicate_state=None,
        resource_quarantined=False,
        disclosure_disposition=AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE,
        disclosure=None,
        observation_lane_state=None,
    )


def _released_result() -> AgentRunSequentialResponseConstructionCommandResult:
    return AgentRunSequentialResponseConstructionCommandResult(
        schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
        schema_version=(AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION),
        state=AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
        lifecycle_present=True,
        challenge_id="00000000-0000-4000-8000-000000000001",
        invocation_id="00000000-0000-4000-8000-000000000002",
        job_id="00000000-0000-4000-8000-000000000003",
        run_id="00000000-0000-4000-8000-000000000004",
        delegation_id="00000000-0000-4000-8000-000000000005",
        reason_code=None,
        duplicate_state=None,
        resource_quarantined=False,
        disclosure_disposition=AgentRunSequentialDisclosureDisposition.RELEASED,
        disclosure=AgentRunSequentialPublicResponseDisclosure(
            {
                "schema_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
                "schema_version": 1,
                "blocks": [],
            }
        ),
        observation_lane_state=AgentRunSequentialObservationLaneState.DISABLED,
    )


def _withheld_result() -> AgentRunSequentialResponseConstructionCommandResult:
    return AgentRunSequentialResponseConstructionCommandResult(
        schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
        schema_version=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
        state=AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
        lifecycle_present=True,
        challenge_id="00000000-0000-4000-8000-000000000001",
        invocation_id="00000000-0000-4000-8000-000000000002",
        job_id="00000000-0000-4000-8000-000000000003",
        run_id="00000000-0000-4000-8000-000000000004",
        delegation_id="00000000-0000-4000-8000-000000000005",
        reason_code="disclosure_withheld",
        duplicate_state=None,
        resource_quarantined=False,
        disclosure_disposition=AgentRunSequentialDisclosureDisposition.WITHHELD,
        disclosure=None,
        observation_lane_state=AgentRunSequentialObservationLaneState.DISABLED,
    )


if __name__ == "__main__":
    unittest.main()
