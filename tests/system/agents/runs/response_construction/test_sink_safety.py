from __future__ import annotations

import inspect
import unittest
from collections.abc import Mapping
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.sequential import sequential_response_construction_sink as sink_module
from branespace.app.cli.sequential.sequential_response_construction_output import (
    LocalCliSequentialResponseConstructionOutput,
)
from branespace.app.cli.sequential.sequential_response_construction_sink import (
    LocalCliSequentialResponseConstructionCompletionState,
    SequentialResponseConstructionCliSinkUnavailable,
    _execute_local_cli_sequential_response_construction,
    _withhold_local_cli_sequential_response_construction_before_source,
)
from branespace.app.services.agents.runs.sequential.construction.operation import (
    operation as operation_module,
)
from branespace.app.services.agents.runs.sequential.construction.operation import (
    source as source_module,
)
from branespace.app.services.agents.runs.sequential.construction.operation.operation import (
    SequentialResponseConstructionOperationUnavailable,
)
from branespace.app.services.agents.runs.sequential.construction.operation.source import (
    SequentialResponseConstructionSourceUnavailable,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResultState,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_authority_scope,
)
from tests.system.agents.runs.response_construction.test_operation import (
    PRIVATE_CANARY,
    PROVIDER_ID,
    _assert_fixed_private_failure,
    _AttemptStream,
    _CanaryError,
    _OperationFixture,
    _reachable_canary,
    _result_from_stream,
)


