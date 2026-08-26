"""One-custody application coordinator for ADR-124 construction flows."""

from __future__ import annotations

from threading import Lock

from branespace.kernel.domain.construction_flows.executions import (
    CaptureSourceAction,
    ConstructionFlowOutcome,
    ConstructionGateAdmission,
    ConstructionGateRecord,
    ConstructionSinkAdmission,
    ConstructionSourceRecord,
    ConstructionStageAdmission,
    ConstructionStageOutcome,
    ConstructionStageRecord,
    EvaluateGateAction,
    InvokeSinkAction,
    InvokeStageAction,
    RevalidateGateAction,
    RevalidateSinkAction,
    RevalidateStageAction,
    StopAction,
)
from branespace.kernel.domain.construction_flows.plans import SealedConstructionPlan
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionDisposition,
    ConstructionExecutionId,
    ConstructionFlowTransitionError,
    ConstructionGateResultState,
    ConstructionGateVerdict,
    ConstructionInitiatorKind,
    ConstructionSinkState,
    ConstructionSourceFailure,
    ConstructionStageResultState,
    ConstructionWithholdReason,
)
from branespace.kernel.services.construction_flows.evaluation import (
    ConstructionFlowEvaluator,
)
from branespace.kernel.services.construction_flows.planning import ConstructionPlanPolicy

from .claims import _ConstructionFlowClaimRegistry
from .contracts import (
    _BoundConstructionGate,
    _BoundConstructionSink,
    _BoundConstructionSource,
    _CapturedConstructionCandidate,
    _ConstructionAuthorityPhase,
    _ConstructionSinkResult,
    _ConstructionSubjectCodec,
)
from .coordination_support import (
    _admission_state,
    _codec_current,
    _custody_from_snapshot,
    _custody_matches,
    _gate_reason,
    _host_snapshot,
    _record_sink_after_dispatch,
    _sink_reason,
    _sink_record,
    _snapshot_matches_custody,
    _source_reason,
    _SubjectCustody,
    _validated_snapshot,
)
from .json_custody import _ConstructionCustodyUnavailable
from .operator_bindings import (
    _BoundConstructionOperator,
    _revalidate_construction_operator_binding,
)
from .operator_invocations import _invoke_bound_construction_operator
from .runtime_fence import (
    _ConstructionRuntimeFence,
    _ConstructionRuntimeScope,
    _revoke_construction_scope,
)

_PREPARATION_UNAVAILABLE = "construction_flow_preparation_unavailable"
_ALREADY_EVALUATED = "construction_flow_already_evaluated"


class ConstructionFlowPreparationUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__(_PREPARATION_UNAVAILABLE)


class ConstructionFlowAlreadyEvaluated(RuntimeError):
    def __init__(self) -> None:
        super().__init__(_ALREADY_EVALUATED)


