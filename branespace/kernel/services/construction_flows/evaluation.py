"""One-shot, payload-blind evaluator for ADR-124 construction flows."""

from __future__ import annotations

from threading import Lock

from branespace.kernel.domain.construction_flows.executions import (
    CaptureSourceAction,
    ConstructionFlowAction,
    ConstructionFlowOutcome,
    ConstructionFlowSnapshot,
    ConstructionGateAdmission,
    ConstructionGateRecord,
    ConstructionGenerationRef,
    ConstructionSinkAdmission,
    ConstructionSinkRecord,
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
    approved_release_commitment,
    execution_commitment,
    gate_result_commitment,
    generation_commitment,
)
from branespace.kernel.domain.construction_flows.plans import SealedConstructionPlan
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionAdmissionState,
    ConstructionDisposition,
    ConstructionExecutionId,
    ConstructionExecutionState,
    ConstructionFlowTransitionError,
    ConstructionFlowValidationError,
    ConstructionGateResultState,
    ConstructionGateVerdict,
    ConstructionSinkState,
    ConstructionSourceFailure,
    ConstructionStageResultState,
    ConstructionWithholdReason,
    Sha256Digest,
    require_exact_type,
)

from .planning import ConstructionPlanPolicy


class ConstructionFlowEvaluator:
    """Advance one exact plan through closed host-coordinated steps exactly once."""

    __slots__ = (
        "_action_claimed",
        "_current_action",
        "_current_generation",
        "_execution_commitment",
        "_execution_id",
        "_gate_result_commitment",
        "_lock",
        "_outcome",
        "_plan",
        "_release_commitment",
        "_sink_dispatch_claimed",
        "_stage_index",
        "_stage_outcomes",
        "_state",
    )

    def __init__(
        self,
        *,
        plan: SealedConstructionPlan,
        execution_id: ConstructionExecutionId,
    ) -> None:
        require_exact_type("plan", plan, SealedConstructionPlan)
        require_exact_type("execution_id", execution_id, ConstructionExecutionId)
        ConstructionPlanPolicy.require_ready(plan)
        self._lock = Lock()
        self._plan = plan
        self._execution_id = execution_id
        self._state = ConstructionExecutionState.AWAITING_SOURCE
        self._stage_index = 0
        self._stage_outcomes: list[ConstructionStageOutcome] = []
        self._current_generation: ConstructionGenerationRef | None = None
        self._execution_commitment: Sha256Digest | None = None
        self._gate_result_commitment: Sha256Digest | None = None
        self._release_commitment: Sha256Digest | None = None
        self._sink_dispatch_claimed = False
        self._outcome: ConstructionFlowOutcome | None = None
        self._current_action: ConstructionFlowAction = CaptureSourceAction(
            execution_id=execution_id,
            plan_commitment=plan.plan_commitment,
            source_binding_commitment=plan.source_binding_commitment,
            source_contract=plan.source.source_contract,
            subject_contract=plan.subject_contract,
        )
        self._action_claimed = False

    @classmethod
    def open(
        cls,
        *,
        plan: SealedConstructionPlan,
        execution_id: ConstructionExecutionId,
    ) -> ConstructionFlowEvaluator:
        return cls(plan=plan, execution_id=execution_id)

    def next_action(self) -> ConstructionFlowAction:
        """Atomically issue the current nonterminal action at most once."""

        with self._lock:
            if type(self._current_action) is StopAction:
                return self._current_action
            return self._issue_current_action()

    def snapshot(self) -> ConstructionFlowSnapshot:
        with self._lock:
            next_stage_ordinal = None
            if self._state in {
                ConstructionExecutionState.AWAITING_STAGE_REVALIDATION,
                ConstructionExecutionState.AWAITING_STAGE_RESULT,
            }:
                next_stage_ordinal = self._plan.stages[self._stage_index].selection.ordinal
            current_generation_ordinal = (
                None if self._current_generation is None else self._current_generation.ordinal
            )
            return ConstructionFlowSnapshot(
                execution_id=self._execution_id,
                state=self._state,
                next_stage_ordinal=next_stage_ordinal,
                current_generation_ordinal=current_generation_ordinal,
                stage_outcomes=tuple(self._stage_outcomes),
                outcome=self._outcome,
            )

    def record_source(
        self,
        action: CaptureSourceAction,
        record: ConstructionSourceRecord,
    ) -> ConstructionFlowAction:
        with self._lock:
            self._require_current_action(action, CaptureSourceAction)
            require_exact_type("record", record, ConstructionSourceRecord)
            if not self._source_record_matches(record):
                return self._finish_withheld(ConstructionWithholdReason.CUSTODY_LOST)
            if record.subject_contract != self._plan.subject_contract:
                return self._finish_withheld(ConstructionWithholdReason.SOURCE_INVALID)

            execution_seal = execution_commitment(self._plan, record)
            generation_seal = generation_commitment(
                execution_id=self._execution_id,
                execution_commitment=execution_seal,
                ordinal=0,
                subject_contract=record.subject_contract,
                subject_commitment=record.subject_commitment,
                predecessor_commitment=None,
                producing_stage_commitment=None,
            )
            self._execution_commitment = execution_seal
            self._current_generation = ConstructionGenerationRef(
                execution_id=self._execution_id,
                execution_commitment=execution_seal,
                ordinal=0,
                subject_contract=record.subject_contract,
                subject_commitment=record.subject_commitment,
                predecessor_commitment=None,
                producing_stage_commitment=None,
                generation_commitment=generation_seal,
            )
            return self._advance_from_generation()

    def record_source_failure(
        self,
        action: CaptureSourceAction,
        failure: ConstructionSourceFailure,
    ) -> ConstructionFlowAction:
        with self._lock:
            self._require_current_action(action, CaptureSourceAction)
            if type(failure) is not ConstructionSourceFailure:
                raise ConstructionFlowValidationError(
                    "failure must be a ConstructionSourceFailure."
                )
            return self._finish_withheld(_SOURCE_FAILURE_REASONS[failure])

    def record_stage_admission(
        self,
        action: RevalidateStageAction,
        admission: ConstructionStageAdmission,
    ) -> ConstructionFlowAction:
        with self._lock:
            self._require_current_action(action, RevalidateStageAction)
            require_exact_type("admission", admission, ConstructionStageAdmission)
            stage = self._current_stage()
            generation = self._require_current_generation()
            if not _stage_admission_matches(
                admission,
                execution_id=self._execution_id,
                plan_commitment=self._plan.plan_commitment,
                stage_commitment=stage.binding_commitment,
                generation_commitment=generation.generation_commitment,
            ):
                return self._finish_withheld(ConstructionWithholdReason.OPERATOR_IDENTITY_DRIFT)
            if admission.state is ConstructionAdmissionState.WITHHELD:
                return self._finish_withheld(_stage_admission_reason(admission.reason))

            return self._install_and_issue(
                ConstructionExecutionState.AWAITING_STAGE_RESULT,
                InvokeStageAction(
                    execution_id=self._execution_id,
                    plan_commitment=self._plan.plan_commitment,
                    stage=stage,
                    input_generation=generation,
                ),
            )

    def record_stage_result(
        self,
        action: InvokeStageAction,
        record: ConstructionStageRecord,
    ) -> ConstructionFlowAction:
        with self._lock:
            self._require_current_action(action, InvokeStageAction)
            require_exact_type("record", record, ConstructionStageRecord)
            stage = self._current_stage()
            generation = self._require_current_generation()
            if not _stage_record_matches(
                record,
                execution_id=self._execution_id,
                plan_commitment=self._plan.plan_commitment,
                stage_commitment=stage.binding_commitment,
                generation_commitment=generation.generation_commitment,
            ):
                self._append_stage_outcome(ConstructionStageResultState.INVALID)
                return self._finish_withheld(ConstructionWithholdReason.OPERATOR_INVALID)

            if record.state is not ConstructionStageResultState.SUCCEEDED:
                self._append_stage_outcome(record.state)
                return self._finish_withheld(_STAGE_RESULT_REASONS[record.state])
            if record.output_subject_contract != self._plan.subject_contract:
                self._append_stage_outcome(ConstructionStageResultState.INVALID)
                return self._finish_withheld(ConstructionWithholdReason.OPERATOR_INVALID)

            output_commitment = record.output_subject_commitment
            if type(output_commitment) is not Sha256Digest:
                self._append_stage_outcome(ConstructionStageResultState.INVALID)
                return self._finish_withheld(ConstructionWithholdReason.OPERATOR_INVALID)
            execution_seal = self._require_execution_commitment()
            generation_seal = generation_commitment(
                execution_id=self._execution_id,
                execution_commitment=execution_seal,
                ordinal=generation.ordinal + 1,
                subject_contract=self._plan.subject_contract,
                subject_commitment=output_commitment,
                predecessor_commitment=generation.generation_commitment,
                producing_stage_commitment=stage.binding_commitment,
            )
            self._current_generation = ConstructionGenerationRef(
                execution_id=self._execution_id,
                execution_commitment=execution_seal,
                ordinal=generation.ordinal + 1,
                subject_contract=self._plan.subject_contract,
                subject_commitment=output_commitment,
                predecessor_commitment=generation.generation_commitment,
                producing_stage_commitment=stage.binding_commitment,
                generation_commitment=generation_seal,
            )
            self._append_stage_outcome(ConstructionStageResultState.SUCCEEDED)
            self._stage_index += 1
            return self._advance_from_generation()

    def record_gate_admission(
        self,
        action: RevalidateGateAction,
        admission: ConstructionGateAdmission,
    ) -> ConstructionFlowAction:
        with self._lock:
            self._require_current_action(action, RevalidateGateAction)
            require_exact_type("admission", admission, ConstructionGateAdmission)
            generation = self._require_current_generation()
            if not _gate_admission_matches(
                admission,
                execution_id=self._execution_id,
                plan_commitment=self._plan.plan_commitment,
                gate_commitment=self._plan.gate_binding_commitment,
                generation_commitment=generation.generation_commitment,
            ):
                return self._finish_withheld(ConstructionWithholdReason.GATE_IDENTITY_DRIFT)
            if admission.state is ConstructionAdmissionState.WITHHELD:
                return self._finish_withheld(_gate_admission_reason(admission.reason))

            return self._install_and_issue(
                ConstructionExecutionState.AWAITING_GATE_RESULT,
                EvaluateGateAction(
                    execution_id=self._execution_id,
                    plan_commitment=self._plan.plan_commitment,
                    gate_binding_commitment=self._plan.gate_binding_commitment,
                    generation=generation,
                ),
            )

    def record_gate_result(
        self,
        action: EvaluateGateAction,
        record: ConstructionGateRecord,
    ) -> ConstructionFlowAction:
        with self._lock:
            self._require_current_action(action, EvaluateGateAction)
            require_exact_type("record", record, ConstructionGateRecord)
            generation = self._require_current_generation()
            if not _gate_record_matches(
                record,
                execution_id=self._execution_id,
                plan_commitment=self._plan.plan_commitment,
                gate_commitment=self._plan.gate_binding_commitment,
                generation_commitment=generation.generation_commitment,
            ):
                return self._finish_withheld(ConstructionWithholdReason.GATE_INVALID)
            if record.state is not ConstructionGateResultState.SUCCEEDED:
                return self._finish_withheld(_GATE_RESULT_REASONS[record.state])
            if record.verdict is ConstructionGateVerdict.DENY:
                return self._finish_withheld(ConstructionWithholdReason.GATE_DENIED)
            if record.verdict is ConstructionGateVerdict.REQUIRE_APPROVAL:
                return self._finish_withheld(ConstructionWithholdReason.APPROVAL_REQUIRED)
            if record.verdict is not ConstructionGateVerdict.ALLOW:
                return self._finish_withheld(ConstructionWithholdReason.GATE_INVALID)

            gate_seal = gate_result_commitment(record)
            execution_seal = self._require_execution_commitment()
            release_seal = approved_release_commitment(
                execution_id=self._execution_id,
                plan_commitment=self._plan.plan_commitment,
                execution_commitment=execution_seal,
                generation_commitment=generation.generation_commitment,
                gate_result_commitment=gate_seal,
                sink_binding_commitment=self._plan.sink_binding_commitment,
            )
            self._gate_result_commitment = gate_seal
            self._release_commitment = release_seal
            return self._install_and_issue(
                ConstructionExecutionState.AWAITING_SINK_REVALIDATION,
                RevalidateSinkAction(
                    execution_id=self._execution_id,
                    plan_commitment=self._plan.plan_commitment,
                    execution_commitment=execution_seal,
                    generation=generation,
                    gate_result_commitment=gate_seal,
                    sink_binding_commitment=self._plan.sink_binding_commitment,
                    release_commitment=release_seal,
                ),
            )

    def record_sink_admission(
        self,
        action: RevalidateSinkAction,
        admission: ConstructionSinkAdmission,
    ) -> ConstructionFlowAction:
        """Admit the exact sink and issue one pending sink action."""

        with self._lock:
            self._require_current_action(action, RevalidateSinkAction)
            require_exact_type("admission", admission, ConstructionSinkAdmission)
            generation = self._require_current_generation()
            release_seal = self._require_release_commitment()
            if not _sink_admission_matches(
                admission,
                execution_id=self._execution_id,
                plan_commitment=self._plan.plan_commitment,
                sink_commitment=self._plan.sink_binding_commitment,
                generation_commitment=generation.generation_commitment,
                release_commitment=release_seal,
            ):
                return self._finish_withheld(ConstructionWithholdReason.SINK_IDENTITY_DRIFT)
            if admission.state is ConstructionAdmissionState.WITHHELD:
                return self._finish_withheld(_sink_admission_reason(admission.reason))

            self._sink_dispatch_claimed = False
            return self._install_and_issue(
                ConstructionExecutionState.AWAITING_SINK_RESULT,
                InvokeSinkAction(
                    execution_id=self._execution_id,
                    plan_commitment=self._plan.plan_commitment,
                    execution_commitment=self._require_execution_commitment(),
                    generation=generation,
                    gate_result_commitment=self._require_gate_result_commitment(),
                    sink_binding_commitment=self._plan.sink_binding_commitment,
                    release_commitment=release_seal,
                ),
            )

    def claim_sink_dispatch(self, action: InvokeSinkAction) -> None:
        """Reserve one evaluator attempt; this is not the destination sink claim."""

        with self._lock:
            self._require_current_action(action, InvokeSinkAction)
            if self._sink_dispatch_claimed:
                raise ConstructionFlowTransitionError(
                    "construction sink dispatch has already been claimed."
                )
            self._sink_dispatch_claimed = True

    def record_sink_result(
        self,
        action: InvokeSinkAction,
        record: ConstructionSinkRecord,
    ) -> ConstructionFlowAction:
        with self._lock:
            self._require_current_action(action, InvokeSinkAction)
            if not self._sink_dispatch_claimed:
                raise ConstructionFlowTransitionError(
                    "construction sink dispatch has not been claimed."
                )
            require_exact_type("record", record, ConstructionSinkRecord)
            generation = self._require_current_generation()
            release_seal = self._require_release_commitment()
            if not _sink_record_matches(
                record,
                execution_id=self._execution_id,
                plan_commitment=self._plan.plan_commitment,
                sink_commitment=self._plan.sink_binding_commitment,
                generation_commitment=generation.generation_commitment,
                release_commitment=release_seal,
            ):
                return self._finish(ConstructionDisposition.OUTCOME_UNKNOWN)
            if record.state is ConstructionSinkState.SUCCEEDED:
                return self._finish(ConstructionDisposition.SUCCEEDED)
            if record.state is ConstructionSinkState.WITHHELD:
                reason = record.withhold_reason
                if type(reason) is not ConstructionWithholdReason:
                    return self._finish(ConstructionDisposition.OUTCOME_UNKNOWN)
                return self._finish_withheld(reason)
            if record.state is ConstructionSinkState.FAILED:
                return self._finish(ConstructionDisposition.SINK_FAILED)
            return self._finish(ConstructionDisposition.OUTCOME_UNKNOWN)

    def _source_record_matches(self, record: ConstructionSourceRecord) -> bool:
        return (
            record.execution_id == self._execution_id
            and record.plan_commitment == self._plan.plan_commitment
            and record.source_binding_commitment == self._plan.source_binding_commitment
        )

    def _advance_from_generation(self) -> ConstructionFlowAction:
        generation = self._require_current_generation()
        if self._stage_index < len(self._plan.stages):
            return self._install_and_issue(
                ConstructionExecutionState.AWAITING_STAGE_REVALIDATION,
                RevalidateStageAction(
                    execution_id=self._execution_id,
                    plan_commitment=self._plan.plan_commitment,
                    stage=self._current_stage(),
                    input_generation=generation,
                ),
            )
        return self._install_and_issue(
            ConstructionExecutionState.AWAITING_GATE_REVALIDATION,
            RevalidateGateAction(
                execution_id=self._execution_id,
                plan_commitment=self._plan.plan_commitment,
                gate_binding_commitment=self._plan.gate_binding_commitment,
                generation=generation,
            ),
        )

    def _append_stage_outcome(self, state: ConstructionStageResultState) -> None:
        stage = self._current_stage()
        self._stage_outcomes.append(
            ConstructionStageOutcome(
                ordinal=stage.selection.ordinal,
                stage_id=stage.selection.stage_id,
                state=state,
            )
        )

    def _finish_withheld(self, reason: ConstructionWithholdReason) -> StopAction:
        return self._finish(ConstructionDisposition.WITHHELD, reason)

    def _finish(
        self,
        disposition: ConstructionDisposition,
        withhold_reason: ConstructionWithholdReason | None = None,
    ) -> StopAction:
        outcome = ConstructionFlowOutcome(
            execution_id=self._execution_id,
            disposition=disposition,
            withhold_reason=withhold_reason,
            stage_outcomes=tuple(self._stage_outcomes),
        )
        self._outcome = outcome
        self._state = _TERMINAL_STATES[disposition]
        self._current_action = StopAction(outcome=outcome)
        self._action_claimed = True
        return self._current_action

    def _require_current_action(self, supplied: object, expected_type: type[object]) -> None:
        if (
            type(supplied) is not expected_type
            or supplied is not self._current_action
            or not self._action_claimed
        ):
            raise ConstructionFlowTransitionError(
                "construction action is stale, forged, or out of order."
            )

    def _install_and_issue(
        self,
        state: ConstructionExecutionState,
        action: ConstructionFlowAction,
    ) -> ConstructionFlowAction:
        self._state = state
        self._current_action = action
        self._action_claimed = False
        return self._issue_current_action()

    def _issue_current_action(self) -> ConstructionFlowAction:
        if self._action_claimed:
            raise ConstructionFlowTransitionError("construction action has already been issued.")
        self._action_claimed = True
        return self._current_action

    def _current_stage(self):
        if self._stage_index >= len(self._plan.stages):
            raise ConstructionFlowTransitionError("no construction stage is pending.")
        return self._plan.stages[self._stage_index]

    def _require_current_generation(self) -> ConstructionGenerationRef:
        if type(self._current_generation) is not ConstructionGenerationRef:
            raise ConstructionFlowTransitionError("no construction generation is in custody.")
        return self._current_generation

    def _require_execution_commitment(self) -> Sha256Digest:
        if type(self._execution_commitment) is not Sha256Digest:
            raise ConstructionFlowTransitionError("execution commitment is unavailable.")
        return self._execution_commitment

    def _require_gate_result_commitment(self) -> Sha256Digest:
        if type(self._gate_result_commitment) is not Sha256Digest:
            raise ConstructionFlowTransitionError("gate result commitment is unavailable.")
        return self._gate_result_commitment

    def _require_release_commitment(self) -> Sha256Digest:
        if type(self._release_commitment) is not Sha256Digest:
            raise ConstructionFlowTransitionError("approved release is unavailable.")
        return self._release_commitment