class SequentialResponseConstructionSinkSafetyTests(unittest.TestCase):
    def test_explicit_control_loss_refuses_before_source_and_withholds_once(self) -> None:
        fixture = _OperationFixture(text=PRIVATE_CANARY, provider_ids=(PROVIDER_ID,))
        stream = _AttemptStream()
        try:
            operation = fixture.operation()
            custody = operation._source.adapter._custody
            adapter_type = type(operation._source.adapter)
            with patch.object(adapter_type, "capture", autospec=True) as capture:
                completion = _withhold_local_cli_sequential_response_construction_before_source(
                    operation=operation,
                    output=LocalCliSequentialResponseConstructionOutput(stream),
                )

            result = _result_from_stream(stream)
            capture.assert_not_called()
            self.assertIs(
                completion.state,
                LocalCliSequentialResponseConstructionCompletionState.WITHHELD,
            )
            self.assertIs(
                result.state,
                AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
            )
            self.assertIsNone(result.disclosure)
            self.assertFalse(custody.available())
            self.assertNotIn(PRIVATE_CANARY.encode(), stream.getvalue())
            self.assertEqual((stream.write_calls, stream.flush_calls), (1, 1))
        finally:
            fixture.close()

    def test_real_provider_exception_is_withheld_without_owned_candidate_evidence(self) -> None:
        fixture = _OperationFixture(text=PRIVATE_CANARY, provider_ids=(PROVIDER_ID,))
        stream = _AttemptStream()

        class _ExplodingSpan:
            def sub(self, replacement: str, text: str) -> str:
                raise RuntimeError(PRIVATE_CANARY, replacement, text)

        try:
            operation = fixture.operation()
            handler = inspect.unwrap(fixture.preflight.operators[0]._handler_callable)
            with patch.dict(handler.__globals__, {"_HTTP_URL_SPAN": _ExplodingSpan()}):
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
            self.assertFalse(_reachable_canary(operation))
            self.assertEqual((stream.write_calls, stream.flush_calls), (1, 1))
        finally:
            fixture.close()

    def test_live_custody_is_claimed_once_before_operation_preparation(self) -> None:
        fixture = _OperationFixture(text=PRIVATE_CANARY)
        custody = fixture.live_custody()
        stream = _AttemptStream()
        try:
            operation = fixture.operation(live_custody=custody)
            completion = _execute_local_cli_sequential_response_construction(
                operation=operation,
                output=LocalCliSequentialResponseConstructionOutput(stream),
            )
            self.assertIs(
                completion.state,
                LocalCliSequentialResponseConstructionCompletionState.RELEASED,
            )

            with self.assertRaises(SequentialResponseConstructionOperationUnavailable) as replay:
                fixture.operation(live_custody=custody)
            _assert_fixed_private_failure(
                self,
                replay.exception,
                module_name=operation_module.__name__,
            )
            self.assertEqual((stream.write_calls, stream.flush_calls), (1, 1))
        finally:
            fixture.close()

    def test_consumed_operation_never_attempts_a_second_terminal_output(self) -> None:
        fixture = _OperationFixture()
        first_stream = _AttemptStream()
        second_stream = _AttemptStream()
        first_output = LocalCliSequentialResponseConstructionOutput(first_stream)
        try:
            operation = fixture.operation()
            first = _execute_local_cli_sequential_response_construction(
                operation=operation, output=first_output
            )
            second = _execute_local_cli_sequential_response_construction(
                operation=operation,
                output=LocalCliSequentialResponseConstructionOutput(second_stream),
            )
            third = _execute_local_cli_sequential_response_construction(
                operation=operation, output=first_output
            )

            self.assertIs(
                first.state, LocalCliSequentialResponseConstructionCompletionState.RELEASED
            )
            self.assertIs(
                second.state, LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN
            )
            self.assertIs(
                third.state, LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN
            )
            self.assertEqual((first_stream.write_calls, first_stream.flush_calls), (1, 1))
            self.assertEqual((second_stream.write_calls, second_stream.flush_calls), (0, 0))
        finally:
            fixture.close()

    def test_preclaim_failure_revokes_source_and_closed_output_is_known_failed(self) -> None:
        fixture = _OperationFixture(text=PRIVATE_CANARY)
        withheld_stream = _AttemptStream()
        closed_stream = _AttemptStream()
        try:
            direct = fixture.operation()
            custody = direct._source.adapter._custody
            with self.assertRaises(SequentialResponseConstructionOperationUnavailable) as raised:
                direct._evaluate_with_sink(object())
            self.assertFalse(custody.available())
            self.assertIsNone(custody._response)
            _assert_fixed_private_failure(
                self, raised.exception, module_name=operation_module.__name__
            )

            withheld = fixture.operation()

            def explode(_prepared: object) -> None:
                raise _CanaryError(PRIVATE_CANARY)

            with patch.object(operation_module._PreparedConstructionFlow, "evaluate", new=explode):
                completion = _execute_local_cli_sequential_response_construction(
                    operation=withheld,
                    output=LocalCliSequentialResponseConstructionOutput(withheld_stream),
                )
            result = _result_from_stream(withheld_stream)
            self.assertIs(
                completion.state, LocalCliSequentialResponseConstructionCompletionState.WITHHELD
            )
            self.assertIs(
                result.state,
                AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
            )
            self.assertIsNone(result.disclosure)
            self.assertNotIn(PRIVATE_CANARY.encode(), withheld_stream.getvalue())
            self.assertFalse(withheld._source.adapter._custody.available())

            failed = fixture.operation()
            output = LocalCliSequentialResponseConstructionOutput(closed_stream)
            closed_stream.close()
            completion = _execute_local_cli_sequential_response_construction(
                operation=failed, output=output
            )
            self.assertIs(
                completion.state, LocalCliSequentialResponseConstructionCompletionState.FAILED
            )
            self.assertEqual((closed_stream.write_calls, closed_stream.flush_calls), (0, 0))
        finally:
            fixture.close()

    def test_cli_sink_preparation_failure_consumes_source_and_withholds_once(self) -> None:
        fixture = _OperationFixture(text=PRIVATE_CANARY)
        stream = _AttemptStream()
        try:
            operation = fixture.operation()
            custody = operation._source.adapter._custody
            with patch.object(
                sink_module,
                "_LocalCliSequentialResponseConstructionSink",
                side_effect=_CanaryError(PRIVATE_CANARY),
            ):
                completion = _execute_local_cli_sequential_response_construction(
                    operation=operation,
                    output=LocalCliSequentialResponseConstructionOutput(stream),
                )

            result = _result_from_stream(stream)
            self.assertIs(
                completion.state, LocalCliSequentialResponseConstructionCompletionState.WITHHELD
            )
            self.assertIs(
                result.state,
                AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
            )
            self.assertIsNone(result.disclosure)
            self.assertFalse(custody.available())
            self.assertIsNone(custody._response)
            self.assertNotIn(PRIVATE_CANARY.encode(), stream.getvalue())
            self.assertEqual((stream.write_calls, stream.flush_calls), (1, 1))
        finally:
            fixture.close()

    def test_fixed_errors_retain_no_path_or_selected_provider_callable(self) -> None:
        fixture = _OperationFixture(provider_ids=(PROVIDER_ID,))
        forbidden_callable = fixture.preflight.operators[0]._handler_callable
        v1_scope = sequential_agent_run_authority_scope(
            initiator=AgentRunInitiator.for_local_operator(command_origin="local.cli"),
            binding=fixture.binding,
            plan_commitment=fixture.valid_v1_plan_commitment(),
        )
        try:
            with self.assertRaises(SequentialResponseConstructionOperationUnavailable) as factory:
                fixture.operation(authority_scope=v1_scope)
            _assert_no_path_or_callable(
                self,
                factory.exception,
                module_name=operation_module.__name__,
                forbidden_callable=forbidden_callable,
            )

            operation = fixture.operation()
            with self.assertRaises(SequentialResponseConstructionCliSinkUnavailable) as invalid:
                _execute_local_cli_sequential_response_construction(
                    operation=operation,
                    output=object(),  # type: ignore[arg-type]
                )
            _assert_no_path_or_callable(
                self,
                invalid.exception,
                module_name=sink_module.__name__,
                forbidden_callable=forbidden_callable,
            )
            with self.assertRaises(
                SequentialResponseConstructionOperationUnavailable
            ) as evaluation:
                operation._evaluate_with_sink(object())
            _assert_no_path_or_callable(
                self,
                evaluation.exception,
                module_name=operation_module.__name__,
                forbidden_callable=forbidden_callable,
            )

            with self.assertRaises(SequentialResponseConstructionSourceUnavailable) as source:
                source_module._claim_strict_successful_sequential_response_construction_source(
                    inspection_reader=fixture.live_custody()._operation._facts.inspection_reader,
                    invocation_id="00000000-0000-4000-8000-000000000099",
                    memory_mode=fixture.binding.payload["memory_mode"],
                    consumed_challenge=fixture.challenge,
                    execution=fixture.execution,
                )
            _assert_no_path_or_callable(
                self,
                source.exception,
                module_name=source_module.__name__,
                forbidden_callable=forbidden_callable,
            )
        finally:
            fixture.close()