class _PreparedConstructionFlow:
    """One-shot owner of every adapter, immutable generation, and sink dispatch."""

    __slots__ = (
        "_claims",
        "_codec",
        "_gate",
        "_lock",
        "_operators",
        "_plan",
        "_runtime_fence",
        "_sink",
        "_source",
        "_started",
        "execution_id",
    )

    def __init__(
        self,
        *,
        plan: SealedConstructionPlan,
        execution_id: ConstructionExecutionId,
        source: _BoundConstructionSource,
        operators: tuple[_BoundConstructionOperator, ...],
        gate: _BoundConstructionGate,
        sink: _BoundConstructionSink,
        codec: _ConstructionSubjectCodec,
        claims: _ConstructionFlowClaimRegistry,
        runtime_fence: _ConstructionRuntimeFence | None,
    ) -> None:
        self._plan = plan
        self.execution_id = execution_id
        self._source = source
        self._operators = operators
        self._gate = gate
        self._sink = sink
        self._codec = codec
        self._claims = claims
        self._runtime_fence = runtime_fence
        self._lock = Lock()
        self._started = False

    def __repr__(self) -> str:
        return "<prepared construction flow>"

    def evaluate(self) -> ConstructionFlowOutcome:
        with self._lock:
            if self._started or not self._claims.claim_execution(
                plan=self._plan,
                execution_id=self.execution_id,
            ):
                raise ConstructionFlowAlreadyEvaluated
            self._started = True
        runtime_scope: _ConstructionRuntimeScope | None = None
        try:
            if self._runtime_fence is not None:
                try:
                    runtime_scope = self._runtime_fence.open_scope()
                except BaseException:
                    runtime_scope = None
            return self._evaluate_once(runtime_scope)
        finally:
            _revoke_construction_scope(runtime_scope)

    def _evaluate_once(
        self,
        runtime_scope: _ConstructionRuntimeScope | None,
    ) -> ConstructionFlowOutcome:
        evaluator = ConstructionFlowEvaluator.open(
            plan=self._plan,
            execution_id=self.execution_id,
        )
        action = evaluator.next_action()
        custody: _SubjectCustody | None = None
        while True:
            if type(action) is CaptureSourceAction:
                action, custody = self._capture_source(evaluator, action, runtime_scope)
                continue
            if type(action) is RevalidateStageAction:
                action = self._revalidate_stage(evaluator, action, custody, runtime_scope)
                continue
            if type(action) is InvokeStageAction:
                action, custody = self._invoke_stage(evaluator, action, custody, runtime_scope)
                continue
            if type(action) is RevalidateGateAction:
                action = self._revalidate_gate(evaluator, action, custody, runtime_scope)
                continue
            if type(action) is EvaluateGateAction:
                action = self._evaluate_gate(evaluator, action, custody, runtime_scope)
                continue
            if type(action) is RevalidateSinkAction:
                action = self._revalidate_sink(evaluator, action, custody, runtime_scope)
                continue
            if type(action) is InvokeSinkAction:
                action = self._invoke_sink(evaluator, action, custody, runtime_scope)
                continue
            if type(action) is StopAction:
                return action.outcome
            raise ConstructionFlowTransitionError("construction action is unsupported.")

    def _capture_source(
        self,
        evaluator: ConstructionFlowEvaluator,
        action: CaptureSourceAction,
        runtime_scope: _ConstructionRuntimeScope | None,
    ) -> tuple[object, _SubjectCustody | None]:
        dispatched = False
        capture_failure: ConstructionSourceFailure | None = None

        def guarded_capture() -> object:
            nonlocal dispatched
            if not self._pre_source_barrier_current(runtime_scope):
                raise RuntimeError
            dispatched = True
            return self._source.adapter.capture()

        try:
            if self._runtime_fence is None:
                captured = guarded_capture()
            elif runtime_scope is None:
                raise RuntimeError
            else:
                captured = self._runtime_fence.run_while_current(
                    runtime_scope,
                    guarded_capture,
                )
        except BaseException:
            capture_failure = (
                ConstructionSourceFailure.UNCERTAIN
                if dispatched
                else ConstructionSourceFailure.CUSTODY_LOST
            )
        if capture_failure is not None:
            return (
                evaluator.record_source_failure(action, capture_failure),
                None,
            )
        validation_failure: ConstructionSourceFailure | None = None
        custody: _SubjectCustody | None = None
        record: ConstructionSourceRecord | None = None
        try:
            if (
                type(captured) is not _CapturedConstructionCandidate
                or getattr(self._source.adapter, "binding", None) is not self._source.binding
                or captured.source_binding_commitment != action.source_binding_commitment
                or captured.source_binding_commitment != self._plan.source_binding_commitment
            ):
                raise ValueError
            custody = _custody_from_snapshot(
                snapshot=captured.snapshot,
                codec=self._codec,
                plan=self._plan,
            )
            if custody is None:
                raise ValueError
            record = ConstructionSourceRecord(
                execution_id=action.execution_id,
                plan_commitment=action.plan_commitment,
                source_binding_commitment=action.source_binding_commitment,
                source_result_commitment=captured.source_result_commitment,
                subject_contract=action.subject_contract,
                subject_commitment=custody.commitment,
            )
        except MemoryError, _ConstructionCustodyUnavailable:
            validation_failure = ConstructionSourceFailure.UNCERTAIN
        except Exception:
            validation_failure = ConstructionSourceFailure.INVALID
        except BaseException:
            validation_failure = ConstructionSourceFailure.UNCERTAIN
        if validation_failure is not None:
            return (
                evaluator.record_source_failure(action, validation_failure),
                None,
            )
        if custody is None or record is None:
            return (
                evaluator.record_source_failure(action, ConstructionSourceFailure.UNCERTAIN),
                None,
            )
        return evaluator.record_source(action, record), custody

    def _pre_source_barrier_current(
        self,
        runtime_scope: _ConstructionRuntimeScope | None,
    ) -> bool:
        try:
            if (
                not _codec_current(self._codec, self._plan)
                or self._source.binding is not self._plan.source
                or self._gate.binding is not self._plan.gate
                or self._sink.binding is not self._plan.sink
                or len(self._operators) != len(self._plan.stages)
                or _source_reason(self._source, self._plan)
                is not ConstructionAdmissionReason.CURRENT
                or _gate_reason(self._gate, self._plan) is not ConstructionAdmissionReason.CURRENT
                or _sink_reason(self._sink, self._plan) is not ConstructionAdmissionReason.CURRENT
            ):
                return False
            if self._runtime_fence is not None and (
                runtime_scope is None or not self._runtime_fence.current(runtime_scope)
            ):
                return False
            for stage, operator in zip(self._plan.stages, self._operators, strict=True):
                if (
                    operator.plan is not self._plan
                    or operator.stage is not stage
                    or operator.codec is not self._codec
                    or operator._runtime_fence is not self._runtime_fence
                    or _revalidate_construction_operator_binding(
                        operator,
                        phase=_ConstructionAuthorityPhase.PREPARATION,
                        runtime_scope=runtime_scope,
                    )
                    is not ConstructionAdmissionReason.CURRENT
                ):
                    return False
            return True
        except BaseException:
            return False

    def _revalidate_stage(
        self,
        evaluator: ConstructionFlowEvaluator,
        action: RevalidateStageAction,
        custody: _SubjectCustody | None,
        runtime_scope: _ConstructionRuntimeScope | None,
    ) -> object:
        binding = self._operator_for(action.stage.selection.ordinal)
        reason = ConstructionAdmissionReason.IDENTITY_DRIFT
        if (
            runtime_scope is not None
            and binding.stage is action.stage
            and binding._runtime_fence is self._runtime_fence
            and _custody_matches(custody, action.input_generation)
        ):
            reason = _revalidate_construction_operator_binding(
                binding,
                phase=_ConstructionAuthorityPhase.REVEAL,
                runtime_scope=runtime_scope,
            )
        return evaluator.record_stage_admission(
            action,
            ConstructionStageAdmission(
                execution_id=action.execution_id,
                plan_commitment=action.plan_commitment,
                stage_binding_commitment=action.stage.binding_commitment,
                input_generation_commitment=action.input_generation.generation_commitment,
                state=_admission_state(reason),
                reason=reason,
            ),
        )

    def _invoke_stage(
        self,
        evaluator: ConstructionFlowEvaluator,
        action: InvokeStageAction,
        custody: _SubjectCustody | None,
        runtime_scope: _ConstructionRuntimeScope | None,
    ) -> tuple[object, _SubjectCustody | None]:
        binding = self._operator_for(action.stage.selection.ordinal)
        replacement_custody: _SubjectCustody | None = None
        if (
            runtime_scope is None
            or binding.stage is not action.stage
            or binding._runtime_fence is not self._runtime_fence
            or not _custody_matches(custody, action.input_generation)
        ):
            state = ConstructionStageResultState.UNCERTAIN
        else:
            try:
                snapshot = _validated_snapshot(custody, self._codec)
                if snapshot is None:
                    state = ConstructionStageResultState.INVALID
                else:
                    result = _invoke_bound_construction_operator(
                        binding=binding,
                        snapshot=snapshot,
                        expected_subject_commitment=action.input_generation.subject_commitment,
                        runtime_scope=runtime_scope,
                    )
                    state = result.state
                    if state is ConstructionStageResultState.SUCCEEDED:
                        replacement_custody = _custody_from_snapshot(
                            snapshot=result.replacement,
                            codec=self._codec,
                            plan=self._plan,
                        )
                        if replacement_custody is None:
                            state = ConstructionStageResultState.INVALID
            except MemoryError, _ConstructionCustodyUnavailable:
                state = ConstructionStageResultState.UNCERTAIN
                replacement_custody = None
        record = ConstructionStageRecord(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            stage_binding_commitment=action.stage.binding_commitment,
            input_generation_commitment=action.input_generation.generation_commitment,
            state=state,
            output_subject_contract=(
                self._plan.subject_contract
                if state is ConstructionStageResultState.SUCCEEDED
                else None
            ),
            output_subject_commitment=(
                replacement_custody.commitment if replacement_custody is not None else None
            ),
        )
        return evaluator.record_stage_result(action, record), replacement_custody

    def _revalidate_gate(
        self,
        evaluator: ConstructionFlowEvaluator,
        action: RevalidateGateAction,
        custody: _SubjectCustody | None,
        runtime_scope: _ConstructionRuntimeScope | None,
    ) -> object:
        def eligibility() -> ConstructionAdmissionReason:
            if (
                self._gate.binding is self._plan.gate
                and action.gate_binding_commitment == self._plan.gate_binding_commitment
                and _custody_matches(custody, action.generation)
            ):
                return _gate_reason(self._gate, self._plan)
            return ConstructionAdmissionReason.IDENTITY_DRIFT

        try:
            if self._runtime_fence is not None:
                if runtime_scope is None:
                    raise RuntimeError
                reason = self._runtime_fence.run_while_current(
                    runtime_scope,
                    eligibility,
                )
            else:
                reason = eligibility()
        except BaseException:
            reason = ConstructionAdmissionReason.UNAVAILABLE
        return evaluator.record_gate_admission(
            action,
            ConstructionGateAdmission(
                execution_id=action.execution_id,
                plan_commitment=action.plan_commitment,
                gate_binding_commitment=action.gate_binding_commitment,
                generation_commitment=action.generation.generation_commitment,
                state=_admission_state(reason),
                reason=reason,
            ),
        )

    def _evaluate_gate(
        self,
        evaluator: ConstructionFlowEvaluator,
        action: EvaluateGateAction,
        custody: _SubjectCustody | None,
        runtime_scope: _ConstructionRuntimeScope | None,
    ) -> object:
        def evaluate() -> tuple[ConstructionGateResultState, ConstructionGateVerdict | None]:
            state = ConstructionGateResultState.INVALID
            verdict: ConstructionGateVerdict | None = None
            validated = _validated_snapshot(custody, self._codec)
            if _custody_matches(custody, action.generation) and validated is not None:
                if _gate_reason(self._gate, self._plan) is not ConstructionAdmissionReason.CURRENT:
                    state = ConstructionGateResultState.UNCERTAIN
                else:
                    snapshot = _host_snapshot(custody)
                    if snapshot is not None:
                        try:
                            candidate = self._gate.adapter.evaluate(snapshot)
                            if type(candidate) is ConstructionGateVerdict:
                                verdict = candidate
                                state = ConstructionGateResultState.SUCCEEDED
                        except MemoryError, _ConstructionCustodyUnavailable:
                            state = ConstructionGateResultState.UNCERTAIN
                        except Exception:
                            state = ConstructionGateResultState.FAILED
                        except BaseException:
                            state = ConstructionGateResultState.UNCERTAIN
                    if state is ConstructionGateResultState.SUCCEEDED and not (
                        _snapshot_matches_custody(snapshot, custody)
                        and _gate_reason(self._gate, self._plan)
                        is ConstructionAdmissionReason.CURRENT
                        and _custody_matches(custody, action.generation)
                    ):
                        state = ConstructionGateResultState.UNCERTAIN
                        verdict = None
            return state, verdict

        try:
            if self._runtime_fence is not None:
                if runtime_scope is None:
                    raise RuntimeError
                state, verdict = self._runtime_fence.run_while_current(
                    runtime_scope,
                    evaluate,
                )
            else:
                state, verdict = evaluate()
        except BaseException:
            state = ConstructionGateResultState.UNCERTAIN
            verdict = None
        return evaluator.record_gate_result(
            action,
            ConstructionGateRecord(
                execution_id=action.execution_id,
                plan_commitment=action.plan_commitment,
                gate_binding_commitment=action.gate_binding_commitment,
                generation_commitment=action.generation.generation_commitment,
                state=state,
                verdict=verdict,
            ),
        )

    def _revalidate_sink(
        self,
        evaluator: ConstructionFlowEvaluator,
        action: RevalidateSinkAction,
        custody: _SubjectCustody | None,
        runtime_scope: _ConstructionRuntimeScope | None,
    ) -> object:
        def eligibility() -> ConstructionAdmissionReason:
            if (
                self._sink.binding is self._plan.sink
                and action.sink_binding_commitment == self._plan.sink_binding_commitment
                and _custody_matches(custody, action.generation)
            ):
                return _sink_reason(self._sink, self._plan)
            return ConstructionAdmissionReason.IDENTITY_DRIFT

        try:
            if self._runtime_fence is not None:
                if runtime_scope is None:
                    raise RuntimeError
                reason = self._runtime_fence.run_while_current(
                    runtime_scope,
                    eligibility,
                )
            else:
                reason = eligibility()
        except BaseException:
            reason = ConstructionAdmissionReason.UNAVAILABLE
        return evaluator.record_sink_admission(
            action,
            ConstructionSinkAdmission(
                execution_id=action.execution_id,
                plan_commitment=action.plan_commitment,
                sink_binding_commitment=action.sink_binding_commitment,
                generation_commitment=action.generation.generation_commitment,
                release_commitment=action.release_commitment,
                state=_admission_state(reason),
                reason=reason,
            ),
        )

    def _invoke_sink(
        self,
        evaluator: ConstructionFlowEvaluator,
        action: InvokeSinkAction,
        custody: _SubjectCustody | None,
        runtime_scope: _ConstructionRuntimeScope | None,
    ) -> object:
        evaluator.claim_sink_dispatch(action)
        unknown_record = _sink_record(action, ConstructionSinkState.OUTCOME_UNKNOWN)
        custody_withheld_record = _sink_record(
            action,
            ConstructionSinkState.WITHHELD,
            ConstructionWithholdReason.CUSTODY_LOST,
        )
        unavailable_withheld_record = _sink_record(
            action,
            ConstructionSinkState.WITHHELD,
            ConstructionWithholdReason.SINK_UNAVAILABLE,
        )
        try:
            stage_outcomes = evaluator.snapshot().stage_outcomes
        except BaseException:
            stage_outcomes = tuple(
                ConstructionStageOutcome(
                    ordinal=stage.selection.ordinal,
                    stage_id=stage.selection.stage_id,
                    state=ConstructionStageResultState.SUCCEEDED,
                )
                for stage in self._plan.stages
            )
        fallback = StopAction(
            outcome=ConstructionFlowOutcome(
                execution_id=action.execution_id,
                disposition=ConstructionDisposition.OUTCOME_UNKNOWN,
                withhold_reason=None,
                stage_outcomes=stage_outcomes,
            )
        )
        try:
            validated = _validated_snapshot(custody, self._codec)
        except MemoryError, _ConstructionCustodyUnavailable:
            return _record_sink_after_dispatch(
                evaluator=evaluator,
                action=action,
                record=unavailable_withheld_record,
                unknown_record=unknown_record,
                fallback=fallback,
            )
        if not _custody_matches(custody, action.generation) or validated is None:
            return _record_sink_after_dispatch(
                evaluator=evaluator,
                action=action,
                record=custody_withheld_record,
                unknown_record=unknown_record,
                fallback=fallback,
            )
        snapshot = _host_snapshot(custody)
        if snapshot is None:
            return _record_sink_after_dispatch(
                evaluator=evaluator,
                action=action,
                record=custody_withheld_record,
                unknown_record=unknown_record,
                fallback=fallback,
            )

        sink_attempted = False

        def claim_and_consume() -> _ConstructionSinkResult:
            nonlocal sink_attempted
            try:
                if getattr(self._sink.adapter, "binding", None) is not self._sink.binding:
                    return _ConstructionSinkResult(
                        ConstructionSinkState.WITHHELD,
                        ConstructionWithholdReason.SINK_IDENTITY_DRIFT,
                    )
                app_claimed = self._claims.claim_release(plan=self._plan, action=action)
            except BaseException:
                return _ConstructionSinkResult(
                    ConstructionSinkState.WITHHELD,
                    ConstructionWithholdReason.SINK_UNAVAILABLE,
                )
            if not app_claimed:
                return _ConstructionSinkResult(
                    ConstructionSinkState.WITHHELD,
                    ConstructionWithholdReason.SINK_UNAVAILABLE,
                )
            sink_attempted = True
            return self._sink.adapter.claim_and_consume(
                plan=self._plan,
                action=action,
                snapshot=snapshot,
            )

        try:
            if self._runtime_fence is not None:
                if runtime_scope is None:
                    raise RuntimeError
                candidate = self._runtime_fence.run_while_current(
                    runtime_scope,
                    claim_and_consume,
                )
            else:
                candidate = claim_and_consume()
        except BaseException:
            return _record_sink_after_dispatch(
                evaluator=evaluator,
                action=action,
                record=unknown_record if sink_attempted else unavailable_withheld_record,
                unknown_record=unknown_record,
                fallback=fallback,
            )
        try:
            postdispatch_current = (
                type(candidate) is _ConstructionSinkResult
                and _snapshot_matches_custody(snapshot, custody)
                and _custody_matches(custody, action.generation)
                and getattr(self._sink.adapter, "binding", None) is self._sink.binding
            )
        except BaseException:
            postdispatch_current = False
        record = (
            _sink_record(
                action,
                candidate.state,
                candidate.withhold_reason,
            )
            if postdispatch_current
            else unknown_record
        )
        return _record_sink_after_dispatch(
            evaluator=evaluator,
            action=action,
            record=record,
            unknown_record=unknown_record,
            fallback=fallback,
        )

    def _operator_for(self, ordinal: int) -> _BoundConstructionOperator:
        if type(ordinal) is not int or not 1 <= ordinal <= len(self._operators):
            raise ConstructionFlowTransitionError("construction operator is unavailable.")
        return self._operators[ordinal - 1]


