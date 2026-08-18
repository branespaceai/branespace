from __future__ import annotations

import unittest
from dataclasses import replace
from threading import Event, Thread
from time import monotonic
from unittest.mock import patch

from branespace.app.services.construction_flows import coordinator as coordinator_module
from branespace.app.services.construction_flows.coordinator import (
    ConstructionFlowPreparationUnavailable,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionDisposition,
    ConstructionExecutionId,
    ConstructionGateVerdict,
    ConstructionOperationId,
    ConstructionSinkState,
    ConstructionWithholdReason,
)
from branespace.kernel.services.construction_flows.planning import (
    ConstructionPlanPolicy,
)

from .app_fixtures import (
    ReasonSchedule,
    RuntimeFixture,
    SnapshotCodec,
    coordinator_operator,
    make_adapters,
    prepare_from_adapters,
    prepare_harness,
    snapshot,
)
from .fixtures import make_plan, make_request


class ZeroStageConstructionRuntimeFenceTests(unittest.TestCase):
    def test_more_than_4096_operation_scopes_reclaim_before_unrelated_success(
        self,
    ) -> None:
        runtime = RuntimeFixture()
        request = make_request(stage_count=0)

        def deny(_candidate: object) -> ConstructionGateVerdict:
            return ConstructionGateVerdict.DENY

        try:
            for ordinal in range(4_097):
                preparation = ConstructionPlanPolicy.prepare(
                    replace(
                        request,
                        operation_id=ConstructionOperationId(f"operation:bounded-{ordinal}"),
                    )
                )
                self.assertIsNotNone(preparation.plan)
                plan = preparation.plan
                assert plan is not None
                pre_source_refusal = ordinal % 2 == 0
                harness = prepare_harness(
                    plan=plan,
                    codec=SnapshotCodec(),
                    value=snapshot("private-candidate"),
                    runtime_fence=runtime.fence,
                    execution_id=ConstructionExecutionId(f"execution:bounded-{ordinal}"),
                    source_reasons=(
                        ReasonSchedule(
                            ConstructionAdmissionReason.CURRENT,
                            ConstructionAdmissionReason.UNAVAILABLE,
                        )
                        if pre_source_refusal
                        else None
                    ),
                    gate_callback=None if pre_source_refusal else deny,
                )

                outcome = harness.prepared.evaluate()

                self.assertIs(outcome.disposition, ConstructionDisposition.WITHHELD)
                self.assertIs(
                    outcome.withhold_reason,
                    (
                        ConstructionWithholdReason.CUSTODY_LOST
                        if pre_source_refusal
                        else ConstructionWithholdReason.GATE_DENIED
                    ),
                )
                self.assertEqual(
                    (harness.source.calls, harness.gate.calls),
                    (0, 0) if pre_source_refusal else (1, 1),
                )
                self.assertEqual((harness.sink.calls, harness.sink.destination_claims), (0, 0))

            self.assertEqual(runtime.active_scope_count(), 0)
            final_preparation = ConstructionPlanPolicy.prepare(
                replace(
                    request,
                    operation_id=ConstructionOperationId("operation:unrelated-success"),
                )
            )
            self.assertIsNotNone(final_preparation.plan)
            final_plan = final_preparation.plan
            assert final_plan is not None
            final = prepare_harness(
                plan=final_plan,
                codec=SnapshotCodec(),
                value=snapshot("later-unrelated-candidate"),
                runtime_fence=runtime.fence,
                execution_id=ConstructionExecutionId("execution:unrelated-success"),
            )

            outcome = final.prepared.evaluate()

            self.assertIs(outcome.disposition, ConstructionDisposition.SUCCEEDED)
            self.assertEqual((final.sink.calls, final.sink.destination_claims), (1, 1))
            self.assertEqual(runtime.active_scope_count(), 0)
        finally:
            runtime.close()

    def test_zero_stage_stop_before_source_withholds_without_opening_sink(self) -> None:
        runtime = RuntimeFixture()
        try:
            harness = prepare_harness(
                plan=make_plan(stage_count=0),
                codec=SnapshotCodec(),
                value=snapshot("private-candidate"),
                runtime_fence=runtime.fence,
            )
            runtime.stop()

            outcome = harness.prepared.evaluate()

            self.assertIs(outcome.disposition, ConstructionDisposition.WITHHELD)
            self.assertIs(
                outcome.withhold_reason,
                ConstructionWithholdReason.CUSTODY_LOST,
            )
            self.assertEqual(
                (
                    harness.source.calls,
                    harness.gate.calls,
                    harness.sink.calls,
                    harness.sink.destination_claims,
                ),
                (0, 0, 0, 0),
            )
            self.assertEqual(runtime.active_scope_count(), 0)
        finally:
            runtime.close()

    def test_zero_stage_stop_after_sink_admission_wins_before_true_claim(self) -> None:
        runtime = RuntimeFixture()
        original = coordinator_module._PreparedConstructionFlow._revalidate_sink

        def admit_then_stop(*args: object, **kwargs: object):
            action = original(*args, **kwargs)  # type: ignore[arg-type]
            runtime.stop()
            return action

        try:
            harness = prepare_harness(
                plan=make_plan(stage_count=0),
                codec=SnapshotCodec(),
                value=snapshot("private-candidate"),
                runtime_fence=runtime.fence,
            )
            with patch.object(
                coordinator_module._PreparedConstructionFlow,
                "_revalidate_sink",
                new=admit_then_stop,
            ):
                outcome = harness.prepared.evaluate()

            self.assertIs(outcome.disposition, ConstructionDisposition.WITHHELD)
            self.assertIs(
                outcome.withhold_reason,
                ConstructionWithholdReason.SINK_UNAVAILABLE,
            )
            self.assertEqual(harness.source.calls, 1)
            self.assertEqual(harness.gate.calls, 1)
            self.assertEqual((harness.sink.calls, harness.sink.destination_claims), (0, 0))
            self.assertEqual(runtime.active_scope_count(), 0)
        finally:
            runtime.close()

    def test_zero_stage_true_sink_claim_wins_and_runtime_stop_waits(self) -> None:
        runtime = RuntimeFixture()
        entered = Event()
        continue_sink = Event()
        outcomes: list[object] = []
        failures: list[BaseException] = []

        def consume(_value: object) -> ConstructionSinkState:
            entered.set()
            if not continue_sink.wait(timeout=5.0):
                return ConstructionSinkState.OUTCOME_UNKNOWN
            return ConstructionSinkState.SUCCEEDED

        def evaluate() -> None:
            try:
                outcomes.append(harness.prepared.evaluate())
            except BaseException as exc:
                failures.append(exc)

        try:
            harness = prepare_harness(
                plan=make_plan(stage_count=0),
                codec=SnapshotCodec(),
                value=snapshot("approved-candidate"),
                runtime_fence=runtime.fence,
                sink_callback=consume,
            )
            evaluator = Thread(target=evaluate, daemon=True)
            evaluator.start()
            self.assertTrue(entered.wait(timeout=5.0), "true sink claim was not reached")
            self.assertEqual(harness.sink.destination_claims, 1)

            stopper = Thread(target=runtime.stop, daemon=True)
            stopper.start()
            self.assertTrue(_wait_until_stopping(runtime), "runtime stop did not linearize")
            self.assertTrue(stopper.is_alive(), "runtime stop did not wait for the sink claim")
            continue_sink.set()
            evaluator.join(timeout=5.0)
            stopper.join(timeout=5.0)

            self.assertFalse(evaluator.is_alive())
            self.assertFalse(stopper.is_alive())
            self.assertEqual(failures, [])
            self.assertEqual(len(outcomes), 1)
            self.assertIs(
                outcomes[0].disposition,  # type: ignore[attr-defined]
                ConstructionDisposition.SUCCEEDED,
            )
            self.assertEqual((harness.sink.calls, harness.sink.destination_claims), (1, 1))
            self.assertEqual(runtime.active_scope_count(), 0)
        finally:
            continue_sink.set()
            runtime.close()

    def test_explicit_fence_must_match_every_selected_operator(self) -> None:
        operator_runtime = RuntimeFixture()
        other_runtime = RuntimeFixture()
        try:
            plan = make_plan(stage_count=1)
            codec = SnapshotCodec()
            source, gate, sink = make_adapters(
                plan=plan,
                value=snapshot("candidate"),
            )
            operator = coordinator_operator(
                plan=plan,
                stage=plan.stages[0],
                codec=codec,
                runtime_fence=operator_runtime.fence,
            )

            with self.assertRaises(ConstructionFlowPreparationUnavailable):
                prepare_from_adapters(
                    plan=plan,
                    codec=codec,
                    operators=(operator,),
                    runtime_fence=other_runtime.fence,
                    source=source,
                    gate=gate,
                    sink=sink,
                )

            self.assertEqual((source.calls, gate.calls, sink.calls), (0, 0, 0))
        finally:
            operator_runtime.close()
            other_runtime.close()


def _wait_until_stopping(runtime: RuntimeFixture) -> bool:
    registry = object.__getattribute__(
        runtime.mounted_runtime,
        "_operation_scope_registry",
    )
    lock = object.__getattribute__(registry, "_lock")
    deadline = monotonic() + 5.0
    pause = Event()
    while True:
        with lock:
            stopping = not object.__getattribute__(registry, "_accepting")
        if stopping or monotonic() >= deadline:
            return stopping
        pause.wait(0.001)


if __name__ == "__main__":
    unittest.main()
