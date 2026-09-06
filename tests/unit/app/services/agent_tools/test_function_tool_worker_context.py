from __future__ import annotations

import unittest
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.runtime.agent_run_worker_context import (
    _build_agent_run_sequential_worker_context,
)
from branespace.app.runtime.agent_run_worker_host_protocol import (
    _admit_operation_request,
    _AgentRunSequentialWorkerOperationState,
)
from branespace.app.runtime.agent_run_worker_semantic_protocol import (
    _AgentRunSequentialWorkerOperationRequest,
)
from branespace.app.services.agent_tools.function_tool_protocol import FunctionToolProtocolState
from branespace.app.services.agent_tools.function_tool_worker_context import (
    _build_function_tool_worker_context,
)
from branespace.kernel.domain.agent_tools.authority import FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.agent_tools.bindings import SavedToolBinding, SavedToolBindingSet
from branespace.kernel.domain.agent_tools.worker_values import (
    ToolHandle,
    ToolObservation,
    ToolResultHandle,
    ToolTranscriptHandle,
    ValidatedToolProposal,
)
from branespace.kernel.domain.models.model_inference_tools import ModelAssistantOutput
from tests.contract.tools.test_binding_authority import DIGEST, typed_binding_payload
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


def worker_fixture():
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
    )
    layout = context.seal_base_blocks(request["goal"])
    return context, exchange, layout, call


class FunctionToolWorkerContextTests(unittest.TestCase):
    def model(self, context, layout, transcript=None):
        return context.invoke_bound_tool_model_inference(
            layout=layout, generation={}, transcript=transcript
        )

    def test_known_failure_is_successful_callback_and_next_model_can_finish(self):
        context, exchange, layout, _ = worker_fixture()
        self.assertEqual(
            (context.schema_id, context.schema_version),
            ("agent.run.sequential.provider_context.v2", 2),
        )
        response = self.model(context, layout)
        self.assertIs(type(response.result), ValidatedToolProposal)
        proposal = response.result
        result = context.invoke_bound_tool(
            proposal=proposal.handle, tool=proposal.tool, arguments=proposal.arguments
        )
        self.assertIs(type(result.observation), ToolObservation)
        self.assertEqual(result.observation.payload["settlement"], "failed")
        self.assertIsNone(result.result)
        self.assertIs(result.transcript, response.transcript)
        self.assertFalse(context._snapshot().revoked)
        exchange.responses["tool_model_inference"] = model_response(
            response_kind="assistant",
            assistant_text="The tool failed; here is the limitation.",
            stop_reason="complete",
        )
        final = self.model(context, layout, result.transcript)
        self.assertIs(type(final.result), ModelAssistantOutput)
        self.assertEqual(context._snapshot().callback_successes, 3)
        self.assertEqual(exchange.calls[-1][1]["transcript_ordinal"], 1)

    def test_success_exposes_only_opaque_handles_and_never_result_material(self):
        context, exchange, layout, call = worker_fixture()
        exchange.responses["tool_use"].update(
            observation=observation(call, settlement="succeeded"), result_ordinal=1
        )
        proposal = self.model(context, layout).result
        result = context.invoke_bound_tool(
            proposal=proposal.handle, tool=proposal.tool, arguments=proposal.arguments
        )
        self.assertIs(type(result.result), ToolResultHandle)
        self.assertFalse(hasattr(result.result, "payload"))
        self.assertIs(type(result.transcript), ToolTranscriptHandle)
        self.assertEqual(len(context.tool_definitions), 1)
        context._freeze_after_handler_return()
        self.assertFalse(
            context._function_handles or context._tool_ordinals or context._pending_tool
        )
        with self.assertRaises(RuntimeError):
            self.model(context, layout, result.transcript)

    def test_worker_cannot_invent_or_substitute_an_admitted_proposal(self):
        for change in ("arguments", "tool", "cross_run"):
            with self.subTest(change=change):
                context, exchange, layout, _ = worker_fixture()
                proposal = self.model(context, layout).result
                supplied = dict(
                    proposal=proposal.handle, tool=proposal.tool, arguments=proposal.arguments
                )
                if change == "arguments":
                    supplied["arguments"] = {"document_id": "other"}
                elif change == "tool":
                    supplied["tool"] = ToolHandle()
                else:
                    other, _, other_layout, _ = worker_fixture()
                    supplied["proposal"] = self.model(other, other_layout).result.handle
                before = len(exchange.calls)
                with self.assertRaises(RuntimeError):
                    context.invoke_bound_tool(**supplied)
                self.assertEqual(len(exchange.calls), before)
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

    def test_confirmed_failure_allows_final_answer_but_no_further_tool(self):
        context, exchange, layout, call = worker_fixture()
        exchange.responses["tool_use"]["observation"] = observation(call, confirmed=True)
        proposal = self.model(context, layout).result
        result = context.invoke_bound_tool(
            proposal=proposal.handle, tool=proposal.tool, arguments=proposal.arguments
        )
        self.assertEqual(result.observation.payload["recovery"], "stop")
        exchange.responses["tool_model_inference"] = model_response(
            response_kind="assistant",
            assistant_text="The effect occurred; continuing is unsafe.",
            stop_reason="complete",
        )
        self.assertIs(
            type(self.model(context, layout, result.transcript).result), ModelAssistantOutput
        )

    def test_v1_model_callback_cannot_run_in_v2_and_old_factory_rejects_new_profile(self):
        context, exchange, layout, _ = worker_fixture()
        before = len(exchange.calls)
        with self.assertRaises(RuntimeError):
            context.invoke_bound_model_inference(layout=layout, generation={})
        self.assertEqual(len(exchange.calls), before)
        with self.assertRaises(ValueError):
            _build_agent_run_sequential_worker_context(
                request=_request(),
                execution_profile=FUNCTION_TOOLS_PROFILE,
                binding_digest=DIGEST,
                memory_mode="disabled",
                plugin_settings=_settings(),
                computer_plan=_computer_plan(),
                exchange=exchange,
            )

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

    def test_parent_independently_rejects_native_requests_while_pending_or_stopped(self):
        for stopped in (False, True):
            context, exchange, _, _ = worker_fixture()
            state = _AgentRunSequentialWorkerOperationState()
            state.function_tools = FunctionToolProtocolState(
                [item.definition.payload for item in context.tool_definitions]
            )
            state.function_tools.observe(
                "tool_model_inference", exchange.responses["tool_model_inference"]
            )
            if stopped:
                exchange.responses["tool_use"]["observation"]["effect_certainty"] = "confirmed"
                exchange.responses["tool_use"]["observation"]["recovery"] = "stop"
                state.function_tools.observe("tool_use", exchange.responses["tool_use"])
            for role, payload in (
                ("computer_execution", {"request": {}}),
                ("image_generation", {"prompt": "circle", "display_name": "circle.png"}),
                ("web_search", {"query": "bounded query"}),
                ("memory_recall", {}),
            ):
                with self.subTest(stopped=stopped, role=role):
                    request = _AgentRunSequentialWorkerOperationRequest(role, 3, payload)
                    with self.assertRaisesRegex(ValueError, "continuation is unavailable"):
                        _admit_operation_request(
                            request,
                            semantic_input=SimpleNamespace(
                                provider_context={"execution_profile": FUNCTION_TOOLS_PROFILE}
                            ),
                            state=state,
                        )
            self.assertEqual((state.computer_count, state.memory_recalled), (0, False))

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
