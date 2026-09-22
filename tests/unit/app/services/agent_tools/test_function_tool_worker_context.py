from __future__ import annotations

import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.context import (
    _build_agent_run_sequential_worker_context,
)
from branespace.app.runtime.agent_worker.host_protocol import (
    _admit_operation_request,
    _AgentRunSequentialWorkerOperationState,
    _dispatch_host_operation,
    _send_callback_result_in_delivery_window,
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
    AgentRunPolicy,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.models.model_inference_tools import ModelAssistantOutput
from branespace.kernel.domain.tools.agent.authority.scopes import FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    ToolHandle,
    ToolObservation,
    ToolResultHandle,
    ToolTranscriptHandle,
    ValidatedToolProposal,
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


class FunctionToolWorkerContextTests(unittest.TestCase):
    def model(self, context, layout, transcript=None):
        return context.invoke_bound_tool_model_inference(
            layout=layout, generation={}, transcript=transcript
        )

    def test_composed_callback_retains_typed_handles_and_shares_proposal_custody(self):
        context, exchange, base, _ = worker_fixture()
        memory = context.recall_bound_memory()["items"][0]["handle"]
        transient = context.seal_transient_blocks(({"type": "text", "text": "guidance"},))
        layout = (*transient, memory, *base)
        exchange.responses["tool_model_composed_inference"] = exchange.responses[
            "tool_model_inference"
        ]
        first = context.invoke_bound_composed_tool_model_inference(layout=layout, generation={})
        self.assertIs(type(first.result), ValidatedToolProposal)
        operation, payload = exchange.calls[-1]
        self.assertEqual(operation, "tool_model_composed_inference")
        self.assertEqual(set(payload), {"layout", "generation", "transcript_ordinal"})
        self.assertEqual(
            [(item["kind"], item["handle_ordinal"]) for item in payload["layout"]],
            [("transient", 0), ("memory", 0), ("base", 0)],
        )
        settled = context.invoke_bound_tool(
            proposal=first.result.handle,
            tool=first.result.tool,
            arguments=first.result.arguments,
        )
        exchange.responses["tool_model_inference"] = model_response(
            response_kind="assistant", assistant_text="Finished.", stop_reason="complete"
        )
        final = self.model(context, layout, settled.transcript)
        self.assertIs(final.transcript, first.transcript)
        self.assertIs(type(final.result), ModelAssistantOutput)
        self.assertEqual(context._model_call_count, 2)

    def test_flat_and_composed_callbacks_share_the_captured_round_budget(self):
        for supplied in ({}, {"maximum_model_rounds": 42}):
            with self.subTest(supplied=supplied):
                context, exchange, layout, _ = worker_fixture(**supplied)
                maximum = supplied.get("maximum_model_rounds", HISTORICAL_MAXIMUM_MODEL_ROUNDS)
                assistant = model_response(
                    response_kind="assistant", assistant_text="Continue.", stop_reason="complete"
                )
                names = ("tool_model_inference", "tool_model_composed_inference")
                exchange.responses.update({name: assistant for name in names})
                state = FunctionToolProtocolState(
                    [item.definition.payload for item in context.tool_definitions], **supplied
                )
                transcript = None
                for index in range(maximum):
                    operation = names[index % 2]
                    callback = (
                        context.invoke_bound_tool_model_inference
                        if index % 2 == 0
                        else context.invoke_bound_composed_tool_model_inference
                    )
                    response = callback(layout=layout, generation={}, transcript=transcript)
                    state.admit(operation, exchange.calls[-1][1])
                    state.observe(operation, assistant)
                    transcript = response.transcript
                self.assertEqual((context._model_call_count, state.model_calls), (maximum, maximum))
                before = len(exchange.calls)
                with self.assertRaises(RuntimeError):
                    context.invoke_bound_composed_tool_model_inference(
                        layout=layout, generation={}, transcript=transcript
                    )
                self.assertEqual(len(exchange.calls), before)
                for operation in names:
                    with self.assertRaisesRegex(ValueError, "model ordering"):
                        state.admit(operation, exchange.calls[-1][1])

    def test_captured_round_budget_is_immutable_and_accepts_exact_integers(self):
        for maximum in (1, 42, MAX_EXACT_INTEGER):
            with self.subTest(maximum=maximum):
                context, _, _, _ = worker_fixture(maximum_model_rounds=maximum)
                state = FunctionToolProtocolState(
                    [item.definition.payload for item in context.tool_definitions],
                    maximum_model_rounds=maximum,
                )
                self.assertEqual(context.maximum_model_rounds, maximum)
                self.assertEqual(state.maximum_model_rounds, maximum)
                with self.assertRaises(AttributeError):
                    context.maximum_model_rounds = maximum + 1
                with self.assertRaises(AttributeError):
                    context._maximum_model_rounds = maximum + 1
                with self.assertRaises(AttributeError):
                    state.maximum_model_rounds = maximum + 1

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

    def test_legacy_round_limit_does_not_follow_a_new_initial_policy_default(self):
        with patch.object(AgentRunPolicy.__init__, "__defaults__", (99,)):
            self.assertEqual(AgentRunPolicy().maximum_model_rounds, 99)
            context, _, _, _ = worker_fixture()
            definitions = [item.definition.payload for item in context.tool_definitions]
            self.assertEqual(context.maximum_model_rounds, HISTORICAL_MAXIMUM_MODEL_ROUNDS)
            self.assertEqual(
                FunctionToolProtocolState(definitions).maximum_model_rounds,
                HISTORICAL_MAXIMUM_MODEL_ROUNDS,
            )
            state = _AgentRunSequentialWorkerOperationState()
            state.base_count = 1
            _admit_operation_request(
                _AgentRunSequentialWorkerOperationRequest(
                    "tool_model_inference",
                    2,
                    {
                        "layout": [{"kind": "base", "handle_ordinal": 0}],
                        "generation": {},
                        "transcript_ordinal": None,
                    },
                ),
                semantic_input=SimpleNamespace(
                    provider_context={
                        "execution_profile": FUNCTION_TOOLS_PROFILE,
                        "tool_definitions": definitions,
                        "maximum_model_rounds": context.maximum_model_rounds,
                    }
                ),
                state=state,
            )
            self.assertEqual(
                state.function_tools.maximum_model_rounds, HISTORICAL_MAXIMUM_MODEL_ROUNDS
            )

    def test_parent_admission_requires_normalized_round_budget_metadata(self):
        context, _, _, _ = worker_fixture()
        metadata = {
            "execution_profile": FUNCTION_TOOLS_PROFILE,
            "tool_definitions": [item.definition.payload for item in context.tool_definitions],
        }
        request = _AgentRunSequentialWorkerOperationRequest(
            "tool_model_inference",
            2,
            {
                "layout": [{"kind": "base", "handle_ordinal": 0}],
                "generation": {},
                "transcript_ordinal": None,
            },
        )
        for supplied, error in (({}, KeyError), ({"maximum_model_rounds": None}, ValueError)):
            with self.subTest(supplied=supplied), self.assertRaises(error):
                state = _AgentRunSequentialWorkerOperationState()
                state.base_count = 1
                _admit_operation_request(
                    request,
                    semantic_input=SimpleNamespace(provider_context=metadata | supplied),
                    state=state,
                )

    def test_larger_round_budget_keeps_the_thirty_two_proposal_limit(self):
        context, exchange, layout, _ = worker_fixture(maximum_model_rounds=42)
        state = FunctionToolProtocolState(
            [item.definition.payload for item in context.tool_definitions], maximum_model_rounds=42
        )
        transcript = None
        for ordinal in range(1, 33):
            rejected = model_response(
                response_kind="rejected",
                proposal_ordinal=ordinal,
                observation=observation(str(uuid4()))
                | {
                    "failure_kind": "rejected",
                    "stage": "proposal",
                    "recovery": "tool_disabled_for_run",
                    "diagnostic_code": "tool_unavailable",
                },
            )
            exchange.responses["tool_model_inference"] = rejected
            response = self.model(context, layout, transcript)
            state.admit("tool_model_inference", exchange.calls[-1][1])
            state.observe("tool_model_inference", rejected)
            transcript = response.transcript
        too_many = model_response(
            response_kind="rejected",
            proposal_ordinal=33,
            observation=observation(str(uuid4()))
            | {
                "failure_kind": "rejected",
                "stage": "proposal",
                "recovery": "tool_disabled_for_run",
                "diagnostic_code": "tool_unavailable",
            },
        )
        exchange.responses["tool_model_inference"] = too_many
        with self.assertRaises(RuntimeError):
            self.model(context, layout, transcript)
        with self.assertRaises(ValueError):
            state.observe("tool_model_inference", too_many)
        self.assertEqual(state.proposals, 32)

    def test_composed_callback_rejects_foreign_duplicate_and_invented_handles(self):
        for mode in ("foreign", "duplicate", "invented", "foreign_transcript", "pending"):
            with self.subTest(mode=mode):
                context, exchange, layout, _ = worker_fixture()
                transcript = None
                if mode == "foreign":
                    _, _, layout, _ = worker_fixture()
                elif mode == "duplicate":
                    layout = layout + layout
                elif mode == "invented":
                    layout = (object(),)
                elif mode == "foreign_transcript":
                    transcript = ToolTranscriptHandle()
                else:
                    self.model(context, layout)
                before = len(exchange.calls)
                with self.assertRaises(RuntimeError):
                    context.invoke_bound_composed_tool_model_inference(
                        layout=layout, generation={}, transcript=transcript
                    )
                self.assertEqual(len(exchange.calls), before)
                self.assertTrue(context._snapshot().revoked)

    def test_parent_composed_admission_requires_exact_profile_fields_and_handles(self):
        context, _, _, _ = worker_fixture()
        semantic = SimpleNamespace(
            provider_context={
                "execution_profile": FUNCTION_TOOLS_PROFILE,
                "tool_definitions": [item.definition.payload for item in context.tool_definitions],
                "maximum_model_rounds": 42,
            }
        )
        valid = {
            "layout": [{"kind": "base", "handle_ordinal": 0}],
            "generation": {},
            "transcript_ordinal": None,
        }
        for mode in ("valid", "unknown_handle", "duplicate", "extra", "wrong_profile"):
            with self.subTest(mode=mode):
                state = _AgentRunSequentialWorkerOperationState()
                state.base_count = 1
                payload = dict(valid)
                current = semantic
                if mode == "unknown_handle":
                    payload["layout"] = [{"kind": "memory", "handle_ordinal": 0}]
                elif mode == "duplicate":
                    payload["layout"] = valid["layout"] * 2
                elif mode == "extra":
                    payload["packing"] = "arbitrary"
                elif mode == "wrong_profile":
                    current = SimpleNamespace(
                        provider_context={
                            "execution_profile": "agent.run.sequential.trusted_host.v1"
                        }
                    )
                request = _AgentRunSequentialWorkerOperationRequest(
                    "tool_model_composed_inference", 2, payload
                )
                if mode == "valid":
                    _admit_operation_request(request, semantic_input=current, state=state)
                    self.assertEqual(state.function_tools.model_calls, 0)
                    self.assertEqual(state.function_tools.maximum_model_rounds, 42)
                else:
                    with self.assertRaises(ValueError):
                        _admit_operation_request(request, semantic_input=current, state=state)

    def test_composed_dispatch_materializes_only_inside_delivery_and_records_round(self):
        context, _, _, _ = worker_fixture()
        state = _AgentRunSequentialWorkerOperationState()
        state.base_count = 1
        semantic = SimpleNamespace(
            provider_context={
                "execution_profile": FUNCTION_TOOLS_PROFILE,
                "tool_definitions": [item.definition.payload for item in context.tool_definitions],
                "maximum_model_rounds": 42,
            }
        )
        request = _AgentRunSequentialWorkerOperationRequest(
            "tool_model_composed_inference",
            2,
            {
                "layout": [{"kind": "base", "handle_ordinal": 0}],
                "generation": {},
                "transcript_ordinal": None,
            },
        )
        _admit_operation_request(request, semantic_input=semantic, state=state)
        order = []

        def materialize():
            self.assertEqual(order[-1], "enter")
            order.append("materialize")
            return model_response(
                response_kind="assistant", assistant_text="Done.", stop_reason="complete"
            )

        custody = SimpleNamespace(materialize_for_callback_delivery=materialize)

        def invoke(**values):
            self.assertEqual(values["operation_ordinal"], 2)
            order.append("invoke")
            return custody

        @contextmanager
        def window(**values):
            self.assertEqual(values["operation"], "tool_model_composed_inference")
            order.append("enter")
            yield True
            order.append("exit")

        host = SimpleNamespace(
            invoke_bound_composed_tool_model_inference=invoke,
            callback_delivery_window=window,
        )
        deferred = _dispatch_host_operation(host, request)
        self.assertIs(deferred, custody)
        self.assertEqual(order, ["invoke"])
        sent = []

        def send(control, identity, affinity, result, **kwargs):
            self.assertEqual(order[-1], "materialize")
            order.append("send")
            sent.append(result)

        result = _send_callback_result_in_delivery_window(
            control=None,
            identity=None,
            affinity=None,
            host_callbacks=host,
            request=request,
            dispatched=deferred,
            semantic_input=semantic,
            state=state,
            send_operation_result=send,
        )
        self.assertEqual(order, ["invoke", "enter", "materialize", "send", "exit"])
        self.assertEqual(state.function_tools.model_calls, 1)
        self.assertEqual((result.operation, result.state), (request.operation, "succeeded"))
        self.assertEqual(sent, [result])

    def test_composed_error_frames_keep_exact_v2_operation_role(self):
        request = _AgentRunSequentialWorkerOperationRequest(
            "tool_model_composed_inference",
            2,
            {
                "layout": [{"kind": "base", "handle_ordinal": 0}],
                "generation": {},
                "transcript_ordinal": None,
            },
        )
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