def _prepare_construction_flow(
    *,
    plan: SealedConstructionPlan,
    execution_id: ConstructionExecutionId,
    source: _BoundConstructionSource,
    operators: tuple[_BoundConstructionOperator, ...],
    gate: _BoundConstructionGate,
    sink: _BoundConstructionSink,
    codec: _ConstructionSubjectCodec,
    claims: _ConstructionFlowClaimRegistry,
    runtime_fence: _ConstructionRuntimeFence | None = None,
) -> _PreparedConstructionFlow:
    """Validate all content-free custody before permitting source capture."""

    prepared: _PreparedConstructionFlow | None = None
    failed = False
    try:
        if (
            type(plan) is not SealedConstructionPlan
            or type(execution_id) is not ConstructionExecutionId
            or type(source) is not _BoundConstructionSource
            or type(operators) is not tuple
            or any(type(operator) is not _BoundConstructionOperator for operator in operators)
            or type(gate) is not _BoundConstructionGate
            or type(sink) is not _BoundConstructionSink
            or type(claims) is not _ConstructionFlowClaimRegistry
            or plan.initiator.kind is not ConstructionInitiatorKind.HOST
        ):
            raise ValueError
        ConstructionPlanPolicy.require_ready(plan)
        if (
            source.binding is not plan.source
            or gate.binding is not plan.gate
            or sink.binding is not plan.sink
            or not _codec_current(codec, plan)
            or len(operators) != len(plan.stages)
        ):
            raise ValueError
        selected_runtime_fence = runtime_fence
        if runtime_fence is not None and type(runtime_fence) is not _ConstructionRuntimeFence:
            raise ValueError
        if operators:
            operator_runtime_fence = operators[0]._runtime_fence
            if type(operator_runtime_fence) is not _ConstructionRuntimeFence:
                raise ValueError
            if selected_runtime_fence is None:
                selected_runtime_fence = operator_runtime_fence
            elif selected_runtime_fence is not operator_runtime_fence:
                raise ValueError
        if selected_runtime_fence is not None and not selected_runtime_fence.static_current():
            raise ValueError
        for stage, operator in zip(plan.stages, operators, strict=True):
            if (
                operator.plan is not plan
                or operator.stage is not stage
                or operator.codec is not codec
                or operator._runtime_fence is not selected_runtime_fence
                or _revalidate_construction_operator_binding(
                    operator,
                    phase=_ConstructionAuthorityPhase.PREPARATION,
                )
                is not ConstructionAdmissionReason.CURRENT
            ):
                raise ValueError
        if (
            _source_reason(source, plan) is not ConstructionAdmissionReason.CURRENT
            or _gate_reason(gate, plan) is not ConstructionAdmissionReason.CURRENT
            or _sink_reason(sink, plan) is not ConstructionAdmissionReason.CURRENT
        ):
            raise ValueError
        prepared = _PreparedConstructionFlow(
            plan=plan,
            execution_id=execution_id,
            source=source,
            operators=operators,
            gate=gate,
            sink=sink,
            codec=codec,
            claims=claims,
            runtime_fence=selected_runtime_fence,
        )
    except BaseException:
        failed = True
    if failed or prepared is None:
        raise ConstructionFlowPreparationUnavailable
    return prepared