def _stage_admission_matches(
    admission: ConstructionStageAdmission,
    *,
    execution_id: ConstructionExecutionId,
    plan_commitment: Sha256Digest,
    stage_commitment: Sha256Digest,
    generation_commitment: Sha256Digest,
) -> bool:
    return (
        admission.execution_id == execution_id
        and admission.plan_commitment == plan_commitment
        and admission.stage_binding_commitment == stage_commitment
        and admission.input_generation_commitment == generation_commitment
    )


def _stage_record_matches(
    record: ConstructionStageRecord,
    *,
    execution_id: ConstructionExecutionId,
    plan_commitment: Sha256Digest,
    stage_commitment: Sha256Digest,
    generation_commitment: Sha256Digest,
) -> bool:
    return (
        record.execution_id == execution_id
        and record.plan_commitment == plan_commitment
        and record.stage_binding_commitment == stage_commitment
        and record.input_generation_commitment == generation_commitment
    )


def _gate_admission_matches(
    admission: ConstructionGateAdmission,
    *,
    execution_id: ConstructionExecutionId,
    plan_commitment: Sha256Digest,
    gate_commitment: Sha256Digest,
    generation_commitment: Sha256Digest,
) -> bool:
    return (
        admission.execution_id == execution_id
        and admission.plan_commitment == plan_commitment
        and admission.gate_binding_commitment == gate_commitment
        and admission.generation_commitment == generation_commitment
    )


