from __future__ import annotations

import asyncio
import gc
import traceback
import unittest
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.construction_flows import (
    coordinator as coordinator_module,
)
from branespace.app.services.construction_flows import (
    operator_invocations as invocation_module,
)
from branespace.app.services.construction_flows.claims import (
    _ConstructionFlowClaimRegistry,
)
from branespace.app.services.construction_flows.contracts import (
    _ConstructionHostAuthority,
    _ConstructionOperatorConfiguration,
    _ConstructionSubjectSnapshot,
)
from branespace.app.services.construction_flows.coordinator import (
    ConstructionFlowPreparationUnavailable,
)
from branespace.app.services.construction_flows.operator_bindings import (
    ConstructionOperatorBindingUnavailable,
    _require_synchronous_handler,
    _seal_construction_operator_binding,
)
from branespace.app.services.construction_flows.operator_evidence import (
    _require_contract_package_integrity,
)
from branespace.app.services.construction_flows.operator_invocations import (
    _invoke_bound_construction_operator,
)
from branespace.app.services.construction_flows.runtime_fence import (
    _bind_construction_runtime,
    _revoke_construction_scope,
)
from branespace.kernel.domain.construction_flows.executions import (
    CaptureSourceAction,
    ConstructionGateAdmission,
    ConstructionGateRecord,
    ConstructionSinkAdmission,
    ConstructionSourceRecord,
    EvaluateGateAction,
    InvokeSinkAction,
    RevalidateGateAction,
    RevalidateSinkAction,
    approved_release_commitment,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionAdmissionState,
    ConstructionDisposition,
    ConstructionExecutionId,
    ConstructionFlowTransitionError,
    ConstructionFlowValidationError,
    ConstructionGateResultState,
    ConstructionGateVerdict,
    ConstructionStageResultState,
    ConstructionWithholdReason,
)
from branespace.kernel.services.construction_flows.evaluation import (
    ConstructionFlowEvaluator,
)
from branespace.kernel.services.construction_flows.planning import (
    ConstructionPlanPolicy,
)

from .app_fixtures import (
    BUDGET,
    CANARY,
    AcceptingConfigurationValidator,
    FixedCommitter,
    RuntimeFixture,
    SnapshotCodec,
    configuration,
    invocation_operator,
    make_adapters,
    prepare_from_adapters,
    prepare_harness,
    snapshot,
)
from .fixtures import digest, make_plan, make_request


