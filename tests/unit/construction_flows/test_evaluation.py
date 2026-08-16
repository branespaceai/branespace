from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Lock

from branespace.kernel.domain.construction_flows.executions import (
    CaptureSourceAction,
    ConstructionGateAdmission,
    ConstructionGateRecord,
    ConstructionSinkAdmission,
    ConstructionSinkRecord,
    ConstructionSourceRecord,
    ConstructionStageAdmission,
    ConstructionStageRecord,
    EvaluateGateAction,
    InvokeSinkAction,
    InvokeStageAction,
    RevalidateGateAction,
    RevalidateSinkAction,
    RevalidateStageAction,
    StopAction,
)
from branespace.kernel.domain.construction_flows.plans import (
    SealedConstructionPlan,
    SealedConstructionStage,
    gate_binding_commitment,
    initiator_binding_commitment,
    sealed_plan_commitment,
    sink_binding_commitment,
    source_binding_commitment,
    stage_binding_commitment,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionAdmissionState,
    ConstructionDisposition,
    ConstructionExecutionId,
    ConstructionExecutionState,
    ConstructionFailurePolicy,
    ConstructionFlowTransitionError,
    ConstructionFlowValidationError,
    ConstructionGateResultState,
    ConstructionGateVerdict,
    ConstructionSinkState,
    ConstructionStageResultState,
    ConstructionWithholdReason,
)
from branespace.kernel.services.construction_flows.evaluation import ConstructionFlowEvaluator

from .fixtures import SUBJECT, digest, make_plan, make_request


