"""Atomic local-CLI sink for one private ADR-125 construction operation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from threading import Lock

from branespace.app.cli.sequential.sequential_response_construction_output import (
    LocalCliSequentialResponseConstructionOutput,
    LocalCliSequentialResponseConstructionOutputState,
)
from branespace.app.services.agents.runs.sequential.construction.operation.operation import (
    SequentialResponseConstructionOperationConsumed,
    SequentialResponseConstructionOperationUnavailable,
    _PreparedSequentialResponseConstructionOperation,
    _SequentialResponseConstructionCurrentness,
)
from branespace.app.services.agents.runs.sequential.construction.operation.source import (
    _SequentialPublicTextSubjectCodec,
    _SequentialResponseConstructionLifecycle,
)
from branespace.app.services.agents.runs.sequential.construction.operation.validation import (
    _command_result,
    _released_result,
    _sink_action_matches,
    _sink_withhold_reason,
)
from branespace.app.services.construction_flows.contracts import (
    _ConstructionSinkResult,
    _ConstructionSubjectSnapshot,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResultState,
    canonical_agent_run_sequential_response_construction_command_result_bytes,
)
from branespace.kernel.domain.construction_flows.executions import (
    ConstructionFlowOutcome,
    InvokeSinkAction,
)
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionSinkBinding,
    SealedConstructionPlan,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionDisposition,
    ConstructionExecutionId,
    ConstructionSinkState,
    ConstructionWithholdReason,
)

__all__: tuple[str, ...] = ()

_CLI_SINK_UNAVAILABLE = "sequential_response_construction_cli_sink_unavailable"


class SequentialResponseConstructionCliSinkUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__(_CLI_SINK_UNAVAILABLE)


class _LocalCliSinkHandoffState(StrEnum):
    UNOPENED = "unopened"
    RELEASED = "released"
    CONTENT_FREE = "content_free"
    FAILED = "failed"
    OUTCOME_UNKNOWN = "outcome_unknown"


class LocalCliSequentialResponseConstructionCompletionState(StrEnum):
    """Content-free completion returned to the future selected CLI owner."""

    RELEASED = "released"
    WITHHELD = "withheld"
    FAILED = "failed"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class LocalCliSequentialResponseConstructionCompletion:
    state: LocalCliSequentialResponseConstructionCompletionState

    def __post_init__(self) -> None:
        if type(self.state) is not LocalCliSequentialResponseConstructionCompletionState:
            raise TypeError(_CLI_SINK_UNAVAILABLE)

    def __repr__(self) -> str:
        return f"<local CLI sequential response-construction completion state={self.state.value!r}>"


class _LocalCliSequentialResponseConstructionSink:
    """Own the true one-use CLI release claim and sole disclosure handoff."""

    __slots__ = (
        "_claimed",
        "_codec",
        "_currentness",
        "_execution_id",
        "_handoff_state",
        "_lifecycle",
        "_lock",
        "_output",
        "_plan",
        "binding",
    )

    def __init__(
        self,
        *,
        plan: SealedConstructionPlan,
        lifecycle: _SequentialResponseConstructionLifecycle,
        execution_id: ConstructionExecutionId,
        codec: _SequentialPublicTextSubjectCodec,
        currentness: _SequentialResponseConstructionCurrentness,
        output: LocalCliSequentialResponseConstructionOutput,
    ) -> None:
        if (
            type(plan) is not SealedConstructionPlan
            or type(plan.sink) is not ConstructionSinkBinding
            or type(lifecycle) is not _SequentialResponseConstructionLifecycle
            or type(execution_id) is not ConstructionExecutionId
            or type(codec) is not _SequentialPublicTextSubjectCodec
            or type(currentness) is not _SequentialResponseConstructionCurrentness
            or type(output) is not LocalCliSequentialResponseConstructionOutput
        ):
            raise SequentialResponseConstructionCliSinkUnavailable
        self.binding = plan.sink
        self._plan = plan
        self._lifecycle = lifecycle
        self._execution_id = execution_id
        self._codec = codec
        self._currentness = currentness
        self._output = output
        self._lock = Lock()
        self._claimed = False
        self._handoff_state = _LocalCliSinkHandoffState.UNOPENED

    @property
    def handoff_state(self) -> _LocalCliSinkHandoffState:
        with self._lock:
            return self._handoff_state

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        with self._lock:
            if plan is not self._plan or plan.sink is not self.binding or self._claimed:
                return ConstructionAdmissionReason.IDENTITY_DRIFT
            return self._currentness.current(plan)

    def claim_and_consume(
        self,
        *,
        plan: SealedConstructionPlan,
        action: InvokeSinkAction,
        snapshot: _ConstructionSubjectSnapshot,
    ) -> _ConstructionSinkResult:
        """Build first; then revalidate, claim, and hand off under one lock."""

        canonical_result: bytes | None = None
        build_failed = False
        try:
            canonical_result = _released_result_bytes(
                snapshot=snapshot,
                codec=self._codec,
                lifecycle=self._lifecycle,
            )
        except BaseException:
            build_failed = True
        if build_failed or canonical_result is None:
            canonical_result = None
            return _ConstructionSinkResult(
                ConstructionSinkState.WITHHELD,
                ConstructionWithholdReason.CUSTODY_LOST,
            )

        with self._lock:
            reason = self._currentness.current(plan)
            if (
                plan is not self._plan
                or plan.sink is not self.binding
                or reason is not ConstructionAdmissionReason.CURRENT
                or not _sink_action_matches(
                    plan=plan,
                    action=action,
                    snapshot=snapshot,
                    expected_execution_id=self._execution_id,
                )
                or self._claimed
            ):
                canonical_result = None
                return _ConstructionSinkResult(
                    ConstructionSinkState.WITHHELD,
                    _sink_withhold_reason(
                        reason,
                        already_claimed=self._claimed,
                    ),
                )
            self._claimed = True
            try:
                receipt = self._output.handoff(canonical_result)
            except BaseException:
                canonical_result = None
                self._handoff_state = _LocalCliSinkHandoffState.FAILED
                return _ConstructionSinkResult(ConstructionSinkState.FAILED)
            canonical_result = None
            if receipt.state is LocalCliSequentialResponseConstructionOutputState.SUCCEEDED:
                self._handoff_state = _LocalCliSinkHandoffState.RELEASED
                return _ConstructionSinkResult(ConstructionSinkState.SUCCEEDED)
            if receipt.state is LocalCliSequentialResponseConstructionOutputState.SHORT_WRITE:
                self._handoff_state = _LocalCliSinkHandoffState.FAILED
                return _ConstructionSinkResult(ConstructionSinkState.FAILED)
            self._handoff_state = _LocalCliSinkHandoffState.OUTCOME_UNKNOWN
            return _ConstructionSinkResult(ConstructionSinkState.OUTCOME_UNKNOWN)

    def __repr__(self) -> str:
        return "<local CLI sequential response-construction sink>"


def _execute_local_cli_sequential_response_construction(
    *,
    operation: _PreparedSequentialResponseConstructionOperation,
    output: LocalCliSequentialResponseConstructionOutput,
) -> LocalCliSequentialResponseConstructionCompletion:
    """Evaluate once and emit no replacement after a possible disclosure handoff."""

    if (
        type(operation) is not _PreparedSequentialResponseConstructionOperation
        or type(output) is not LocalCliSequentialResponseConstructionOutput
    ):
        operation = None  # type: ignore[assignment]
        output = None  # type: ignore[assignment]
        raise SequentialResponseConstructionCliSinkUnavailable
    sink: _LocalCliSequentialResponseConstructionSink | None = None
    try:
        sink = _LocalCliSequentialResponseConstructionSink(
            plan=operation._sink_plan,
            lifecycle=operation._sink_lifecycle,
            execution_id=operation._sink_execution_id,
            codec=operation._sink_codec,
            currentness=operation._sink_currentness,
            output=output,
        )
    except BaseException:
        sink = None
    if sink is None:
        return _withhold_after_cli_sink_preparation_failure(
            operation=operation,
            output=output,
        )
    outcome: ConstructionFlowOutcome | None = None
    failed = False
    consumed = False
    try:
        outcome = operation._evaluate_with_sink(sink)
    except SequentialResponseConstructionOperationConsumed:
        consumed = True
    except BaseException:
        failed = True
    if consumed:
        return _completion(LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN)
    if failed or outcome is None:
        if sink.handoff_state is not _LocalCliSinkHandoffState.UNOPENED:
            return _completion(
                LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN
            )
        return _emit_content_free_result(
            sink=sink,
            state=AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
            disposition=AgentRunSequentialDisclosureDisposition.WITHHELD,
        )
    if outcome.disposition is ConstructionDisposition.SUCCEEDED:
        return _completion(
            LocalCliSequentialResponseConstructionCompletionState.RELEASED
            if sink.handoff_state is _LocalCliSinkHandoffState.RELEASED
            else LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN
        )
    if outcome.disposition is ConstructionDisposition.SINK_FAILED:
        return _completion(LocalCliSequentialResponseConstructionCompletionState.FAILED)
    if outcome.disposition is ConstructionDisposition.OUTCOME_UNKNOWN:
        if sink.handoff_state is not _LocalCliSinkHandoffState.UNOPENED:
            return _completion(
                LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN
            )
        return _emit_content_free_result(
            sink=sink,
            state=AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
            disposition=AgentRunSequentialDisclosureDisposition.WITHHELD,
        )
    if outcome.disposition is ConstructionDisposition.WITHHELD:
        if sink.handoff_state is not _LocalCliSinkHandoffState.UNOPENED:
            return _completion(
                LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN
            )
        return _emit_content_free_result(
            sink=sink,
            state=AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
            disposition=AgentRunSequentialDisclosureDisposition.WITHHELD,
        )
    return _completion(LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN)


def _withhold_local_cli_sequential_response_construction_before_source(
    *,
    operation: _PreparedSequentialResponseConstructionOperation,
    output: LocalCliSequentialResponseConstructionOutput,
) -> LocalCliSequentialResponseConstructionCompletion:
    """Consume one unopened operation through its fixed pre-source refusal path."""

    if (
        type(operation) is not _PreparedSequentialResponseConstructionOperation
        or type(output) is not LocalCliSequentialResponseConstructionOutput
    ):
        operation = None  # type: ignore[assignment]
        output = None  # type: ignore[assignment]
        raise SequentialResponseConstructionCliSinkUnavailable
    return _withhold_after_cli_sink_preparation_failure(
        operation=operation,
        output=output,
    )


def _withhold_after_cli_sink_preparation_failure(
    *,
    operation: _PreparedSequentialResponseConstructionOperation,
    output: LocalCliSequentialResponseConstructionOutput,
) -> LocalCliSequentialResponseConstructionCompletion:
    lifecycle = operation._sink_lifecycle
    claimed = False
    try:
        operation._evaluate_with_sink(object())
    except SequentialResponseConstructionOperationConsumed:
        pass
    except SequentialResponseConstructionOperationUnavailable:
        claimed = True
    except BaseException:
        pass
    operation = None  # type: ignore[assignment]
    if not claimed:
        return _completion(LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN)
    return _emit_unopened_content_free_result(lifecycle=lifecycle, output=output)


def _emit_unopened_content_free_result(
    *,
    lifecycle: _SequentialResponseConstructionLifecycle,
    output: LocalCliSequentialResponseConstructionOutput,
) -> LocalCliSequentialResponseConstructionCompletion:
    canonical_result: bytes | None = None
    try:
        result = _command_result(
            lifecycle=lifecycle,
            state=(AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD),
            disposition=AgentRunSequentialDisclosureDisposition.WITHHELD,
            disclosure=None,
        )
        canonical_result = (
            canonical_agent_run_sequential_response_construction_command_result_bytes(result)
        )
    except BaseException:
        canonical_result = None
    if canonical_result is None:
        return _completion(LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN)
    try:
        receipt = output.handoff(canonical_result)
    except BaseException:
        canonical_result = None
        return _completion(LocalCliSequentialResponseConstructionCompletionState.FAILED)
    canonical_result = None
    if receipt.state is LocalCliSequentialResponseConstructionOutputState.SUCCEEDED:
        return _completion(LocalCliSequentialResponseConstructionCompletionState.WITHHELD)
    if receipt.state is LocalCliSequentialResponseConstructionOutputState.SHORT_WRITE:
        return _completion(LocalCliSequentialResponseConstructionCompletionState.FAILED)
    return _completion(LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN)


def _released_result_bytes(
    *,
    snapshot: _ConstructionSubjectSnapshot,
    codec: _SequentialPublicTextSubjectCodec,
    lifecycle: _SequentialResponseConstructionLifecycle,
) -> bytes:
    result = _released_result(snapshot=snapshot, codec=codec, lifecycle=lifecycle)
    return canonical_agent_run_sequential_response_construction_command_result_bytes(result)


def _emit_content_free_result(
    *,
    sink: _LocalCliSequentialResponseConstructionSink,
    state: AgentRunSequentialResponseConstructionCommandResultState,
    disposition: AgentRunSequentialDisclosureDisposition,
) -> LocalCliSequentialResponseConstructionCompletion:
    canonical_result: bytes | None = None
    failed = False
    try:
        result = _command_result(
            lifecycle=sink._lifecycle,
            state=state,
            disposition=disposition,
            disclosure=None,
        )
        canonical_result = (
            canonical_agent_run_sequential_response_construction_command_result_bytes(result)
        )
    except BaseException:
        failed = True
    if failed or canonical_result is None:
        return _completion(LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN)
    with sink._lock:
        if sink._claimed or sink._handoff_state is not _LocalCliSinkHandoffState.UNOPENED:
            canonical_result = None
            return _completion(
                LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN
            )
        sink._claimed = True
        try:
            receipt = sink._output.handoff(canonical_result)
        except BaseException:
            canonical_result = None
            sink._handoff_state = _LocalCliSinkHandoffState.FAILED
            return _completion(LocalCliSequentialResponseConstructionCompletionState.FAILED)
        canonical_result = None
        if receipt.state is LocalCliSequentialResponseConstructionOutputState.SUCCEEDED:
            sink._handoff_state = _LocalCliSinkHandoffState.CONTENT_FREE
            return _completion(
                LocalCliSequentialResponseConstructionCompletionState.WITHHELD
                if state
                is AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD
                else LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN
            )
        if receipt.state is LocalCliSequentialResponseConstructionOutputState.SHORT_WRITE:
            sink._handoff_state = _LocalCliSinkHandoffState.FAILED
            return _completion(LocalCliSequentialResponseConstructionCompletionState.FAILED)
        sink._handoff_state = _LocalCliSinkHandoffState.OUTCOME_UNKNOWN
        return _completion(LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN)


def _completion(
    state: LocalCliSequentialResponseConstructionCompletionState,
) -> LocalCliSequentialResponseConstructionCompletion:
    return LocalCliSequentialResponseConstructionCompletion(state=state)