def _gate_record_matches(
    record: ConstructionGateRecord,
    *,
    execution_id: ConstructionExecutionId,
    plan_commitment: Sha256Digest,
    gate_commitment: Sha256Digest,
    generation_commitment: Sha256Digest,
) -> bool:
    return (
        record.execution_id == execution_id
        and record.plan_commitment == plan_commitment
        and record.gate_binding_commitment == gate_commitment
        and record.generation_commitment == generation_commitment
    )


def _sink_admission_matches(
    admission: ConstructionSinkAdmission,
    *,
    execution_id: ConstructionExecutionId,
    plan_commitment: Sha256Digest,
    sink_commitment: Sha256Digest,
    generation_commitment: Sha256Digest,
    release_commitment: Sha256Digest,
) -> bool:
    return (
        admission.execution_id == execution_id
        and admission.plan_commitment == plan_commitment
        and admission.sink_binding_commitment == sink_commitment
        and admission.generation_commitment == generation_commitment
        and admission.release_commitment == release_commitment
    )


def _sink_record_matches(
    record: ConstructionSinkRecord,
    *,
    execution_id: ConstructionExecutionId,
    plan_commitment: Sha256Digest,
    sink_commitment: Sha256Digest,
    generation_commitment: Sha256Digest,
    release_commitment: Sha256Digest,
) -> bool:
    return (
        record.execution_id == execution_id
        and record.plan_commitment == plan_commitment
        and record.sink_binding_commitment == sink_commitment
        and record.generation_commitment == generation_commitment
        and record.release_commitment == release_commitment
    )