class ConstructionFlowEvaluatorTests(unittest.TestCase):
    def test_two_stage_flow_creates_immutable_generations_and_releases_only_after_gate(
        self,
    ) -> None:
        evaluator = ConstructionFlowEvaluator.open(
            plan=make_plan(stage_count=2),
            execution_id=ConstructionExecutionId("execution:happy-001"),
        )

        source_action = evaluator.next_action()
        self.assertIs(type(source_action), CaptureSourceAction)
        action = _record_source(evaluator, source_action, "subject-x0")
        self.assertIs(type(action), RevalidateStageAction)
        self.assertEqual(action.input_generation.ordinal, 0)
        x0_commitment = action.input_generation.generation_commitment

        action = _admit_stage(evaluator, action)
        self.assertIs(type(action), InvokeStageAction)
        action = _record_stage(evaluator, action, "subject-x1")
        self.assertIs(type(action), RevalidateStageAction)
        self.assertEqual(action.input_generation.ordinal, 1)
        self.assertEqual(action.input_generation.predecessor_commitment, x0_commitment)
        x1_commitment = action.input_generation.generation_commitment
        self.assertNotEqual(x1_commitment, x0_commitment)

        action = _admit_stage(evaluator, action)
        action = _record_stage(evaluator, action, "subject-x2")
        self.assertIs(type(action), RevalidateGateAction)
        self.assertEqual(action.generation.ordinal, 2)
        self.assertEqual(action.generation.predecessor_commitment, x1_commitment)

        action = _admit_gate(evaluator, action)
        self.assertIs(type(action), EvaluateGateAction)
        action = _record_gate(evaluator, action, ConstructionGateVerdict.ALLOW)
        self.assertIs(type(action), RevalidateSinkAction)

        action = _admit_sink(evaluator, action)
        self.assertIs(type(action), InvokeSinkAction)
        evaluator.claim_sink_dispatch(action)
        action = _record_sink(evaluator, action, ConstructionSinkState.SUCCEEDED)
        self.assertIs(type(action), StopAction)
        self.assertIs(action.outcome.disposition, ConstructionDisposition.SUCCEEDED)
        self.assertEqual(
            tuple(outcome.state for outcome in action.outcome.stage_outcomes),
            (
                ConstructionStageResultState.SUCCEEDED,
                ConstructionStageResultState.SUCCEEDED,
            ),
        )
        self.assertIs(evaluator.snapshot().state, ConstructionExecutionState.SUCCEEDED)

    def test_zero_stage_flow_still_requires_the_gate(self) -> None:
        evaluator = ConstructionFlowEvaluator.open(
            plan=make_plan(stage_count=0, source_supports_port=False),
            execution_id=ConstructionExecutionId("execution:zero-stage"),
        )

        action = _record_source(evaluator, evaluator.next_action(), "raw-x0")

        self.assertIs(type(action), RevalidateGateAction)
        self.assertEqual(action.generation.ordinal, 0)
        self.assertIs(
            evaluator.snapshot().state,
            ConstructionExecutionState.AWAITING_GATE_REVALIDATION,
        )

    def test_required_stage_failure_withholds_without_raw_or_predecessor_fallback(self) -> None:
        evaluator = ConstructionFlowEvaluator.open(
            plan=make_plan(stage_count=2),
            execution_id=ConstructionExecutionId("execution:stage-failure"),
        )
        action = _record_source(evaluator, evaluator.next_action(), "raw-x0")
        action = _admit_stage(evaluator, action)
        failed_record = ConstructionStageRecord(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            stage_binding_commitment=action.stage.binding_commitment,
            input_generation_commitment=action.input_generation.generation_commitment,
            state=ConstructionStageResultState.FAILED,
        )

        stopped = evaluator.record_stage_result(action, failed_record)

        self.assertIs(type(stopped), StopAction)
        self.assertIs(stopped.outcome.disposition, ConstructionDisposition.WITHHELD)
        self.assertIs(
            stopped.outcome.withhold_reason,
            ConstructionWithholdReason.OPERATOR_FAILED,
        )
        self.assertNotIsInstance(evaluator.next_action(), RevalidateGateAction)
        with self.assertRaises(ConstructionFlowTransitionError):
            evaluator.record_stage_result(action, failed_record)

    def test_invalid_stage_output_binding_fails_closed_after_the_attempt(self) -> None:
        evaluator = ConstructionFlowEvaluator.open(
            plan=make_plan(stage_count=1),
            execution_id=ConstructionExecutionId("execution:invalid-stage-record"),
        )
        action = _record_source(evaluator, evaluator.next_action(), "raw-x0")
        action = _admit_stage(evaluator, action)
        record = ConstructionStageRecord(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            stage_binding_commitment=action.stage.binding_commitment,
            input_generation_commitment=digest("wrong-input-generation"),
            state=ConstructionStageResultState.SUCCEEDED,
            output_subject_contract=SUBJECT,
            output_subject_commitment=digest("candidate-x1"),
        )

        stopped = evaluator.record_stage_result(action, record)

        self.assertIs(stopped.outcome.disposition, ConstructionDisposition.WITHHELD)
        self.assertIs(
            stopped.outcome.withhold_reason,
            ConstructionWithholdReason.OPERATOR_INVALID,
        )
        self.assertIs(
            stopped.outcome.stage_outcomes[0].state,
            ConstructionStageResultState.INVALID,
        )

    def test_gate_deny_and_approval_required_never_create_a_sink_action(self) -> None:
        for verdict, reason in (
            (ConstructionGateVerdict.DENY, ConstructionWithholdReason.GATE_DENIED),
            (
                ConstructionGateVerdict.REQUIRE_APPROVAL,
                ConstructionWithholdReason.APPROVAL_REQUIRED,
            ),
        ):
            with self.subTest(verdict=verdict.value):
                evaluator = ConstructionFlowEvaluator.open(
                    plan=make_plan(stage_count=0),
                    execution_id=ConstructionExecutionId(f"execution:gate-{verdict.value}"),
                )
                action = _record_source(evaluator, evaluator.next_action(), "raw-x0")
                action = _admit_gate(evaluator, action)

                stopped = _record_gate(evaluator, action, verdict)

                self.assertIs(type(stopped), StopAction)
                self.assertIs(stopped.outcome.withhold_reason, reason)
                self.assertNotIsInstance(evaluator.next_action(), RevalidateSinkAction)

    def test_sink_claim_is_atomic_and_outcome_unknown_consumes_it_forever(self) -> None:
        evaluator = ConstructionFlowEvaluator.open(
            plan=make_plan(stage_count=0),
            execution_id=ConstructionExecutionId("execution:concurrent-claim"),
        )
        action = _record_source(evaluator, evaluator.next_action(), "raw-x0")
        action = _admit_gate(evaluator, action)
        sink_revalidation = _record_gate(evaluator, action, ConstructionGateVerdict.ALLOW)
        sink_action = evaluator.record_sink_admission(
            sink_revalidation,
            _sink_admission(sink_revalidation),
        )
        self.assertIs(type(sink_action), InvokeSinkAction)
        forged = InvokeSinkAction(
            execution_id=sink_action.execution_id,
            plan_commitment=sink_action.plan_commitment,
            execution_commitment=sink_action.execution_commitment,
            generation=sink_action.generation,
            gate_result_commitment=sink_action.gate_result_commitment,
            sink_binding_commitment=sink_action.sink_binding_commitment,
            release_commitment=sink_action.release_commitment,
        )
        self.assertEqual(forged, sink_action)
        self.assertIsNot(forged, sink_action)
        with self.assertRaises(ConstructionFlowTransitionError) as forged_failure:
            evaluator.claim_sink_dispatch(forged)
        self.assertEqual(
            str(forged_failure.exception),
            "construction action is stale, forged, or out of order.",
        )
        with self.assertRaises(ConstructionFlowTransitionError):
            _record_sink(evaluator, sink_action, ConstructionSinkState.SUCCEEDED)

        barrier = Barrier(2)
        dispatch_lock = Lock()
        dispatch_count = 0

        def claim() -> object:
            nonlocal dispatch_count
            barrier.wait()
            try:
                evaluator.claim_sink_dispatch(sink_action)
                with dispatch_lock:
                    dispatch_count += 1
                return sink_action
            except ConstructionFlowTransitionError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = tuple(executor.map(lambda _: claim(), range(2)))

        claims = tuple(result for result in results if type(result) is InvokeSinkAction)
        rejected = tuple(
            result for result in results if type(result) is ConstructionFlowTransitionError
        )
        self.assertEqual(len(claims), 1)
        self.assertEqual(len(rejected), 1)
        self.assertEqual(dispatch_count, 1)
        with self.assertRaises(ConstructionFlowTransitionError):
            evaluator.next_action()

        stopped = _record_sink(evaluator, sink_action, ConstructionSinkState.OUTCOME_UNKNOWN)
        self.assertIs(stopped.outcome.disposition, ConstructionDisposition.OUTCOME_UNKNOWN)
        with self.assertRaises(ConstructionFlowTransitionError):
            evaluator.claim_sink_dispatch(sink_action)
        with self.assertRaises(ConstructionFlowTransitionError):
            _record_sink(evaluator, sink_action, ConstructionSinkState.SUCCEEDED)

    def test_sink_result_distinguishes_unopened_withheld_failed_and_unknown(self) -> None:
        for state, reason, disposition in (
            (
                ConstructionSinkState.WITHHELD,
                ConstructionWithholdReason.SINK_AUTHORITY_DENIED,
                ConstructionDisposition.WITHHELD,
            ),
            (ConstructionSinkState.FAILED, None, ConstructionDisposition.SINK_FAILED),
            (
                ConstructionSinkState.OUTCOME_UNKNOWN,
                None,
                ConstructionDisposition.OUTCOME_UNKNOWN,
            ),
            (ConstructionSinkState.SUCCEEDED, None, ConstructionDisposition.SUCCEEDED),
        ):
            with self.subTest(state=state.value):
                evaluator = ConstructionFlowEvaluator.open(
                    plan=make_plan(stage_count=0),
                    execution_id=ConstructionExecutionId(f"execution:sink-{state.value}"),
                )
                action = _record_source(evaluator, evaluator.next_action(), "raw-x0")
                action = _admit_gate(evaluator, action)
                action = _record_gate(evaluator, action, ConstructionGateVerdict.ALLOW)
                action = _admit_sink(evaluator, action)
                evaluator.claim_sink_dispatch(action)

                stopped = _record_sink(evaluator, action, state, reason)

                self.assertIs(stopped.outcome.disposition, disposition)
                self.assertIs(stopped.outcome.withhold_reason, reason)

    def test_withheld_sink_record_requires_exact_reason_and_exact_action_join(self) -> None:
        evaluator = ConstructionFlowEvaluator.open(
            plan=make_plan(stage_count=0),
            execution_id=ConstructionExecutionId("execution:sink-withheld-validation"),
        )
        action = _record_source(evaluator, evaluator.next_action(), "raw-x0")
        action = _admit_gate(evaluator, action)
        action = _record_gate(evaluator, action, ConstructionGateVerdict.ALLOW)
        action = _admit_sink(evaluator, action)
        fields = {
            "execution_id": action.execution_id,
            "plan_commitment": action.plan_commitment,
            "sink_binding_commitment": action.sink_binding_commitment,
            "generation_commitment": action.generation.generation_commitment,
            "release_commitment": action.release_commitment,
        }
        with self.assertRaises(ConstructionFlowValidationError):
            ConstructionSinkRecord(**fields, state=ConstructionSinkState.WITHHELD)
        with self.assertRaises(ConstructionFlowValidationError):
            ConstructionSinkRecord(
                **fields,
                state=ConstructionSinkState.WITHHELD,
                withhold_reason="sink_unavailable",  # type: ignore[arg-type]
            )
        with self.assertRaises(ConstructionFlowValidationError):
            ConstructionSinkRecord(
                **fields,
                state=ConstructionSinkState.FAILED,
                withhold_reason=ConstructionWithholdReason.SINK_UNAVAILABLE,
            )

        evaluator.claim_sink_dispatch(action)
        forged = ConstructionSinkRecord(
            **(fields | {"release_commitment": digest("wrong-release")}),
            state=ConstructionSinkState.WITHHELD,
            withhold_reason=ConstructionWithholdReason.SINK_AUTHORITY_DENIED,
        )
        stopped = evaluator.record_sink_result(action, forged)
        self.assertIs(stopped.outcome.disposition, ConstructionDisposition.OUTCOME_UNKNOWN)
        self.assertIsNone(stopped.outcome.withhold_reason)

    def test_forged_equivalent_action_and_stale_action_are_rejected(self) -> None:
        evaluator = ConstructionFlowEvaluator.open(
            plan=make_plan(stage_count=0),
            execution_id=ConstructionExecutionId("execution:action-identity"),
        )
        genuine = evaluator.next_action()
        self.assertIs(type(genuine), CaptureSourceAction)
        with self.assertRaises(ConstructionFlowTransitionError):
            evaluator.next_action()
        forged = CaptureSourceAction(
            execution_id=genuine.execution_id,
            plan_commitment=genuine.plan_commitment,
            source_binding_commitment=genuine.source_binding_commitment,
            source_contract=genuine.source_contract,
            subject_contract=genuine.subject_contract,
        )
        record = _source_record(genuine, "raw-x0")

        with self.assertRaises(ConstructionFlowTransitionError):
            evaluator.record_source(forged, record)
        _record_source(evaluator, genuine, "raw-x0")
        with self.assertRaises(ConstructionFlowTransitionError):
            evaluator.record_source(genuine, record)

    def test_semantically_invalid_but_canonically_sealed_plan_cannot_open(self) -> None:
        request = make_request(stage_count=1)
        invalid_request = replace(
            request,
            stages=(replace(request.stages[0], ordinal=2),),
        )
        stages = tuple(
            SealedConstructionStage(
                selection=stage,
                binding_commitment=stage_binding_commitment(stage),
            )
            for stage in invalid_request.stages
        )
        source_seal = source_binding_commitment(invalid_request.source)
        gate_seal = gate_binding_commitment(invalid_request.gate)
        sink_seal = sink_binding_commitment(invalid_request.sink)
        plan = SealedConstructionPlan(
            operation_id=invalid_request.operation_id,
            initiator=invalid_request.initiator,
            initiator_binding_commitment=initiator_binding_commitment(invalid_request.initiator),
            profile=invalid_request.profile,
            source=invalid_request.source,
            source_binding_commitment=source_seal,
            port=invalid_request.port,
            subject_contract=invalid_request.port.subject_contract,
            stages=stages,
            gate=invalid_request.gate,
            gate_binding_commitment=gate_seal,
            sink=invalid_request.sink,
            sink_binding_commitment=sink_seal,
            failure_policy=ConstructionFailurePolicy.WITHHOLD,
            plan_commitment=sealed_plan_commitment(
                request=invalid_request,
                source_commitment=source_seal,
                stages=stages,
                gate_commitment=gate_seal,
                sink_commitment=sink_seal,
            ),
        )

        with self.assertRaises(ConstructionFlowValidationError):
            ConstructionFlowEvaluator.open(
                plan=plan,
                execution_id=ConstructionExecutionId("execution:invalid-plan"),
            )

    def test_kernel_slice_contains_no_payload_or_runtime_injection_api(self) -> None:
        root = Path(__file__).parents[3]
        source_files = tuple((root / "branespace/kernel/domain/construction_flows").glob("*.py"))
        source_files += tuple((root / "branespace/kernel/services/construction_flows").glob("*.py"))
        combined = "\n".join(path.read_text(encoding="utf-8") for path in source_files)

        for forbidden in (
            "from typing import Any",
            "import Any",
            "Callable",
            "branespace.app",
            "branespace.data_layer",
            ": bytes",
            "callback:",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, combined)


