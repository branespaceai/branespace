from __future__ import annotations

import threading
import unittest

from branespace.app.services.agent_runs.core.context import (
    AgentRunBoundModelAttemptResult,
    AgentRunContextUnavailable,
    AgentRunOperationBindingContext,
    AgentRunProviderInvocationContext,
    BoundModelAttemptController,
)
from branespace.app.services.models.inference.dtos import BoundModelInferenceInvocationResult
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
)

BINDING_DIGEST = "sha256:" + ("1" * 64)


def successful_provider_result() -> BoundModelInferenceInvocationResult:
    return BoundModelInferenceInvocationResult(
        invocation_state="succeeded",
        invocation_reason="model response valid",
        response_envelope={"data": "transient"},
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
        trace_state="recorded",
        trace_reason="trace event recorded.",
        trace_event_id="trace-1",
        trace_event_sequence=1,
    )


def successful_attempt() -> AgentRunBoundModelAttemptResult:
    return AgentRunBoundModelAttemptResult(
        attempt_state="succeeded",
        provider_result=successful_provider_result(),
        child_model_invocation_id="child-1",
    )


def binding_context() -> AgentRunOperationBindingContext:
    return AgentRunOperationBindingContext(
        schema_version=1,
        execution_profile=AGENT_RUN_EXECUTION_PROFILE,
        binding_digest=BINDING_DIGEST,
    )


class AgentRunProviderInvocationContextTests(unittest.TestCase):
    def test_context_exposes_only_binding_and_bound_model_operation(self) -> None:
        controller = BoundModelAttemptController(lambda _payload: successful_attempt())
        context = AgentRunProviderInvocationContext(
            operation_binding_context=binding_context(),
            controller=controller,
        )

        self.assertEqual(context.operation_binding_context.binding_digest, BINDING_DIGEST)
        self.assertTrue(callable(context.invoke_bound_model_inference))
        for forbidden in (
            "require_default_connection",
            "require_secret",
            "invoke_capability",
            "create_job",
            "create_run",
            "create_move",
            "append_event",
            "create_relation",
            "database",
            "transaction",
        ):
            self.assertFalse(hasattr(context, forbidden), forbidden)

    def test_one_active_scope_attempt_reaches_host_once(self) -> None:
        payloads: list[object] = []
        controller = BoundModelAttemptController(
            lambda payload: payloads.append(payload) or successful_attempt()
        )
        context = AgentRunProviderInvocationContext(
            operation_binding_context=binding_context(),
            controller=controller,
        )

        result = context.invoke_bound_model_inference({"input": "transient"})
        snapshot = context._freeze_and_revoke()

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(payloads, [{"input": "transient"}])
        self.assertEqual(snapshot.callback_attempt_count, 1)
        self.assertFalse(snapshot.cardinality_violated)
        self.assertEqual(snapshot.attempt, successful_attempt())

    def test_second_active_scope_attempt_poisoned_without_second_host_call(self) -> None:
        call_count = 0

        def host_attempt(_payload: object) -> AgentRunBoundModelAttemptResult:
            nonlocal call_count
            call_count += 1
            return successful_attempt()

        controller = BoundModelAttemptController(host_attempt)
        context = AgentRunProviderInvocationContext(
            operation_binding_context=binding_context(),
            controller=controller,
        )
        context.invoke_bound_model_inference({})

        with self.assertRaisesRegex(AgentRunContextUnavailable, "unavailable"):
            context.invoke_bound_model_inference({})

        snapshot = context._freeze_and_revoke()
        self.assertEqual(call_count, 1)
        self.assertEqual(snapshot.callback_attempt_count, 1)
        self.assertTrue(snapshot.cardinality_violated)

    def test_cross_thread_active_attempt_poisoned_without_host_work(self) -> None:
        call_count = 0

        def host_attempt(_payload: object) -> AgentRunBoundModelAttemptResult:
            nonlocal call_count
            call_count += 1
            return successful_attempt()

        controller = BoundModelAttemptController(host_attempt)
        context = AgentRunProviderInvocationContext(
            operation_binding_context=binding_context(),
            controller=controller,
        )
        errors: list[BaseException] = []

        def invoke() -> None:
            try:
                context.invoke_bound_model_inference({})
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=invoke)
        thread.start()
        thread.join()

        snapshot = context._freeze_and_revoke()
        self.assertEqual(call_count, 0)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], AgentRunContextUnavailable)
        self.assertEqual(snapshot.callback_attempt_count, 0)
        self.assertTrue(snapshot.cardinality_violated)

    def test_cross_thread_violation_prevents_later_owner_thread_host_work(self) -> None:
        call_count = 0

        def host_attempt(_payload: object) -> AgentRunBoundModelAttemptResult:
            nonlocal call_count
            call_count += 1
            return successful_attempt()

        controller = BoundModelAttemptController(host_attempt)
        context = AgentRunProviderInvocationContext(
            operation_binding_context=binding_context(),
            controller=controller,
        )
        errors: list[BaseException] = []

        def invoke_from_foreign_thread() -> None:
            try:
                context.invoke_bound_model_inference({})
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=invoke_from_foreign_thread)
        thread.start()
        thread.join()

        with self.assertRaises(AgentRunContextUnavailable):
            context.invoke_bound_model_inference({})

        snapshot = context._freeze_and_revoke()
        self.assertEqual(call_count, 0)
        self.assertEqual(len(errors), 1)
        self.assertEqual(snapshot.callback_attempt_count, 0)
        self.assertTrue(snapshot.cardinality_violated)

    def test_reentrant_attempt_poisoned_without_second_host_call(self) -> None:
        controller: BoundModelAttemptController
        host_calls = 0

        def host_attempt(_payload: object) -> AgentRunBoundModelAttemptResult:
            nonlocal host_calls
            host_calls += 1
            with self.assertRaises(AgentRunContextUnavailable):
                controller.invoke({"reentrant": True})
            return successful_attempt()

        controller = BoundModelAttemptController(host_attempt)
        context = AgentRunProviderInvocationContext(
            operation_binding_context=binding_context(),
            controller=controller,
        )

        context.invoke_bound_model_inference({})
        snapshot = context._freeze_and_revoke()

        self.assertEqual(host_calls, 1)
        self.assertTrue(snapshot.cardinality_violated)

    def test_post_revoke_attempt_is_side_effect_free_and_cannot_change_snapshot(self) -> None:
        call_count = 0

        def host_attempt(_payload: object) -> AgentRunBoundModelAttemptResult:
            nonlocal call_count
            call_count += 1
            return successful_attempt()

        controller = BoundModelAttemptController(host_attempt)
        context = AgentRunProviderInvocationContext(
            operation_binding_context=binding_context(),
            controller=controller,
        )
        context.invoke_bound_model_inference({})
        before = context._freeze_and_revoke()

        with self.assertRaises(AgentRunContextUnavailable):
            context.invoke_bound_model_inference({"retained": True})
        after = context._freeze_and_revoke()

        self.assertEqual(call_count, 1)
        self.assertIs(before, after)
        self.assertFalse(after.cardinality_violated)

    def test_zero_call_snapshot_remains_distinct_from_cardinality_violation(self) -> None:
        context = AgentRunProviderInvocationContext(
            operation_binding_context=binding_context(),
            controller=BoundModelAttemptController(lambda _payload: successful_attempt()),
        )

        snapshot = context._freeze_and_revoke()

        self.assertEqual(snapshot.callback_attempt_count, 0)
        self.assertFalse(snapshot.cardinality_violated)
        self.assertIsNone(snapshot.attempt)


if __name__ == "__main__":
    unittest.main()
