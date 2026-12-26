from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier, Event, Thread
from time import monotonic
from unittest.mock import patch

from branespace.app.services.construction_flows import coordinator as coordinator_module
from branespace.app.services.construction_flows.claims import (
    _ConstructionFlowClaimRegistry,
)
from branespace.app.services.construction_flows.contracts import (
    _BoundConstructionSource,
    _ConstructionOperatorConfiguration,
    _ConstructionSinkResult,
)
from branespace.app.services.construction_flows.coordinator import (
    ConstructionFlowAlreadyEvaluated,
    ConstructionFlowPreparationUnavailable,
)
from branespace.app.services.construction_flows.operator_invocations import (
    _ConstructionOperatorInvocationResult,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionDisposition,
    ConstructionExecutionId,
    ConstructionFlowValidationError,
    ConstructionSinkState,
    ConstructionStageResultState,
    ConstructionWithholdReason,
)

from .app_fixtures import (
    BUDGET,
    CANARY,
    FixedCommitter,
    ReasonSchedule,
    RejectingConfigurationValidator,
    RuntimeFixture,
    SnapshotCodec,
    coordinator_operator,
    make_adapters,
    prepare_from_adapters,
    prepare_harness,
    snapshot,
    snapshot_blocks,
)
from .fixtures import make_plan


def _single_stage(runtime: RuntimeFixture, *, on_validate=None):
    plan = make_plan(stage_count=1)
    codec = SnapshotCodec() if on_validate is None else SnapshotCodec(on_validate=on_validate)
    operator = coordinator_operator(
        plan=plan,
        stage=plan.stages[0],
        codec=codec,
        runtime_fence=runtime.fence,
    )
    return plan, codec, operator


def _current_binding():
    return patch.object(
        coordinator_module,
        "_revalidate_construction_operator_binding",
        return_value=ConstructionAdmissionReason.CURRENT,
    )


def _successful_invocation():
    return patch.object(
        coordinator_module,
        "_invoke_bound_construction_operator",
        return_value=_ConstructionOperatorInvocationResult(
            state=ConstructionStageResultState.SUCCEEDED,
            replacement=snapshot("x1"),
        ),
    )