class ConstructionFlowAdversarialTests(unittest.TestCase):
    def test_configuration_callback_errors_have_fixed_context_free_diagnostics(self) -> None:
        plan = make_plan(stage_count=1)
        commitment = plan.stages[0].selection.configuration_commitment

        class RaisingValidator:
            def validate(self, _configuration: Mapping[str, object]) -> bool:
                raise RuntimeError(CANARY)

        class RaisingCommitter:
            def commit(self, _configuration: Mapping[str, object]):
                raise RuntimeError(CANARY)

        cases = (
            (RaisingValidator(), FixedCommitter(commitment)),
            (AcceptingConfigurationValidator(), RaisingCommitter()),
        )
        for validator, committer in cases:
            with (
                self.subTest(callback=type(validator).__name__),
                self.assertRaises(ConstructionFlowValidationError) as caught,
            ):
                _ConstructionOperatorConfiguration(
                    payload={"private": CANARY},
                    commitment=commitment,
                    committer=committer,
                    validator=validator,
                    validation_budget=BUDGET,
                )
            error = caught.exception
            self.assertEqual(
                str(error),
                "configuration validation or commitment is unavailable.",
            )
            self.assertIsNone(error.__cause__)
            self.assertIsNone(error.__context__)
            exposed = "".join(traceback.format_exception(error)) + repr(error)
            self.assertNotIn(CANARY, exposed)

    def test_binding_preparation_and_fence_errors_drop_private_exception_context(self) -> None:
        runtime = RuntimeFixture()
        plan = make_plan(stage_count=1)
        stage = plan.stages[0]

        class AuthorityRevalidator:
            def revalidate(self, _check: object) -> ConstructionAdmissionReason:
                return ConstructionAdmissionReason.CURRENT

        class RaisingCodec(SnapshotCodec):
            @property
            def subject_contract(self):
                raise RuntimeError(CANARY)

        authority = _ConstructionHostAuthority(
            initiator=plan.initiator,
            binding=stage.selection.reveal_authority,
            revalidator=AuthorityRevalidator(),
        )
        try:
            with self.assertRaises(ConstructionOperatorBindingUnavailable) as binding:
                _seal_construction_operator_binding(
                    plan=plan,
                    stage=stage,
                    source_records=(),
                    runtime_fence=runtime.fence,
                    configuration=configuration(stage),
                    codec=RaisingCodec(),
                    authority=authority,
                    validation_budget=BUDGET,
                )
            self._assert_fixed_error(binding.exception)

            zero_stage = make_plan(stage_count=0)
            source, gate, sink = make_adapters(
                plan=zero_stage,
                value=snapshot(CANARY),
            )
            with (
                patch.object(
                    coordinator_module,
                    "_codec_current",
                    side_effect=RuntimeError(CANARY),
                ),
                self.assertRaises(ConstructionFlowPreparationUnavailable) as preparation,
            ):
                prepare_from_adapters(
                    plan=zero_stage,
                    codec=SnapshotCodec(),
                    operators=(),
                    source=source,
                    gate=gate,
                    sink=sink,
                )
            self._assert_fixed_error(preparation.exception)

            registry = object.__getattribute__(
                runtime.mounted_runtime,
                "_operation_scope_registry",
            )
            with (
                patch.object(
                    type(registry),
                    "open_scope",
                    autospec=True,
                    side_effect=RuntimeError(CANARY),
                ),
                self.assertRaises(ValueError) as fence,
            ):
                _bind_construction_runtime(
                    mounted_runtime=runtime.mounted_runtime,
                    runtime_snapshot=runtime.runtime_snapshot,
                    app_home=runtime.app_home,
                    source_roots=runtime.source_roots,
                )
            self._assert_fixed_error(fence.exception)
        finally:
            runtime.close()

    def test_non_object_contract_roots_are_rejected_before_provider_evidence(self) -> None:
        object_schema = {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        }
        for invalid_role, invalid_schema in (
            ("request", {"type": "string"}),
            ("response", {"type": "array", "items": {"type": "string"}}),
        ):
            package = SimpleNamespace(
                declared_steward_plugin_id="org.example.contracts",
                contract_id="org.example.capability.transform_subject.contract.v1",
                capability_name="org.example.capability.transform_subject",
                contract_digest=digest("unused-contract").value,
                profile_id="org.example.capability.transform_subject.semantics.default.v1",
                media_type="text/markdown;charset=utf-8",
                semantic_profile_document="# Test transform",
                semantic_profile_digest=digest("unused-profile").value,
                request_schema_id="org.example.capability.transform_subject.request.subject.v1",
                request_schema_language="branespace.closed_json_schema.v1",
                request_schema=(invalid_schema if invalid_role == "request" else object_schema),
                request_schema_digest=digest("unused-request").value,
                response_schema_id="org.example.capability.transform_subject.response.subject.v1",
                response_schema_language="branespace.closed_json_schema.v1",
                response_schema=(invalid_schema if invalid_role == "response" else object_schema),
                response_schema_digest=digest("unused-response").value,
            )
            with self.subTest(role=invalid_role), self.assertRaises(ValueError):
                _require_contract_package_integrity(package)  # type: ignore[arg-type]

    def test_handler_shape_is_exact_sync_function_including_wrapped_chain(self) -> None:
        def synchronous(_request: object) -> dict[str, object]:
            return {}

        async def coroutine(_request: object) -> dict[str, object]:
            return {}

        def generator(_request: object):
            yield {}

        async def async_generator(_request: object):
            yield {}

        def wrapped(_request: object) -> dict[str, object]:
            return {}

        class CallableObject:
            def __call__(self, _request: object) -> dict[str, object]:
                return {}

        wrapped.__wrapped__ = generator  # type: ignore[attr-defined]
        _require_synchronous_handler(synchronous)
        for rejected in (
            coroutine,
            generator,
            async_generator,
            wrapped,
            partial(synchronous),
            CallableObject(),
        ):
            with self.subTest(shape=repr(rejected)), self.assertRaises(ValueError):
                _require_synchronous_handler(rejected)

    def test_source_mutable_alias_never_changes_gate_or_sink_snapshot_bytes(self) -> None:
        alias = ["original"]
        original = snapshot(*alias)
        harness = prepare_harness(
            plan=make_plan(stage_count=0),
            codec=SnapshotCodec(),
            value=original,
            source_after_capture=lambda: alias.append(CANARY),
        )

        outcome = harness.prepared.evaluate()

        self.assertIs(outcome.disposition, ConstructionDisposition.SUCCEEDED)
        self.assertEqual(alias, ["original", CANARY])
        self.assertEqual(harness.gate.payloads, [original.payload])
        self.assertEqual(harness.sink.payloads, [original.payload])

    def test_gate_snapshot_mutation_is_uncertain_and_never_reaches_sink(self) -> None:
        def mutate(value: _ConstructionSubjectSnapshot) -> ConstructionGateVerdict:
            object.__setattr__(value, "payload", snapshot(CANARY).payload)
            return ConstructionGateVerdict.ALLOW

        harness = prepare_harness(
            plan=make_plan(stage_count=0),
            codec=SnapshotCodec(),
            value=snapshot("approved-candidate"),
            gate_callback=mutate,
        )

        outcome = harness.prepared.evaluate()

        self.assertIs(outcome.withhold_reason, ConstructionWithholdReason.GATE_UNCERTAIN)
        self.assertEqual((harness.gate.calls, harness.sink.calls), (1, 0))

    def test_codec_snapshot_mutation_and_reveal_revocation_call_no_provider(self) -> None:
        for callback_point in ("validate", "encode"):
            provider_calls = 0

            def provider(_request: object) -> dict[str, object]:
                nonlocal provider_calls
                provider_calls += 1
                return {"blocks": ["provider"]}

            value = snapshot("candidate")

            def mutate(candidate: _ConstructionSubjectSnapshot) -> None:
                object.__setattr__(candidate, "payload", snapshot(CANARY).payload)

            codec = SnapshotCodec(
                on_validate=mutate if callback_point == "validate" else None,
                on_encode=mutate if callback_point == "encode" else None,
            )
            result = _invoke_once(handler=provider, codec=codec, value=value)
            with self.subTest(callback=callback_point):
                self.assertIn(
                    result.state,
                    (ConstructionStageResultState.INVALID, ConstructionStageResultState.UNCERTAIN),
                )
                self.assertEqual(provider_calls, 0)

        revoked = False
        provider_calls = 0

        def revoke(_value: _ConstructionSubjectSnapshot) -> None:
            nonlocal revoked
            revoked = True

        def provider(_request: object) -> dict[str, object]:
            nonlocal provider_calls
            provider_calls += 1
            return {"blocks": ["provider"]}

        result = _invoke_once(
            handler=provider,
            codec=SnapshotCodec(on_encode=revoke),
            revalidate=lambda *_args, **_kwargs: (
                ConstructionAdmissionReason.AUTHORITY_DENIED
                if revoked
                else ConstructionAdmissionReason.CURRENT
            ),
        )
        self.assertIs(result.state, ConstructionStageResultState.UNCERTAIN)
        self.assertEqual(provider_calls, 0)

    def test_runtime_stop_linearizes_after_inflight_contextless_handler(self) -> None:
        runtime = RuntimeFixture()
        plan = make_plan(stage_count=1)
        codec = SnapshotCodec()
        entered = Event()
        release = Event()
        stop_finished = Event()
        provider_calls = 0

        def provider(_request: object) -> dict[str, object]:
            nonlocal provider_calls
            provider_calls += 1
            entered.set()
            if not release.wait(timeout=2):
                raise RuntimeError("test provider release timed out")
            return {"blocks": ["after-stop-request"]}

        binding = invocation_operator(
            plan=plan,
            stage=plan.stages[0],
            codec=codec,
            runtime_fence=runtime.fence,
            handler=provider,
        )
        value = snapshot("candidate")
        scope = runtime.fence.open_scope()

        def invoke():
            return _invoke_bound_construction_operator(
                binding=binding,
                snapshot=value,
                expected_subject_commitment=value.commitment,
                runtime_scope=scope,
            )

        def stop() -> None:
            runtime.stop()
            stop_finished.set()

        try:
            with (
                patch.object(
                    invocation_module,
                    "_revalidate_construction_operator_binding",
                    return_value=ConstructionAdmissionReason.CURRENT,
                ),
                patch.object(
                    invocation_module,
                    "validate_capability_contract_instance",
                    return_value=None,
                ),
                ThreadPoolExecutor(max_workers=2) as executor,
            ):
                invocation_future = executor.submit(invoke)
                self.assertTrue(entered.wait(timeout=1))
                stop_future = executor.submit(stop)
                self.assertFalse(stop_finished.wait(timeout=0.05))
                release.set()
                result = invocation_future.result(timeout=2)
                stop_future.result(timeout=2)

            self.assertIs(result.state, ConstructionStageResultState.SUCCEEDED)
            self.assertEqual(provider_calls, 1)
            self.assertFalse(runtime.fence.current(scope))
            self.assertEqual(runtime.active_scope_count(), 0)
        finally:
            release.set()
            _revoke_construction_scope(scope)
            runtime.close()

    def test_completed_future_and_task_consume_nested_failed_future_without_leak(self) -> None:
        class FutureSubclass(asyncio.Future[object]):
            pass

        for outer_kind in ("future-subclass", "task"):
            loop = asyncio.new_event_loop()
            contexts: list[dict[str, object]] = []
            loop.set_exception_handler(
                lambda _loop, context, captured=contexts: captured.append(context)
            )
            inner = loop.create_future()
            inner.set_exception(RuntimeError(CANARY))
            if outer_kind == "future-subclass":
                outer: object = FutureSubclass(loop=loop)
                outer.set_result(inner)  # type: ignore[attr-defined]
            else:

                async def return_inner(nested: object = inner) -> object:
                    return nested

                outer = loop.create_task(return_inner())
                loop.run_until_complete(outer)

            def provider(_request: object, escaped: object = outer) -> object:
                return escaped

            try:
                result = _invoke_once(handler=provider)
                loop.run_until_complete(asyncio.sleep(0))
                gc.collect()
                loop.run_until_complete(asyncio.sleep(0))
                with self.subTest(outer=outer_kind):
                    self.assertIs(result.state, ConstructionStageResultState.UNCERTAIN)
                    self.assertFalse(inner._log_traceback)
                    self.assertNotIn(CANARY, repr(contexts))
            finally:
                loop.close()

    def test_task_completion_does_not_invoke_nested_result_class_hook(self) -> None:
        class_reads: list[str] = []

        class HostileNestedResult:
            @property
            def __class__(self):
                class_reads.append("read")
                raise RuntimeError(CANARY)

        loop = asyncio.new_event_loop()
        contexts: list[dict[str, object]] = []
        loop.set_exception_handler(lambda _loop, context: contexts.append(context))
        hostile = HostileNestedResult()

        async def return_hostile_after_cancel() -> object:
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                return hostile

        task = loop.create_task(return_hostile_after_cancel())
        loop.run_until_complete(asyncio.sleep(0))

        def provider(_request: object) -> object:
            return task

        try:
            result = _invoke_once(handler=provider)
            for _ in range(3):
                loop.run_until_complete(asyncio.sleep(0))
            self.assertIs(result.state, ConstructionStageResultState.UNCERTAIN)
            self.assertEqual(class_reads, [])
            self.assertEqual(contexts, [])
            self.assertNotIn(CANARY, repr(contexts))
        finally:
            loop.close()

    def test_task_completion_callback_is_total_under_internal_failure(self) -> None:
        loop = asyncio.new_event_loop()
        contexts: list[dict[str, object]] = []
        loop.set_exception_handler(lambda _loop, context: contexts.append(context))

        async def return_after_cancel() -> object:
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                return object()

        task = loop.create_task(return_after_cancel())
        loop.run_until_complete(asyncio.sleep(0))

        def provider(_request: object) -> object:
            return task

        try:
            with patch.object(
                invocation_module,
                "_is_known_disposable_escape",
                side_effect=RuntimeError(CANARY),
            ):
                result = _invoke_once(handler=provider)
                for _ in range(3):
                    loop.run_until_complete(asyncio.sleep(0))
            self.assertIs(result.state, ConstructionStageResultState.UNCERTAIN)
            self.assertEqual(contexts, [])
            self.assertNotIn(CANARY, repr(contexts))
        finally:
            loop.close()

    def test_completed_future_cycles_settle_without_callback_storm(self) -> None:
        for cycle_kind in ("self", "pair"):
            loop = asyncio.new_event_loop()
            contexts: list[dict[str, object]] = []
            loop.set_exception_handler(
                lambda _loop, context, captured=contexts: captured.append(context)
            )
            first = loop.create_future()
            if cycle_kind == "self":
                first.set_result(first)
            else:
                second = loop.create_future()
                first.set_result(second)
                second.set_result(first)

            def provider(_request: object, escaped: object = first) -> object:
                return escaped

            try:
                result = _invoke_once(handler=provider)
                for _ in range(3):
                    loop.run_until_complete(asyncio.sleep(0))
                with self.subTest(cycle=cycle_kind):
                    self.assertIs(result.state, ConstructionStageResultState.UNCERTAIN)
                    self.assertEqual(len(loop._ready), 0)
                    self.assertEqual(contexts, [])
            finally:
                loop.close()

    def test_deep_future_chain_drains_terminal_failure_in_bounded_batches(self) -> None:
        loop = asyncio.new_event_loop()
        contexts: list[dict[str, object]] = []
        loop.set_exception_handler(lambda _loop, context: contexts.append(context))
        terminal = loop.create_future()
        terminal.set_exception(RuntimeError(CANARY))
        outer: asyncio.Future[object] = terminal
        for _ in range(64):
            wrapper = loop.create_future()
            wrapper.set_result(outer)
            outer = wrapper
        escaped = outer

        def provider(_request: object, value: object = escaped) -> object:
            return value

        try:
            result = _invoke_once(handler=provider)
            self.assertIs(result.state, ConstructionStageResultState.UNCERTAIN)
            self.assertFalse(terminal._log_traceback)
            loop.close()
            del provider, escaped, outer, wrapper, terminal
            gc.collect()
            self.assertEqual(contexts, [])
        finally:
            if not loop.is_closed():
                loop.close()

    def test_custom_awaitable_is_uncertain_without_plugin_cleanup_calls(self) -> None:
        class CustomAwaitable:
            def __init__(self) -> None:
                self.cleanup_calls = 0

            def __await__(self):
                if False:
                    yield None
                return None

            def close(self) -> None:
                self.cleanup_calls += 1

            def cancel(self) -> None:
                self.cleanup_calls += 1

            def aclose(self) -> None:
                self.cleanup_calls += 1

        escaped = CustomAwaitable()

        def provider(_request: object) -> object:
            return escaped

        result = _invoke_once(handler=provider)

        self.assertIs(result.state, ConstructionStageResultState.UNCERTAIN)
        self.assertEqual(escaped.cleanup_calls, 0)

    def test_claims_require_canonical_execution_plan_release_and_exact_evaluator_action(
        self,
    ) -> None:
        plan = make_plan(stage_count=0)
        execution_id = ConstructionExecutionId("execution:claim-adversarial")
        evaluator, action = _ready_sink_action(plan, execution_id)
        claims = _ConstructionFlowClaimRegistry()

        self.assertFalse(claims.claim_release(plan=plan, action=action))
        self.assertTrue(claims.claim_execution(plan=plan, execution_id=execution_id))
        self.assertFalse(
            claims.claim_execution(
                plan=plan,
                execution_id=ConstructionExecutionId("execution:different-owner"),
            )
        )
        drifted_preparation = ConstructionPlanPolicy.prepare(
            replace(
                make_request(stage_count=0),
                sink=replace(
                    make_request(stage_count=0).sink,
                    destination_scope_commitment=digest("drifted-destination"),
                ),
            )
        )
        self.assertIsNotNone(drifted_preparation.plan)
        self.assertEqual(drifted_preparation.plan.operation_id, plan.operation_id)  # type: ignore[union-attr]
        self.assertFalse(
            claims.claim_execution(
                plan=drifted_preparation.plan,  # type: ignore[arg-type]
                execution_id=execution_id,
            )
        )
        self.assertFalse(
            claims.claim_release(plan=drifted_preparation.plan, action=action)  # type: ignore[arg-type]
        )
        forged_gate_result = digest("forged-gate-result")
        forged_redundant_field = replace(
            action,
            gate_result_commitment=forged_gate_result,
        )
        self.assertEqual(forged_redundant_field.release_commitment, action.release_commitment)
        self.assertFalse(claims.claim_release(plan=plan, action=forged_redundant_field))
        self.assertTrue(claims.claim_release(plan=plan, action=action))

        forged = replace(
            action,
            gate_result_commitment=forged_gate_result,
            release_commitment=approved_release_commitment(
                execution_id=action.execution_id,
                plan_commitment=action.plan_commitment,
                execution_commitment=action.execution_commitment,
                generation_commitment=action.generation.generation_commitment,
                gate_result_commitment=forged_gate_result,
                sink_binding_commitment=action.sink_binding_commitment,
            ),
        )
        self.assertNotEqual(forged, action)

        with self.assertRaises(ConstructionFlowTransitionError):
            evaluator.claim_sink_dispatch(forged)
        evaluator.claim_sink_dispatch(action)
        with self.assertRaises(ConstructionFlowTransitionError):
            evaluator.claim_sink_dispatch(action)

    def _assert_fixed_error(self, error: BaseException) -> None:
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__)
        exposed = "".join(traceback.format_exception(error)) + repr(error)
        self.assertNotIn(CANARY, exposed)