def _stage_admission_reason(reason: ConstructionAdmissionReason) -> ConstructionWithholdReason:
    return {
        ConstructionAdmissionReason.IDENTITY_DRIFT: (
            ConstructionWithholdReason.OPERATOR_IDENTITY_DRIFT
        ),
        ConstructionAdmissionReason.AUTHORITY_DENIED: (
            ConstructionWithholdReason.OPERATOR_AUTHORITY_DENIED
        ),
        ConstructionAdmissionReason.UNAVAILABLE: ConstructionWithholdReason.OPERATOR_UNAVAILABLE,
    }[reason]


def _gate_admission_reason(reason: ConstructionAdmissionReason) -> ConstructionWithholdReason:
    return {
        ConstructionAdmissionReason.IDENTITY_DRIFT: ConstructionWithholdReason.GATE_IDENTITY_DRIFT,
        ConstructionAdmissionReason.AUTHORITY_DENIED: (
            ConstructionWithholdReason.GATE_AUTHORITY_DENIED
        ),
        ConstructionAdmissionReason.UNAVAILABLE: ConstructionWithholdReason.GATE_UNAVAILABLE,
    }[reason]


def _sink_admission_reason(reason: ConstructionAdmissionReason) -> ConstructionWithholdReason:
    return {
        ConstructionAdmissionReason.IDENTITY_DRIFT: ConstructionWithholdReason.SINK_IDENTITY_DRIFT,
        ConstructionAdmissionReason.AUTHORITY_DENIED: (
            ConstructionWithholdReason.SINK_AUTHORITY_DENIED
        ),
        ConstructionAdmissionReason.UNAVAILABLE: ConstructionWithholdReason.SINK_UNAVAILABLE,
    }[reason]