def _assert_no_path_or_callable(
    case: unittest.TestCase,
    error: BaseException,
    *,
    module_name: str,
    forbidden_callable: object,
) -> None:
    traceback = error.__traceback__
    while traceback is not None:
        frame = traceback.tb_frame
        if frame.f_globals.get("__name__") == module_name:
            for value in frame.f_locals.values():
                case.assertFalse(
                    _reaches_path_or_callable(value, forbidden_callable=forbidden_callable)
                )
        traceback = traceback.tb_next


def _reaches_path_or_callable(
    value: object,
    *,
    forbidden_callable: object,
    depth: int = 0,
    seen: set[int] | None = None,
) -> bool:
    if isinstance(value, Path) or value is forbidden_callable:
        return True
    if depth > 12 or value is None or isinstance(value, str | bytes | int | float | bool):
        return False
    visited = set() if seen is None else seen
    identity = id(value)
    if identity in visited:
        return False
    visited.add(identity)
    if isinstance(value, Mapping):
        children = (*value.keys(), *value.values())
    elif isinstance(value, list | tuple | set | frozenset):
        children = tuple(value)
    elif isinstance(value, BaseException):
        children = (*value.args, value.__cause__, value.__context__)
    else:
        slots = getattr(type(value), "__slots__", ())
        names = (slots,) if isinstance(slots, str) else slots
        children = tuple(
            getattr(value, name) for name in names if isinstance(name, str) and hasattr(value, name)
        )
    return any(
        _reaches_path_or_callable(
            child,
            forbidden_callable=forbidden_callable,
            depth=depth + 1,
            seen=visited,
        )
        for child in children
    )