class ConstructionFlowCoordinatorTests(unittest.TestCase):
    def test_two_stage_success_uses_one_scope_and_only_final_snapshot_reaches_sink(
        self,
    ) -> None:
        with closing(RuntimeFixture()) as runtime:
            plan = make_plan(stage_count=2)
            codec = SnapshotCodec()
            operators = tuple(
                coordinator_operator(
                    plan=plan,
                    stage=stage,
                    codec=codec,
                    runtime_fence=runtime.fence,
                )
                for stage in plan.stages
            )
            invocation_calls: list[int] = []
            invocation_scopes: list[object] = []

            def invoke(**kwargs: object) -> _ConstructionOperatorInvocationResult:
                binding = kwargs["binding"]
                value = kwargs["snapshot"]
                invocation_scopes.append(kwargs["runtime_scope"])
                invocation_calls.append(binding.stage.selection.ordinal)  # type: ignore[attr-defined]
                replacement = snapshot(
                    *snapshot_blocks(value),  # type: ignore[arg-type]
                    f"stage-{binding.stage.selection.ordinal}",  # type: ignore[attr-defined]
                )
                return _ConstructionOperatorInvocationResult(
                    state=ConstructionStageResultState.SUCCEEDED,
                    replacement=replacement,
                )

            with (
                _current_binding(),
                patch.object(
                    coordinator_module,
                    "_invoke_bound_construction_operator",
                    side_effect=invoke,
                ),
            ):
                harness = prepare_harness(
                    plan=plan,
                    codec=codec,
                    value=snapshot("x0"),
                    operators=operators,
                )
                self.assertEqual(runtime.active_scope_count(), 0)
                outcome = harness.prepared.evaluate()

            self.assertIs(outcome.disposition, ConstructionDisposition.SUCCEEDED)
            self.assertEqual(invocation_calls, [1, 2])
            self.assertIsNotNone(invocation_scopes[0])
            self.assertIs(invocation_scopes[1], invocation_scopes[0])
            self.assertEqual(harness.source.calls, 1)
            self.assertEqual(harness.gate.calls, 1)
            self.assertEqual(harness.sink.calls, 1)
            expected = snapshot("x0", "stage-1", "stage-2").payload
            self.assertEqual(harness.gate.payloads, [expected])
            self.assertEqual(harness.sink.payloads, [expected])
            self.assertEqual(runtime.active_scope_count(), 0)

    def test_zero_stage_flow_still_gates_before_one_sink_dispatch(self) -> None:
        plan = make_plan(stage_count=0, source_supports_port=False)
        harness = prepare_harness(
            plan=plan,
            codec=SnapshotCodec(),
            value=snapshot("raw"),
        )

        outcome = harness.prepared.evaluate()

        self.assertIs(outcome.disposition, ConstructionDisposition.SUCCEEDED)
        self.assertEqual(harness.source.calls, 1)
        self.assertEqual(harness.gate.calls, 1)
        self.assertEqual(harness.sink.calls, 1)
        self.assertEqual(harness.gate.payloads, [snapshot("raw").payload])
        self.assertEqual(harness.sink.payloads, [snapshot("raw").payload])

    def test_source_custody_runtime_failure_is_uncertain(self) -> None:
        def fail_source_custody(_snapshot: object) -> None:
            raise MemoryError(CANARY)

        harness = prepare_harness(
            plan=make_plan(stage_count=0),
            codec=SnapshotCodec(on_validate=fail_source_custody),
            value=snapshot("candidate"),
        )

        outcome = harness.prepared.evaluate()

        self.assertIs(outcome.disposition, ConstructionDisposition.WITHHELD)
        self.assertIs(
            outcome.withhold_reason,
            ConstructionWithholdReason.SOURCE_UNCERTAIN,
        )
        self.assertEqual((harness.source.calls, harness.gate.calls, harness.sink.calls), (1, 0, 0))
        self.assertNotIn(CANARY, repr(outcome))

    def test_stage_custody_runtime_failure_is_uncertain_before_provider(self) -> None:
        with closing(RuntimeFixture()) as runtime:
            validation_calls = 0

            def fail_stage_custody(_snapshot: object) -> None:
                nonlocal validation_calls

                validation_calls += 1
                if validation_calls == 2:
                    raise MemoryError(CANARY)

            plan, codec, operator = _single_stage(runtime, on_validate=fail_stage_custody)
            with (
                _current_binding(),
                patch.object(
                    coordinator_module,
                    "_invoke_bound_construction_operator",
                ) as invoke,
            ):
                harness = prepare_harness(
                    plan=plan,
                    codec=codec,
                    value=snapshot("candidate"),
                    operators=(operator,),
                    runtime_fence=runtime.fence,
                )
                outcome = harness.prepared.evaluate()

            self.assertIs(outcome.disposition, ConstructionDisposition.WITHHELD)
            self.assertIs(
                outcome.withhold_reason,
                ConstructionWithholdReason.OPERATOR_UNCERTAIN,
            )
            self.assertEqual(validation_calls, 2)
            invoke.assert_not_called()
            self.assertEqual((harness.gate.calls, harness.sink.calls), (0, 0))
            self.assertNotIn(CANARY, repr(outcome))

    def test_invalid_configuration_and_adapter_identity_fail_before_x0(self) -> None:
        plan = make_plan(stage_count=1)
        source, _gate, _sink = make_adapters(plan=plan, value=snapshot(CANARY))
        stage = plan.stages[0]

        with self.assertRaises(ConstructionFlowValidationError) as failure:
            _ConstructionOperatorConfiguration(
                payload={"private": CANARY},
                commitment=stage.selection.configuration_commitment,
                committer=FixedCommitter(stage.selection.configuration_commitment),
                validator=RejectingConfigurationValidator(),
                validation_budget=BUDGET,
            )
        self.assertEqual(source.calls, 0)
        self.assertEqual(
            str(failure.exception), "configuration validation or commitment is unavailable."
        )

        other_plan = make_plan(stage_count=1)
        with self.assertRaises(ConstructionFlowValidationError):
            _BoundConstructionSource(other_plan.source, source)
        self.assertEqual(source.calls, 0)

    def test_initial_authority_denial_fails_preparation_before_x0(self) -> None:
        with closing(RuntimeFixture()) as runtime:
            plan, codec, operator = _single_stage(runtime)
            source, gate, sink = make_adapters(plan=plan, value=snapshot(CANARY))
            with (
                patch.object(
                    coordinator_module,
                    "_revalidate_construction_operator_binding",
                    return_value=ConstructionAdmissionReason.AUTHORITY_DENIED,
                ),
                self.assertRaises(ConstructionFlowPreparationUnavailable),
            ):
                prepare_from_adapters(
                    plan=plan,
                    codec=codec,
                    operators=(operator,),
                    source=source,
                    gate=gate,
                    sink=sink,
                )
            self.assertEqual((source.calls, gate.calls, sink.calls), (0, 0, 0))

    def test_delayed_stage_gate_sink_or_source_drift_blocks_source_capture(self) -> None:
        for boundary in ("source", "gate", "sink"):
            with self.subTest(boundary=boundary):
                plan = make_plan(stage_count=0)
                kwargs = {
                    f"{boundary}_reasons": ReasonSchedule(
                        ConstructionAdmissionReason.CURRENT,
                        ConstructionAdmissionReason.IDENTITY_DRIFT,
                    )
                }
                harness = prepare_harness(
                    plan=plan,
                    codec=SnapshotCodec(),
                    value=snapshot(CANARY),
                    **kwargs,  # type: ignore[arg-type]
                )
                outcome = harness.prepared.evaluate()
                self.assertIs(outcome.disposition, ConstructionDisposition.WITHHELD)
                self.assertIs(outcome.withhold_reason, ConstructionWithholdReason.CUSTODY_LOST)
                self.assertEqual(harness.source.calls, 0)
                self.assertEqual((harness.gate.calls, harness.sink.calls), (0, 0))

        with closing(RuntimeFixture()) as runtime:
            plan, codec, operator = _single_stage(runtime)
            reasons = ReasonSchedule(
                ConstructionAdmissionReason.CURRENT,
                ConstructionAdmissionReason.AUTHORITY_DENIED,
            )
            with patch.object(
                coordinator_module,
                "_revalidate_construction_operator_binding",
                side_effect=lambda *_args, **_kwargs: reasons.next(),
            ):
                harness = prepare_harness(
                    plan=plan,
                    codec=codec,
                    value=snapshot(CANARY),
                    operators=(operator,),
                )
                outcome = harness.prepared.evaluate()
            self.assertIs(outcome.withhold_reason, ConstructionWithholdReason.CUSTODY_LOST)
            self.assertEqual(harness.source.calls, 0)
            self.assertEqual((harness.gate.calls, harness.sink.calls), (0, 0))

    def test_gate_mutation_and_sink_revocation_never_dispatch_unapproved_bytes(self) -> None:
        plan = make_plan(stage_count=0)
        gate_holder: dict[str, object] = {}

        def mutate_gate(_value: object):
            gate = gate_holder["adapter"]
            gate.binding = make_plan(stage_count=0).gate  # type: ignore[attr-defined]
            return gate.verdict  # type: ignore[attr-defined]

        gate_harness = prepare_harness(
            plan=plan,
            codec=SnapshotCodec(),
            value=snapshot(CANARY),
            gate_callback=mutate_gate,
        )
        gate_holder["adapter"] = gate_harness.gate
        gate_outcome = gate_harness.prepared.evaluate()
        self.assertIs(gate_outcome.withhold_reason, ConstructionWithholdReason.GATE_UNCERTAIN)
        self.assertEqual((gate_harness.gate.calls, gate_harness.sink.calls), (1, 0))

        sink_harness = prepare_harness(
            plan=plan,
            codec=SnapshotCodec(),
            value=snapshot(CANARY),
            sink_reasons=ReasonSchedule(
                ConstructionAdmissionReason.CURRENT,
                ConstructionAdmissionReason.CURRENT,
                ConstructionAdmissionReason.CURRENT,
                ConstructionAdmissionReason.AUTHORITY_DENIED,
            ),
            execution_id=ConstructionExecutionId("execution:sink-revoked"),
        )
        sink_outcome = sink_harness.prepared.evaluate()
        self.assertIs(sink_outcome.disposition, ConstructionDisposition.WITHHELD)
        self.assertIs(
            sink_outcome.withhold_reason,
            ConstructionWithholdReason.SINK_AUTHORITY_DENIED,
        )
        self.assertEqual(sink_harness.sink.calls, 0)
        self.assertEqual(sink_harness.sink.destination_claims, 0)

        after_claim_holder: dict[str, object] = {}

        def revoke_after_claim(_value: object):
            sink = after_claim_holder["sink"]
            sink.reasons = ReasonSchedule(  # type: ignore[attr-defined]
                ConstructionAdmissionReason.AUTHORITY_DENIED
            )
            return sink.state  # type: ignore[attr-defined]

        after_claim = prepare_harness(
            plan=plan,
            codec=SnapshotCodec(),
            value=snapshot("approved"),
            sink_callback=revoke_after_claim,
            execution_id=ConstructionExecutionId("execution:sink-revoked-after-claim"),
        )
        after_claim_holder["sink"] = after_claim.sink
        after_claim_outcome = after_claim.prepared.evaluate()
        self.assertIs(after_claim_outcome.disposition, ConstructionDisposition.SUCCEEDED)
        self.assertEqual((after_claim.sink.destination_claims, after_claim.sink.calls), (1, 1))

    def test_runtime_stop_after_last_stage_prevents_gate_and_sink_release(self) -> None:
        with closing(RuntimeFixture()) as runtime:
            plan, codec, operator = _single_stage(runtime)
            original_invoke = coordinator_module._PreparedConstructionFlow._invoke_stage

            def invoke_then_stop(*args: object, **kwargs: object):
                result = original_invoke(*args, **kwargs)  # type: ignore[arg-type]
                runtime.stop()
                return result

            with (
                _current_binding(),
                _successful_invocation(),
                patch.object(
                    coordinator_module._PreparedConstructionFlow,
                    "_invoke_stage",
                    new=invoke_then_stop,
                ),
            ):
                harness = prepare_harness(
                    plan=plan,
                    codec=codec,
                    value=snapshot("x0"),
                    operators=(operator,),
                )
                outcome = harness.prepared.evaluate()

            self.assertIs(outcome.disposition, ConstructionDisposition.WITHHELD)
            self.assertIs(
                outcome.withhold_reason,
                ConstructionWithholdReason.GATE_UNAVAILABLE,
            )
            self.assertEqual((harness.gate.calls, harness.sink.calls), (0, 0))
            self.assertEqual(harness.sink.destination_claims, 0)

    def test_runtime_stop_after_true_sink_claim_waits_and_claim_first_may_finish(self) -> None:
        with closing(RuntimeFixture()) as runtime:
            entered = Event()
            continue_sink = Event()
            outcomes: list[object] = []
            stop_errors: list[BaseException] = []

            def stop_runtime() -> None:
                try:
                    runtime.stop()
                except BaseException as error:
                    stop_errors.append(error)

            def consume(_value: object):
                entered.set()
                if not continue_sink.wait(timeout=5.0):
                    return ConstructionSinkState.OUTCOME_UNKNOWN
                return ConstructionSinkState.SUCCEEDED

            plan, codec, operator = _single_stage(runtime)
            with _current_binding(), _successful_invocation():
                harness = prepare_harness(
                    plan=plan,
                    codec=codec,
                    value=snapshot("x0"),
                    operators=(operator,),
                    sink_callback=consume,
                )
                evaluator = Thread(
                    target=lambda: outcomes.append(harness.prepared.evaluate()),
                    daemon=True,
                )
                stopper = None
                try:
                    evaluator.start()
                    self.assertTrue(entered.wait(timeout=5.0), "sink claim was not reached")
                    self.assertEqual(harness.sink.destination_claims, 1)

                    stopper = Thread(target=stop_runtime, daemon=True)
                    stopper.start()
                    registry = object.__getattribute__(
                        runtime.mounted_runtime,
                        "_operation_scope_registry",
                    )
                    registry_lock = object.__getattribute__(registry, "_lock")
                    deadline = monotonic() + 5.0
                    while True:
                        with registry_lock:
                            stopping = not object.__getattribute__(registry, "_accepting")
                        if stopping or monotonic() >= deadline:
                            break
                        Event().wait(0.001)
                    self.assertTrue(stopping, "runtime stop did not linearize")
                    self.assertTrue(stopper.is_alive(), "stop did not wait for the sink claim")
                finally:
                    continue_sink.set()
                    if evaluator.ident is not None:
                        evaluator.join(timeout=5.0)
                    if stopper is not None and stopper.ident is not None:
                        stopper.join(timeout=5.0)

            self.assertFalse(evaluator.is_alive())
            self.assertFalse(stopper.is_alive())
            if stop_errors:
                raise stop_errors[0]
            self.assertEqual(len(outcomes), 1)
            self.assertIs(outcomes[0].disposition, ConstructionDisposition.SUCCEEDED)  # type: ignore[attr-defined]
            self.assertEqual(harness.sink.calls, 1)

    def test_distinct_owner_fences_leave_concurrent_release_to_atomic_sink_claim(self) -> None:
        plan = make_plan(stage_count=0)
        codec = SnapshotCodec()
        first_source, first_gate, shared_sink = make_adapters(
            plan=plan,
            value=snapshot("first"),
        )
        second_source, second_gate, _unused_sink = make_adapters(
            plan=plan,
            value=snapshot("second"),
        )
        pair = tuple(
            prepare_from_adapters(
                plan=plan,
                codec=codec,
                operators=(),
                source=source,
                gate=gate,
                sink=shared_sink,
                execution_id=ConstructionExecutionId(execution_id),
                claims=_ConstructionFlowClaimRegistry(),
            )
            for source, gate, execution_id in (
                (first_source, first_gate, "execution:owner-one"),
                (second_source, second_gate, "execution:owner-two"),
            )
        )
        barrier = Barrier(2)

        def evaluate(flow: object):
            barrier.wait()
            return flow.evaluate()  # type: ignore[attr-defined]

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = tuple(executor.map(evaluate, pair))

        self.assertEqual(
            {outcome.disposition for outcome in outcomes},
            {ConstructionDisposition.SUCCEEDED, ConstructionDisposition.WITHHELD},
        )
        withheld = next(
            outcome
            for outcome in outcomes
            if outcome.disposition is ConstructionDisposition.WITHHELD
        )
        self.assertIs(withheld.withhold_reason, ConstructionWithholdReason.SINK_UNAVAILABLE)
        self.assertEqual((shared_sink.destination_claims, shared_sink.calls), (1, 1))

    def test_stopped_runtime_blocks_source_provider_and_sink_and_closes_scope(self) -> None:
        with closing(RuntimeFixture()) as runtime:
            plan, codec, operator = _single_stage(runtime)
            provider_calls = 0

            def invoke(**_kwargs: object) -> _ConstructionOperatorInvocationResult:
                nonlocal provider_calls
                provider_calls += 1
                raise AssertionError("provider must not be dispatched")

            with _current_binding():
                harness = prepare_harness(
                    plan=plan,
                    codec=codec,
                    value=snapshot(CANARY),
                    operators=(operator,),
                )
                runtime.stop()
                with patch.object(
                    coordinator_module,
                    "_invoke_bound_construction_operator",
                    side_effect=invoke,
                ):
                    outcome = harness.prepared.evaluate()

            self.assertIs(outcome.withhold_reason, ConstructionWithholdReason.CUSTODY_LOST)
            self.assertEqual((harness.source.calls, provider_calls, harness.sink.calls), (0, 0, 0))
            self.assertEqual(runtime.active_scope_count(), 0)
            with self.assertRaises(ValueError):
                runtime.fence.open_scope()

    def test_shared_claims_linearize_duplicate_coordinators_sequentially_and_concurrently(
        self,
    ) -> None:
        plan = make_plan(stage_count=0)
        execution_id = ConstructionExecutionId("execution:duplicate-coordinators")
        claims = _ConstructionFlowClaimRegistry()
        first, second = (
            prepare_harness(
                plan=plan,
                codec=SnapshotCodec(),
                value=snapshot(label),
                execution_id=execution_id,
                claims=claims,
            )
            for label in ("first", "second")
        )
        self.assertIs(first.prepared.evaluate().disposition, ConstructionDisposition.SUCCEEDED)
        with self.assertRaises(ConstructionFlowAlreadyEvaluated):
            second.prepared.evaluate()
        self.assertEqual(first.sink.calls + second.sink.calls, 1)

        concurrent_claims = _ConstructionFlowClaimRegistry()
        pair = tuple(
            prepare_harness(
                plan=plan,
                codec=SnapshotCodec(),
                value=snapshot(f"candidate-{index}"),
                execution_id=ConstructionExecutionId("execution:barrier-coordinators"),
                claims=concurrent_claims,
            )
            for index in range(2)
        )
        barrier = Barrier(2)

        def evaluate(index: int) -> object:
            barrier.wait()
            try:
                return pair[index].prepared.evaluate()
            except ConstructionFlowAlreadyEvaluated as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = tuple(executor.map(evaluate, range(2)))
        outcomes = tuple(result for result in results if not isinstance(result, Exception))
        rejected = tuple(
            result for result in results if type(result) is ConstructionFlowAlreadyEvaluated
        )
        self.assertEqual((len(outcomes), len(rejected)), (1, 1))
        self.assertEqual(sum(harness.sink.calls for harness in pair), 1)

    def test_preclaim_sink_custody_runtime_failure_is_unavailable(self) -> None:
        validation_calls = 0

        def fail_before_sink(_snapshot: object) -> None:
            nonlocal validation_calls

            validation_calls += 1
            if validation_calls == 3:
                raise MemoryError(CANARY)

        harness = prepare_harness(
            plan=make_plan(stage_count=0),
            codec=SnapshotCodec(on_validate=fail_before_sink),
            value=snapshot("candidate"),
        )

        outcome = harness.prepared.evaluate()

        self.assertIs(outcome.disposition, ConstructionDisposition.WITHHELD)
        self.assertIs(
            outcome.withhold_reason,
            ConstructionWithholdReason.SINK_UNAVAILABLE,
        )
        self.assertEqual(validation_calls, 3)
        self.assertEqual((harness.gate.calls, harness.sink.calls), (1, 0))
        self.assertNotIn(CANARY, repr(outcome))

    def test_sink_base_exception_is_unknown_canary_safe_and_never_retried(self) -> None:
        class FatalSinkFailure(BaseException):
            pass

        plan = make_plan(stage_count=0)
        harness = prepare_harness(
            plan=plan,
            codec=SnapshotCodec(),
            value=snapshot(CANARY),
            sink_failure=FatalSinkFailure(CANARY),
        )

        outcome = harness.prepared.evaluate()

        self.assertIs(outcome.disposition, ConstructionDisposition.OUTCOME_UNKNOWN)
        self.assertEqual(harness.sink.calls, 1)
        self.assertEqual(harness.sink.destination_claims, 1)
        with self.assertRaises(ConstructionFlowAlreadyEvaluated) as retry:
            harness.prepared.evaluate()
        exposed = " ".join((repr(outcome), repr(harness.prepared), repr(retry.exception)))
        self.assertNotIn(CANARY, exposed)

    def test_exact_postclaim_sink_results_and_invalid_return_are_not_retried(self) -> None:
        with self.assertRaises(ConstructionFlowValidationError):
            _ConstructionSinkResult(ConstructionSinkState.WITHHELD)
        with self.assertRaises(ConstructionFlowValidationError):
            _ConstructionSinkResult(
                ConstructionSinkState.WITHHELD,
                "sink_unavailable",  # type: ignore[arg-type]
            )
        with self.assertRaises(ConstructionFlowValidationError):
            _ConstructionSinkResult(
                ConstructionSinkState.FAILED,
                ConstructionWithholdReason.SINK_UNAVAILABLE,
            )

        for state, disposition in (
            (ConstructionSinkState.FAILED, ConstructionDisposition.SINK_FAILED),
            (
                ConstructionSinkState.OUTCOME_UNKNOWN,
                ConstructionDisposition.OUTCOME_UNKNOWN,
            ),
        ):
            with self.subTest(state=state.value):
                harness = prepare_harness(
                    plan=make_plan(stage_count=0),
                    codec=SnapshotCodec(),
                    value=snapshot("candidate"),
                    execution_id=ConstructionExecutionId(f"execution:result-{state.value}"),
                )
                harness.sink.state = state
                outcome = harness.prepared.evaluate()
                self.assertIs(outcome.disposition, disposition)
                self.assertEqual((harness.sink.destination_claims, harness.sink.calls), (1, 1))

        invalid = prepare_harness(
            plan=make_plan(stage_count=0),
            codec=SnapshotCodec(),
            value=snapshot("candidate"),
            execution_id=ConstructionExecutionId("execution:result-invalid"),
            sink_callback=lambda _value: object(),
        )
        outcome = invalid.prepared.evaluate()
        self.assertIs(outcome.disposition, ConstructionDisposition.OUTCOME_UNKNOWN)
        self.assertEqual((invalid.sink.destination_claims, invalid.sink.calls), (1, 1))
        with self.assertRaises(ConstructionFlowAlreadyEvaluated):
            invalid.prepared.evaluate()


if __name__ == "__main__":
    unittest.main()