def _invoke_once(
    *,
    handler: object,
    codec: SnapshotCodec | None = None,
    value: _ConstructionSubjectSnapshot | None = None,
    revalidate: object | None = None,
):
    runtime = RuntimeFixture()
    plan = make_plan(stage_count=1)
    actual_codec = codec or SnapshotCodec()
    actual_value = value or snapshot("candidate")
    binding = invocation_operator(
        plan=plan,
        stage=plan.stages[0],
        codec=actual_codec,
        runtime_fence=runtime.fence,
        handler=handler,  # type: ignore[arg-type]
    )
    scope = runtime.fence.open_scope()
    admission = revalidate or (lambda *_args, **_kwargs: ConstructionAdmissionReason.CURRENT)
    try:
        with (
            patch.object(
                invocation_module,
                "_revalidate_construction_operator_binding",
                side_effect=admission,  # type: ignore[arg-type]
            ),
            patch.object(
                invocation_module,
                "validate_capability_contract_instance",
                return_value=None,
            ),
        ):
            return _invoke_bound_construction_operator(
                binding=binding,
                snapshot=actual_value,
                expected_subject_commitment=actual_value.commitment,
                runtime_scope=scope,
            )
    finally:
        _revoke_construction_scope(scope)
        runtime.close()


def _ready_sink_action(
    plan: object,
    execution_id: ConstructionExecutionId,
) -> tuple[ConstructionFlowEvaluator, InvokeSinkAction]:
    evaluator = ConstructionFlowEvaluator.open(plan=plan, execution_id=execution_id)  # type: ignore[arg-type]
    source_action = evaluator.next_action()
    if type(source_action) is not CaptureSourceAction:
        raise AssertionError("source action unavailable")
    action = evaluator.record_source(
        source_action,
        ConstructionSourceRecord(
            execution_id=source_action.execution_id,
            plan_commitment=source_action.plan_commitment,
            source_binding_commitment=source_action.source_binding_commitment,
            source_result_commitment=digest("claim-source-result"),
            subject_contract=source_action.subject_contract,
            subject_commitment=snapshot("claim-subject").commitment,
        ),
    )
    if type(action) is not RevalidateGateAction:
        raise AssertionError("gate revalidation unavailable")
    action = evaluator.record_gate_admission(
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
    if type(action) is not EvaluateGateAction:
        raise AssertionError("gate action unavailable")
    action = evaluator.record_gate_result(
        action,
        ConstructionGateRecord(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            gate_binding_commitment=action.gate_binding_commitment,
            generation_commitment=action.generation.generation_commitment,
            state=ConstructionGateResultState.SUCCEEDED,
            verdict=ConstructionGateVerdict.ALLOW,
        ),
    )
    if type(action) is not RevalidateSinkAction:
        raise AssertionError("sink revalidation unavailable")
    action = evaluator.record_sink_admission(
        action,
        ConstructionSinkAdmission(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            sink_binding_commitment=action.sink_binding_commitment,
            generation_commitment=action.generation.generation_commitment,
            release_commitment=action.release_commitment,
            state=ConstructionAdmissionState.ADMITTED,
            reason=ConstructionAdmissionReason.CURRENT,
        ),
    )
    if type(action) is not InvokeSinkAction:
        raise AssertionError("sink action unavailable")
    return evaluator, action


if __name__ == "__main__":
    unittest.main()
