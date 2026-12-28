from __future__ import annotations

import unittest
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.runtime.agent_worker.host_protocol import (
    _dispatch_host_operation,
)
from branespace.app.runtime.agent_worker.semantic_protocol import (
    _AgentRunSequentialWorkerOperationRequest,
    _AgentRunSequentialWorkerOperationResult,
)
from branespace.app.services.agents.tools.execution.protocol import FunctionToolProtocolState
from branespace.app.services.agents.tools.execution.worker_context import (
    _build_function_tool_worker_context,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    HISTORICAL_MAXIMUM_MODEL_ROUNDS,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.tools.agent.authority.scopes import FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    ToolTranscriptHandle,
)
from tests.contract.tools.agent.test_binding_authority import DIGEST, typed_binding_payload
from tests.unit.app.runtime.test_agent_run_worker_context import (
    _computer_plan,
    _Exchange,
    _request,
    _settings,
)


def model_response(**fields):
    return {
        "schema_id": "agent.run.sequential.model_callback_result.v2",
        "schema_version": 2,
        "transcript_ordinal": 1,
    } | fields


def observation(call, *, settlement="failed", confirmed=False):
    success = settlement == "succeeded"
    return {
        "schema_id": "agent.run.sequential.tool_observation.v1",
        "schema_version": 1,
        "model_call_id": call,
        "tool_alias": "tool_0001",
        "settlement": settlement,
        "failure_kind": None if success else "provider_failed",
        "effect_certainty": "confirmed" if confirmed else "no_effect",
        "stage": "response",
        "recovery": "stop" if confirmed and not success else "engine_may_replan",
        "diagnostic_code": None if success else "provider_failed",
    }


def worker_fixture(**policy):
    bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
    exchange = _Exchange()
    call = str(uuid4())
    exchange.responses["tool_model_inference"] = model_response(
        response_kind="tool_proposal",
        proposal_ordinal=1,
        tool_ordinal=1,
        model_call_id=call,
        arguments_canonical_json='{"document_id":"one"}',
    )
    exchange.responses["tool_use"] = {
        "schema_id": "agent.run.tool_use.response.v1",
        "schema_version": 1,
        "proposal_ordinal": 1,
        "result_ordinal": None,
        "transcript_ordinal": 1,
        "observation": observation(call),
    }
    request, context = _build_function_tool_worker_context(
        request=_request(),
        execution_profile=FUNCTION_TOOLS_PROFILE,
        binding_digest=DIGEST,
        memory_mode="bound",
        plugin_settings=_settings(),
        computer_plan=_computer_plan(),
        exchange=exchange,
        image_generation_available=True,
        web_search_available=True,
        tool_definitions=[item.definition.payload for item in bindings.bindings],
        tool_binding_set_digest=bindings.digest,
        **policy,
    )
    layout = context.seal_base_blocks(request["goal"])
    return context, exchange, layout, call


def _base_model_request(operation: str):
    return _AgentRunSequentialWorkerOperationRequest(
        operation,
        2,
        {
            "layout": [{"kind": "base", "handle_ordinal": 0}],
            "generation": {},
            "transcript_ordinal": None,
        },
    )