def _source_record(action: CaptureSourceAction, subject_label: str) -> ConstructionSourceRecord:
    return ConstructionSourceRecord(
        execution_id=action.execution_id,
        plan_commitment=action.plan_commitment,
        source_binding_commitment=action.source_binding_commitment,
        source_result_commitment=digest(f"source-result:{subject_label}"),
        subject_contract=action.subject_contract,
        subject_commitment=digest(subject_label),
    )


def _record_source(
    evaluator: ConstructionFlowEvaluator,
    action: CaptureSourceAction,
    subject_label: str,
):
    return evaluator.record_source(action, _source_record(action, subject_label))


def _admit_stage(
    evaluator: ConstructionFlowEvaluator,
    action: RevalidateStageAction,
):
    return evaluator.record_stage_admission(
        action,
        ConstructionStageAdmission(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            stage_binding_commitment=action.stage.binding_commitment,
            input_generation_commitment=action.input_generation.generation_commitment,
            state=ConstructionAdmissionState.ADMITTED,
            reason=ConstructionAdmissionReason.CURRENT,
        ),
    )


def _record_stage(
    evaluator: ConstructionFlowEvaluator,
    action: InvokeStageAction,
    subject_label: str,
):
    return evaluator.record_stage_result(
        action,
        ConstructionStageRecord(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            stage_binding_commitment=action.stage.binding_commitment,
            input_generation_commitment=action.input_generation.generation_commitment,
            state=ConstructionStageResultState.SUCCEEDED,
            output_subject_contract=action.input_generation.subject_contract,
            output_subject_commitment=digest(subject_label),
        ),
    )


