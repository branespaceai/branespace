"""Instruction provenance is explicit, Run-affine and disjoint before IPC."""

from __future__ import annotations

import inspect
import threading
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.runtime.agent_worker.host_protocol import (
    _admit_operation_request,
    _AgentRunSequentialWorkerOperationState,
    _dispatch_host_operation,
    _send_callback_result_in_delivery_window,
)
from branespace.app.runtime.agent_worker.process import _restricted_plugin_imports
from branespace.app.runtime.agent_worker.semantic_protocol import (
    _AgentRunSequentialWorkerOperationRequest,
    _AgentRunSequentialWorkerOperationResult,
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
    def test_new_sdk_import_is_admitted_only_for_instruction_profile(self):
        for profile in (None, *PROFILES):
            with (
                self.subTest(profile=profile),
                _restricted_plugin_imports((), execution_profile=profile),
                self.assertRaises(ImportError),
            ):
                __import__("branespace.plugin_api.runtime.agent_model_input_v2")
        with _restricted_plugin_imports(
            (), execution_profile=INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE
        ):
            imported = __import__(
                "branespace.plugin_api.runtime.agent_model_input_v2",
                fromlist=("AgentModelInputContextV2",),
            )
        self.assertIs(
            imported.AgentModelInputContextV2, agent_model_input_v2.AgentModelInputContextV2
        )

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

    def test_old_and_new_model_operations_cannot_cross_profiles(self):
        for profile in PROFILES:
            with self.subTest(profile=profile):
                context, exchange, layout, instructions = fixture(profile)
                before = len(exchange.calls)
                with self.assertRaises(RuntimeError):
                    self.invoke(context, layout, instructions)
                self.assertEqual(len(exchange.calls), before)
        for name in (
            "invoke_bound_tool_model_inference",
            "invoke_bound_composed_tool_model_inference",
        ):
            with self.subTest(name=name):
                context, exchange, layout, _ = fixture()
                before = len(exchange.calls)
                with self.assertRaises(RuntimeError):
                    getattr(context, name)(layout=layout, generation={})
                self.assertEqual(len(exchange.calls), before)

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

    def test_pending_proposal_blocks_instruction_round_before_ipc(self):
        context, exchange, layout, instructions = fixture()
        exchange.responses[OPERATION] = model_response(
            response_kind="tool_proposal",
            proposal_ordinal=1,
            tool_ordinal=1,
            model_call_id=str(uuid4()),
            arguments_canonical_json='{"document_id":"one"}',
        )
        first = self.invoke(context, layout, instructions)
        before = len(exchange.calls)
        with self.assertRaises(RuntimeError):
            self.invoke(context, layout, instructions, first.transcript)
        self.assertEqual(len(exchange.calls), before)

    def test_parent_rechecks_closed_payload_live_reference_and_profile(self):
        bad_payloads = [
            request_payload() | mutation
            for mutation in (
                {"instructions": []},
                {"instructions": [{"kind": "base", "handle_ordinal": 0}]},
                {"instructions": [{"kind": "memory", "handle_ordinal": 0}]},
                {"instructions": [{"kind": "transient", "handle_ordinal": 1}]},
                {"instructions": [{"kind": "transient", "handle_ordinal": True}]},
                {"instructions": request_payload()["instructions"] * 2},
                {"layout": request_payload()["instructions"]},
                {"role": "system"},
            )
        ]
        bad_payloads.append(
            {key: value for key, value in request_payload().items() if key != "instructions"}
        )
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                semantic, state = parent_fixture()
                with self.assertRaises(ValueError):
                    _admit_operation_request(
                        _AgentRunSequentialWorkerOperationRequest(OPERATION, 1, payload),
                        semantic_input=semantic,
                        state=state,
                    )
        for profile in PROFILES:
            semantic, state = parent_fixture(profile)
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                _admit_operation_request(
                    _AgentRunSequentialWorkerOperationRequest(OPERATION, 1, request_payload()),
                    semantic_input=semantic,
                    state=state,
                )
        for operation in ("tool_model_inference", "tool_model_composed_inference"):
            semantic, state = parent_fixture()
            payload = request_payload()
            del payload["instructions"]
            with self.subTest(operation=operation), self.assertRaises(ValueError):
                _admit_operation_request(
                    _AgentRunSequentialWorkerOperationRequest(operation, 1, payload),
                    semantic_input=semantic,
                    state=state,
                )

    def test_deferred_custody_materializes_only_in_current_delivery_window(self):
        for current in (True, False):
            with self.subTest(current=current):
                semantic, state = parent_fixture()
                request = _AgentRunSequentialWorkerOperationRequest(OPERATION, 1, request_payload())
                _admit_operation_request(request, semantic_input=semantic, state=state)
                order = []

                def materialize(order=order):
                    self.assertEqual(order[-1], "enter")
                    order.append("materialize")
                    return model_response(
                        response_kind="assistant", assistant_text="Done.", stop_reason="complete"
                    )

                custody = SimpleNamespace(materialize_for_callback_delivery=materialize)

                @contextmanager
                def window(*, order=order, current=current, **values):
                    self.assertEqual(values["operation"], OPERATION)
                    order.append("enter")
                    yield current
                    order.append("exit")

                host = SimpleNamespace(
                    invoke_bound_instruction_tool_model_inference=lambda custody=custody, **_: (
                        custody
                    ),
                    callback_delivery_window=window,
                )
                deferred = _dispatch_host_operation(host, request)

                def deliver(
                    host=host,
                    request=request,
                    deferred=deferred,
                    semantic=semantic,
                    state=state,
                    order=order,
                ):
                    return _send_callback_result_in_delivery_window(
                        control=None,
                        identity=None,
                        affinity=None,
                        host_callbacks=host,
                        request=request,
                        dispatched=deferred,
                        semantic_input=semantic,
                        state=state,
                        send_operation_result=lambda *args, **kwargs: order.append("send"),
                    )

                if current:
                    self.assertEqual(deliver().state, "succeeded")
                    self.assertEqual(order, ["enter", "materialize", "send", "exit"])
                    self.assertEqual(state.function_tools.model_calls, 1)
                else:
                    with self.assertRaises(ValueError):
                        deliver()
                    self.assertEqual(order, ["enter"])
                    self.assertEqual(state.function_tools.model_calls, 0)

    def test_error_frame_requires_exact_new_role_and_retained_v2_schema(self):
        request = _AgentRunSequentialWorkerOperationRequest(OPERATION, 1, request_payload())
        failure = _dispatch_host_operation(SimpleNamespace(), request)
        expected = {
            "schema_id": "agent.run.sequential.callback_error.v2",
            "schema_version": 2,
            "role": OPERATION,
            "reason": "unavailable",
        }
        self.assertEqual(dict(failure.result), expected)
        for mutation in (
            {"role": "tool_model_composed_inference"},
            {"schema_version": 1},
            {"schema_version": True},
            {"schema_id": "agent.run.sequential.callback_error.v1"},
        ):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                _AgentRunSequentialWorkerOperationResult(
                    OPERATION, 1, "failed", expected | mutation
                )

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
