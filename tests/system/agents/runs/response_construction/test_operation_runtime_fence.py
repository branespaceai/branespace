from __future__ import annotations

import inspect
import unittest
from unittest.mock import patch

from branespace.app.cli.sequential.sequential_response_construction_output import (
    LocalCliSequentialResponseConstructionOutput,
)
from branespace.app.cli.sequential.sequential_response_construction_sink import (
    LocalCliSequentialResponseConstructionCompletionState,
    _execute_local_cli_sequential_response_construction,
)
from branespace.app.services.agents.runs.sequential.construction.operation import (
    source as source_module,
)
from branespace.app.services.agents.runs.sequential.construction.operation.operation import (
    _prepare_sequential_response_construction_operation,
)
from branespace.app.services.agents.runs.sequential.construction.production.execution import (
    _open_local_cli_sequential_response_construction_production_execution_owner,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResultState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from tests.system.agents.runs.response_construction.test_operation import (
    PRIVATE_CANARY,
    PROVIDER_ID,
    RUN_ID,
    SOURCE_VECTOR,
    _AttemptStream,
    _OperationFixture,
    _reachable_canary,
    _result_from_stream,
)


class SequentialResponseConstructionOperationRuntimeFenceTests(unittest.TestCase):
    def test_local_cli_factory_publication_survives_return_loss_and_rejects_foreign_root(
        self,
    ) -> None:
        fixture = _OperationFixture()
        custody = fixture.live_custody()
        owner = _open_local_cli_sequential_response_construction_production_execution_owner()
        owner._deposit_initialized_live(custody)
        owner._publish_initialized_live()
        fixture._bind_local_cli_operation_root(owner)
        destination = owner._result_destination
        destination_type = type(destination)
        real_publish = destination_type._publish_operation
        interrupted = False

        def publish_then_interrupt(self, *, live):
            nonlocal interrupted
            real_publish(self, live=live)
            if not interrupted:
                interrupted = True
                raise KeyboardInterrupt(PRIVATE_CANARY)

        try:
            with (
                patch.object(
                    source_module,
                    "_strictly_read_sequential_execution_evidence",
                    return_value=fixture.evidence,
                ),
                patch.object(
                    destination_type,
                    "_publish_operation",
                    new=publish_then_interrupt,
                ),
            ):
                self.assertIsNone(
                    _prepare_sequential_response_construction_operation(
                        live_custody=custody,
                        execution=fixture.execution,
                        destination=destination,
                    )
                )
            operation = destination._claim_operation(source=owner)
            self.assertIs(operation, destination._claim_operation(source=owner))

            foreign_owner = (
                _open_local_cli_sequential_response_construction_production_execution_owner()
            )
            foreign_owner._deposit_initialized_live(custody)
            foreign_owner._publish_initialized_live()
            fixture._bind_local_cli_operation_root(foreign_owner)
            with self.assertRaises(TypeError):
                foreign_owner._result_destination._deposit_operation(
                    live=custody,
                    operation=operation,
                )
        finally:
            fixture.close()

    def test_zero_stage_releases_exact_v2_result_from_one_source_snapshot(self) -> None:
        fixture = _OperationFixture()
        stream = _AttemptStream()
        observed_commitments: list[str] = []
        original = source_module.agent_run_sequential_response_source_result_commitment

        def commit(response: AgentRunSequentialResponse):
            commitment = original(response)
            observed_commitments.append(commitment.value)
            return commitment

        try:
            operation = fixture.operation()
            with patch.object(
                source_module,
                "agent_run_sequential_response_source_result_commitment",
                new=commit,
            ):
                completion = _execute_local_cli_sequential_response_construction(
                    operation=operation,
                    output=LocalCliSequentialResponseConstructionOutput(stream),
                )

            result = _result_from_stream(stream)
            self.assertIs(
                completion.state,
                LocalCliSequentialResponseConstructionCompletionState.RELEASED,
            )
            self.assertIs(
                result.state,
                AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
            )
            self.assertIs(
                result.disclosure_disposition,
                AgentRunSequentialDisclosureDisposition.RELEASED,
            )
            assert result.disclosure is not None
            self.assertEqual(
                result.disclosure.payload["blocks"],
                fixture.response.payload["output"],
            )
            self.assertEqual(observed_commitments, [SOURCE_VECTOR])
            self.assertEqual((stream.write_calls, stream.flush_calls), (1, 1))
            self.assertNotIn(b"agent.run.sequential.response.v1", stream.getvalue())
            self.assertEqual(operation._sink_plan.stages, ())
            self.assertEqual(operation._sink_execution_id.value, RUN_ID)
            self.assertFalse(_reachable_canary(operation))
        finally:
            fixture.close()

    def test_repeated_provider_runs_32_distinct_stages_once_in_exact_order(self) -> None:
        fixture = _OperationFixture(text="seed", provider_ids=(PROVIDER_ID,) * 32)
        stream = _AttemptStream()
        observed: list[str] = []

        class _OrderedSpan:
            def sub(self, _replacement: str, text: str) -> str:
                observed.append(text)
                return f"{text}|{len(observed)}"

        try:
            operation = fixture.operation()
            handler = inspect.unwrap(fixture.preflight.operators[0]._handler_callable)
            with patch.dict(handler.__globals__, {"_HTTP_URL_SPAN": _OrderedSpan()}):
                completion = _execute_local_cli_sequential_response_construction(
                    operation=operation,
                    output=LocalCliSequentialResponseConstructionOutput(stream),
                )

            expected_inputs: list[str] = []
            current = "seed"
            for ordinal in range(1, 33):
                expected_inputs.append(current)
                current = f"{current}|{ordinal}"
            result = _result_from_stream(stream)
            self.assertIs(
                completion.state,
                LocalCliSequentialResponseConstructionCompletionState.RELEASED,
            )
            assert result.disclosure is not None
            self.assertEqual(result.disclosure.payload["blocks"][0]["text"], current)
            self.assertEqual(observed, expected_inputs)
            self.assertEqual(
                tuple(stage.selection.stage_id for stage in operation._sink_plan.stages),
                tuple(f"stage:{ordinal}" for ordinal in range(1, 33)),
            )
            self.assertTrue(
                all(
                    stage.selection.operator.provider_id == PROVIDER_ID
                    for stage in operation._sink_plan.stages
                )
            )
        finally:
            fixture.close()

    def test_malformed_provider_output_withholds_without_sink_content(self) -> None:
        fixture = _OperationFixture(text=PRIVATE_CANARY, provider_ids=(PROVIDER_ID,))
        stream = _AttemptStream()
        observed: list[str] = []

        class _EmptyTextSpan:
            def sub(self, _replacement: str, text: str) -> str:
                observed.append(text)
                return ""

        try:
            operation = fixture.operation()
            handler = inspect.unwrap(fixture.preflight.operators[0]._handler_callable)
            with patch.dict(handler.__globals__, {"_HTTP_URL_SPAN": _EmptyTextSpan()}):
                completion = _execute_local_cli_sequential_response_construction(
                    operation=operation,
                    output=LocalCliSequentialResponseConstructionOutput(stream),
                )

            result = _result_from_stream(stream)
            self.assertIs(
                completion.state,
                LocalCliSequentialResponseConstructionCompletionState.WITHHELD,
            )
            self.assertIs(
                result.state,
                AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
            )
            self.assertEqual(observed, [PRIVATE_CANARY])
            self.assertIsNone(result.disclosure)
            self.assertNotIn(PRIVATE_CANARY.encode(), stream.getvalue())
            self.assertEqual((stream.write_calls, stream.flush_calls), (1, 1))
        finally:
            fixture.close()

    def test_zero_stage_stop_before_x0_emits_only_content_free_withheld(self) -> None:
        fixture = _OperationFixture(text=PRIVATE_CANARY)
        stream = _AttemptStream()
        try:
            operation = fixture.operation()
            fixture.runtime.stop()

            completion = _execute_local_cli_sequential_response_construction(
                operation=operation,
                output=LocalCliSequentialResponseConstructionOutput(stream),
            )

            result = _result_from_stream(stream)
            self.assertIs(
                completion.state,
                LocalCliSequentialResponseConstructionCompletionState.WITHHELD,
            )
            self.assertIs(
                result.state,
                AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
            )
            self.assertIsNone(result.disclosure)
            self.assertNotIn(PRIVATE_CANARY.encode(), stream.getvalue())
            self.assertEqual((stream.write_calls, stream.flush_calls), (1, 1))
        finally:
            fixture.close()


if __name__ == "__main__":
    unittest.main()