def _admit_gate(
    evaluator: ConstructionFlowEvaluator,
    action: RevalidateGateAction,
):
    return evaluator.record_gate_admission(
        action,
        ConstructionGateAdmission(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            gate_binding_commitment=action.gate_binding_commitment,
            generation_commitment=action.generation.generation_commitment,
            state=ConstructionAdmissionState.ADMITTED,
            reason=ConstructionAdmissionReason.CURRENT,
        ),
    )


def _record_gate(
    evaluator: ConstructionFlowEvaluator,
    action: EvaluateGateAction,
    verdict: ConstructionGateVerdict,
):
    return evaluator.record_gate_result(
        action,
        ConstructionGateRecord(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            gate_binding_commitment=action.gate_binding_commitment,
            generation_commitment=action.generation.generation_commitment,
            state=ConstructionGateResultState.SUCCEEDED,
            verdict=verdict,
        ),
    )


def _sink_admission(action: RevalidateSinkAction) -> ConstructionSinkAdmission:
    return ConstructionSinkAdmission(
        execution_id=action.execution_id,
        plan_commitment=action.plan_commitment,
        sink_binding_commitment=action.sink_binding_commitment,
        generation_commitment=action.generation.generation_commitment,
        release_commitment=action.release_commitment,
        state=ConstructionAdmissionState.ADMITTED,
        reason=ConstructionAdmissionReason.CURRENT,
    )


def _admit_sink(
    evaluator: ConstructionFlowEvaluator,
    action: RevalidateSinkAction,
):
    return evaluator.record_sink_admission(action, _sink_admission(action))


def _record_sink(
    evaluator: ConstructionFlowEvaluator,
    action: InvokeSinkAction,
    state: ConstructionSinkState,
    withhold_reason: ConstructionWithholdReason | None = None,
):
    return evaluator.record_sink_result(
        action,
        ConstructionSinkRecord(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            sink_binding_commitment=action.sink_binding_commitment,
            generation_commitment=action.generation.generation_commitment,
            release_commitment=action.release_commitment,
            state=state,
            withhold_reason=withhold_reason,
        ),
    )


if __name__ == "__main__":
    unittest.main()