class FunctionToolWorkerContextTests(unittest.TestCase):
    def model(self, context, layout, transcript=None):
        return context.invoke_bound_tool_model_inference(
            layout=layout, generation={}, transcript=transcript
        )

    def test_explicit_invalid_round_budget_does_not_use_the_legacy_default(self):
        definitions = [SavedToolBinding(typed_binding_payload()).definition.payload]
        for invalid in (None, True, False, 0, -1, 1.5, 42.0, "42", MAX_EXACT_INTEGER + 1):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    worker_fixture(maximum_model_rounds=invalid)
                with self.assertRaises(ValueError):
                    FunctionToolProtocolState(definitions, maximum_model_rounds=invalid)
        context, _, _, _ = worker_fixture()
        self.assertEqual(context.maximum_model_rounds, HISTORICAL_MAXIMUM_MODEL_ROUNDS)
        self.assertEqual(
            FunctionToolProtocolState(definitions).maximum_model_rounds,
            HISTORICAL_MAXIMUM_MODEL_ROUNDS,
        )

    def test_composed_error_frames_keep_exact_v2_operation_role(self):
        request = _base_model_request("tool_model_composed_inference")
        failure = _dispatch_host_operation(SimpleNamespace(), request)
        self.assertEqual(failure.state, "failed")
        expected = {
            "schema_id": "agent.run.sequential.callback_error.v2",
            "schema_version": 2,
            "role": "tool_model_composed_inference",
            "reason": "unavailable",
        }
        self.assertEqual(dict(failure.result), expected)
        for mutation in (
            {"role": "tool_model_inference"},
            {"schema_version": 1},
            {"schema_version": True},
            {"schema_id": "agent.run.sequential.callback_error.v1"},
            {"reason": "private arbitrary error"},
        ):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                _AgentRunSequentialWorkerOperationResult(
                    request.operation, 2, "failed", expected | mutation
                )
        context, exchange, layout, _ = worker_fixture()
        exchange.responses[request.operation] = expected
        with self.assertRaises(RuntimeError):
            context.invoke_bound_composed_tool_model_inference(layout=layout, generation={})
        self.assertTrue(context._snapshot().revoked)

    def test_wrong_model_order_and_transcript_are_rejected_before_exchange(self):
        for mode in ("pending", "foreign_transcript"):
            context, exchange, layout, _ = worker_fixture()
            proposal = self.model(context, layout).result
            if mode == "foreign_transcript":
                context.invoke_bound_tool(
                    proposal=proposal.handle, tool=proposal.tool, arguments=proposal.arguments
                )
            before = len(exchange.calls)
            with self.assertRaises(RuntimeError):
                self.model(context, layout, ToolTranscriptHandle())
            self.assertEqual(len(exchange.calls), before)

    def test_bad_host_result_correlation_ordinals_or_material_revoke_context(self):
        for change in (
            {"result_ordinal": 1},
            {"proposal_ordinal": True},
            {"transcript_ordinal": 2},
            {"text_content": "private raw result"},
            {"observation": observation(str(uuid4()))},
        ):
            with self.subTest(change=change):
                context, exchange, layout, _ = worker_fixture()
                proposal = self.model(context, layout).result
                exchange.responses["tool_use"].update(change)
                with self.assertRaisesRegex(RuntimeError, "agent callback failed"):
                    context.invoke_bound_tool(
                        proposal=proposal.handle, tool=proposal.tool, arguments=proposal.arguments
                    )
                self.assertTrue(context._snapshot().revoked)
                self.assertFalse(context._function_handles)

    def test_native_callbacks_cannot_interleave_pending_proposal_or_follow_stop(self):
        callbacks = (
            lambda context: context.execute_bound_computer(
                request={
                    "schema_version": 1,
                    "executable": "/bin/printf",
                    "arguments": ["hello"],
                    "cwd": "/tmp",
                }
            ),
            lambda context: context.generate_bound_image(
                prompt="circle", display_name="circle.png"
            ),
            lambda context: context.search_bound_web(query="bounded query"),
            lambda context: context.recall_bound_memory(),
        )
        for stopped in (False, True):
            for ordinal, invoke in enumerate(callbacks):
                with self.subTest(stopped=stopped, native_role=ordinal):
                    context, exchange, layout, call = worker_fixture()
                    proposal = self.model(context, layout).result
                    if stopped:
                        exchange.responses["tool_use"]["observation"] = observation(
                            call, confirmed=True
                        )
                        context.invoke_bound_tool(
                            proposal=proposal.handle,
                            tool=proposal.tool,
                            arguments=proposal.arguments,
                        )
                    before = len(exchange.calls)
                    with self.assertRaisesRegex(RuntimeError, "agent callback failed"):
                        invoke(context)
                    self.assertEqual(len(exchange.calls), before)
                    self.assertTrue(context._snapshot().revoked)

    def test_retained_memory_computer_native_and_activity_callbacks_keep_v1_wire_shapes(self):
        context, exchange, _, _ = worker_fixture()
        self.assertEqual(context.recall_bound_memory()["state"], "contributed")
        context.search_bound_web(query="bounded query")
        context.generate_bound_image(prompt="circle", display_name="circle.png")
        context.emit_activity("status", {"message": "Working"})
        self.assertEqual(
            [call[0] for call in exchange.calls],
            ["seal_base", "memory_recall", "web_search", "image_generation", "emit_activity"],
        )


if __name__ == "__main__":
    unittest.main()