_SOURCE_FAILURE_REASONS = {
    ConstructionSourceFailure.FAILED: ConstructionWithholdReason.SOURCE_FAILED,
    ConstructionSourceFailure.INVALID: ConstructionWithholdReason.SOURCE_INVALID,
    ConstructionSourceFailure.CUSTODY_LOST: ConstructionWithholdReason.CUSTODY_LOST,
    ConstructionSourceFailure.UNCERTAIN: ConstructionWithholdReason.SOURCE_UNCERTAIN,
}

_STAGE_RESULT_REASONS = {
    ConstructionStageResultState.FAILED: ConstructionWithholdReason.OPERATOR_FAILED,
    ConstructionStageResultState.INVALID: ConstructionWithholdReason.OPERATOR_INVALID,
    ConstructionStageResultState.UNCERTAIN: ConstructionWithholdReason.OPERATOR_UNCERTAIN,
}

_GATE_RESULT_REASONS = {
    ConstructionGateResultState.FAILED: ConstructionWithholdReason.GATE_FAILED,
    ConstructionGateResultState.INVALID: ConstructionWithholdReason.GATE_INVALID,
    ConstructionGateResultState.UNCERTAIN: ConstructionWithholdReason.GATE_UNCERTAIN,
}

_TERMINAL_STATES = {
    ConstructionDisposition.SUCCEEDED: ConstructionExecutionState.SUCCEEDED,
    ConstructionDisposition.WITHHELD: ConstructionExecutionState.WITHHELD,
    ConstructionDisposition.SINK_FAILED: ConstructionExecutionState.SINK_FAILED,
    ConstructionDisposition.OUTCOME_UNKNOWN: ConstructionExecutionState.OUTCOME_UNKNOWN,
}
