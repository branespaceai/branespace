"""Instruction provenance is explicit, Run-affine and disjoint before IPC."""

from __future__ import annotations

import inspect
import threading
import unittest
from types import SimpleNamespace

from branespace.app.runtime.agent_worker.host_protocol import (
    _admit_operation_request,
    _AgentRunSequentialWorkerOperationState,
)
from branespace.app.runtime.agent_worker.semantic_protocol import (
    _AgentRunSequentialWorkerOperationRequest,
)
from branespace.app.services.agents.tools.execution.protocol import FunctionToolProtocolState
from branespace.app.services.agents.tools.execution.worker_context import (
    _build_function_tool_worker_context,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.plugin_api.runtime import agent_model_input_v2
from tests.contract.tools.agent.test_binding_authority import DIGEST, typed_binding_payload
from tests.unit.agents.runs.test_sequential_agent_worker_semantic_protocol import (
    _function_tool_provider_context,
    _semantic_input,
)
from tests.unit.app.runtime.test_agent_run_worker_context import (
    _computer_plan,
    _Exchange,
    _request,
    _settings,
)
from tests.unit.app.services.agent_tools.test_function_tool_worker_context import model_response

OPERATION = "tool_model_instruction_inference"
PROFILES = (
    FUNCTION_TOOLS_PROFILE,
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
)


def fixture(profile=INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE, **options):
    bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
    exchange = _Exchange()
    exchange.responses[OPERATION] = model_response(
        response_kind="assistant", assistant_text="Done.", stop_reason="complete"
    )
    request, context = _build_function_tool_worker_context(
        request=_request(),
        execution_profile=profile,
        binding_digest=DIGEST,
        memory_mode="bound",
        plugin_settings=_settings(),
        computer_plan=_computer_plan(),
        exchange=exchange,
        tool_definitions=[item.definition.payload for item in bindings.bindings],
        tool_binding_set_digest=bindings.digest,
        **options,
    )
    layout = context.seal_base_blocks(request["goal"])
    instructions = context.seal_transient_blocks(({"type": "text", "text": "Engine instruction"},))
    return context, exchange, layout, instructions


def request_payload():
    return {
        "instructions": [{"kind": "transient", "handle_ordinal": 0}],
        "layout": [{"kind": "base", "handle_ordinal": 0}],
        "generation": {},
        "transcript_ordinal": None,
    }


def parent_fixture(profile=INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE):
    context, _, _, _ = fixture()
    semantic = SimpleNamespace(
        provider_context={
            "execution_profile": profile,
            "tool_definitions": [item.definition.payload for item in context.tool_definitions],
            "maximum_model_rounds": 2,
        }
    )
    state = _AgentRunSequentialWorkerOperationState()
    state.base_count = state.memory_count = state.transient_count = 1
    return semantic, state


class InstructionWorkerTests(unittest.TestCase):
    def invoke(self, context, layout, instructions, transcript=None):
        return context.invoke_bound_instruction_tool_model_inference(
            instructions=instructions, layout=layout, generation={}, transcript=transcript
        )

    def test_sdk_has_exact_additive_keyword_only_signature(self):
        self.assertEqual(agent_model_input_v2.__all__, ("AgentModelInputContextV2",))
        method = agent_model_input_v2.AgentModelInputContextV2.invoke_bound_instruction_tool_model_inference
        parameters = inspect.signature(method).parameters
        self.assertEqual(
            tuple(parameters), ("self", "instructions", "layout", "generation", "transcript")
        )
        for name in ("instructions", "layout", "generation", "transcript"):
            self.assertEqual(parameters[name].kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertIsNone(parameters["transcript"].default)

    def test_exact_refs_share_transcript_and_captured_budget(self):
        context, exchange, layout, instructions = fixture(maximum_model_rounds=2)
        state = FunctionToolProtocolState(
            [item.definition.payload for item in context.tool_definitions], maximum_model_rounds=2
        )
        transcript = None
        for _ in range(2):
            result = self.invoke(context, layout, instructions, transcript)
            name, payload = exchange.calls[-1]
            self.assertEqual(name, OPERATION)
            self.assertEqual(
                set(payload), {"instructions", "layout", "generation", "transcript_ordinal"}
            )
            self.assertEqual(payload["instructions"], ({"kind": "transient", "handle_ordinal": 0},))
            state.admit(name, payload)
            state.observe(name, exchange.responses[OPERATION])
            transcript = result.transcript
        self.assertEqual((context._model_call_count, state.model_calls), (2, 2))
        before = len(exchange.calls)
        with self.assertRaises(RuntimeError):
            self.invoke(context, layout, instructions, transcript)
        self.assertEqual(len(exchange.calls), before)
        with self.assertRaises(ValueError):
            state.admit(OPERATION, payload)

    def test_transient_context_is_not_promoted_and_instruction_order_is_preserved(self):
        context, exchange, layout, instructions = fixture()
        more = context.seal_transient_blocks(
            (
                {"type": "text", "text": "Contextual draft, not instruction"},
                {"type": "text", "text": "Second Engine instruction"},
            )
        )
        memory = context.recall_bound_memory()["items"][0]["handle"]
        self.invoke(context, (more[0], memory, *layout), (more[1], *instructions))
        payload = exchange.calls[-1][1]
        self.assertEqual([item["handle_ordinal"] for item in payload["instructions"]], [2, 0])
        self.assertEqual(
            [item["kind"] for item in payload["layout"]], ["transient", "memory", "base"]
        )

    def test_new_profile_retains_explicit_acquired_artifact_availability(self):
        context, _, _, _ = fixture(computer_artifact_acquisition_available=True)
        self.assertTrue(context.computer_artifact_acquisition_available)
        semantic = _semantic_input(
            provider_context=_function_tool_provider_context()
            | {
                "execution_profile": INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
                "computer_artifact_acquisition_available": True,
            }
        )
        request = _AgentRunSequentialWorkerOperationRequest(
            "computer_artifact_acquisition",
            1,
            {"request": {"schema_version": 1, "path": "/synthetic/image.png"}},
        )
        _admit_operation_request(
            request, semantic_input=semantic, state=_AgentRunSequentialWorkerOperationState()
        )

    def test_instruction_selection_rejects_nontransient_foreign_duplicate_and_overlap(self):
        for defect in (
            "empty",
            "list",
            "base",
            "memory",
            "foreign",
            "duplicate",
            "overlap",
            "forged",
        ):
            with self.subTest(defect=defect):
                context, exchange, layout, instructions = fixture()
                if defect == "empty":
                    instructions = ()
                elif defect == "list":
                    instructions = list(instructions)
                elif defect == "base":
                    instructions = layout
                elif defect == "memory":
                    instructions = (context.recall_bound_memory()["items"][0]["handle"],)
                elif defect == "foreign":
                    instructions = fixture()[3]
                elif defect == "duplicate":
                    instructions *= 2
                elif defect == "overlap":
                    layout += instructions
                elif defect == "forged":
                    instructions = ({"kind": "transient", "handle_ordinal": 0},)
                before = len(exchange.calls)
                with self.assertRaises(RuntimeError):
                    self.invoke(context, layout, instructions)
                self.assertEqual(len(exchange.calls), before)
                self.assertTrue(context._snapshot().revoked)

    def test_thread_affinity_and_closed_context_reject_before_ipc(self):
        context, exchange, layout, instructions = fixture()
        failures = []

        def wrong_thread():
            try:
                self.invoke(context, layout, instructions)
            except RuntimeError as error:
                failures.append(type(error))

        before = len(exchange.calls)
        thread = threading.Thread(target=wrong_thread)
        thread.start()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(failures, [RuntimeError])
        self.assertEqual(len(exchange.calls), before)
        context, exchange, layout, instructions = fixture()
        context._freeze_after_handler_return()
        before = len(exchange.calls)
        with self.assertRaises(RuntimeError):
            self.invoke(context, layout, instructions)
        self.assertEqual(len(exchange.calls), before)

    def test_uncertain_callback_revokes_without_success_or_retry(self):
        context, exchange, layout, instructions = fixture()
        exchange.responses[OPERATION] = {
            "schema_id": "agent.run.sequential.callback_error.v2",
            "schema_version": 2,
            "role": OPERATION,
            "reason": "outcome_unknown",
        }
        before = len(exchange.calls)
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                self.invoke(context, layout, instructions)
        self.assertEqual(len(exchange.calls), before + 1)
        self.assertTrue(context._snapshot().revoked)
        self.assertEqual(context._model_call_count, 0)
