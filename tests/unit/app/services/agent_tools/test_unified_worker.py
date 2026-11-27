"""Exact native proposal consumption across the child and parent transport gates."""

import unittest
from collections.abc import Mapping, Sequence
from dataclasses import FrozenInstanceError
from uuid import uuid4

from branespace.app.runtime.agent_worker.host_protocol import (
    _admit_operation_request,
    _validate_and_record_operation_result,
)
from branespace.app.runtime.agent_worker.process import _restricted_plugin_imports
from branespace.app.runtime.agent_worker.semantic_protocol import (
    _AgentRunSequentialWorkerOperationRequest,
    _AgentRunSequentialWorkerOperationResult,
)
from branespace.app.services.agents.tools.execution.protocol import (
    OPERATION_CALLBACKS,
    FunctionToolProtocolState,
    operation_proposal_from_frame,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.plugin_api.runtime.agent_tool_execution_context_v1.unified import (
    UnifiedToolModelCallbackResult,
    ValidatedOperationProposal,
)
from tests.unit.app.runtime.test_agent_run_worker_context import _web_result
from tests.unit.app.runtime.test_skill_worker_context import CATALOG, RESOURCE, SKILL
from tests.unit.app.services.agent_tools.test_function_tool_worker_context import model_response
from tests.unit.app.services.agent_tools.test_instruction_worker import (
    OPERATION,
    fixture,
    parent_fixture,
    request_payload,
)

ARGUMENTS = {
    "web_search": {"query": "current public news"},
    "image_generation": {"prompt": "A circle", "display_name": "circle.png"},
    "computer_execution": {
        "schema_version": 1,
        "executable": "/usr/bin/env",
        "arguments": [],
        "cwd": "/tmp",
    },
    "computer_artifact_acquisition": {"schema_version": 1, "path": "/tmp/image.png"},
    "skill_read": {"skill_id": SKILL["id"], "path": "SKILL.md"},
}


def frame(operation="web_search", *, arguments=None, **changes):
    return (
        model_response(
            response_kind="operation_proposal",
            model_call_id=str(uuid4()),
            operation=OPERATION_CALLBACKS[operation],
            arguments_canonical_json=canonical_json_bytes(
                ARGUMENTS[operation] if arguments is None else arguments
            ).decode(),
        )
        | changes
    )


def build(**options):
    options = {
        "image_generation_available": True,
        "web_search_available": True,
        "computer_artifact_acquisition_available": True,
    } | options
    context, exchange, layout, instructions = fixture(UNIFIED_FUNCTION_TOOLS_PROFILE, **options)
    exchange.responses.update(
        skill_catalog=CATALOG,
        skill_read=RESOURCE,
        computer_artifact_acquisition={"schema_version": 1, "state": "denied"},
    )
    context.skill_catalog()
    return context, exchange, layout, instructions


def model(values, transcript=None):
    context, _, layout, instructions = values
    return context.invoke_bound_instruction_tool_model_inference(
        instructions=instructions, layout=layout, generation={}, transcript=transcript
    )


def _plain(value):
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return [_plain(item) for item in value]
    return value


def invoke(context, operation, arguments):
    if operation == "computer_execution":
        return context.execute_bound_computer(
            request=dict(arguments) | {"arguments": list(arguments["arguments"])}
        )
    if operation == "computer_artifact_acquisition":
        return context.acquire_computer_artifact(arguments)
    return getattr(
        context,
        {
            "web_search": "search_bound_web",
            "image_generation": "generate_bound_image",
            "skill_read": "read_skill_resource",
        }[operation],
    )(**arguments)


class UnifiedWorkerTests(unittest.TestCase):
    def test_before_model_only_bound_skill_preparation_is_allowed(self):
        for operation in set(ARGUMENTS) - {"skill_read"}:
            with self.subTest(operation=operation):
                context, exchange, _, _ = build()
                before = len(exchange.calls)
                with self.assertRaises(RuntimeError):
                    invoke(context, operation, ARGUMENTS[operation])
                self.assertEqual(len(exchange.calls), before)

    def test_returning_with_pending_operation_fails_and_erases_ephemeral_state(self):
        values = build()
        context, exchange, _, _ = values
        exchange.responses[OPERATION] = frame()
        model(values)
        before = len(exchange.calls)
        with self.assertRaises(ValueError):
            context._freeze_after_handler_return()
        self.assertTrue(context._snapshot().revoked)
        self.assertIsNone(context._pending_operation)
        self.assertFalse(context._operation_correlations)
        self.assertEqual(len(exchange.calls), before)

    def test_each_operation_consumes_exact_pending_arguments_then_allows_next_model(self):
        for operation, arguments in ARGUMENTS.items():
            with self.subTest(operation=operation):
                values = build()
                context, exchange, _, _ = values
                exchange.responses[OPERATION] = frame(operation)
                first = model(values)
                self.assertIs(type(first), UnifiedToolModelCallbackResult)
                self.assertIs(type(first.result), ValidatedOperationProposal)
                self.assertEqual(to_json_compatible(first.result.arguments), arguments)
                with self.assertRaises(FrozenInstanceError):
                    first.result.operation = "web.search"
                with self.assertRaises(TypeError):
                    first.result.arguments["changed"] = True
                invoke(context, operation, first.result.arguments)
                expected = (
                    {"request": arguments}
                    if operation in ("computer_execution", "computer_artifact_acquisition")
                    else arguments
                )
                self.assertEqual(
                    (exchange.calls[-1][0], _plain(exchange.calls[-1][1])),
                    (operation, expected),
                )
                exchange.responses[OPERATION] = model_response(
                    response_kind="assistant", assistant_text="Done", stop_reason="complete"
                )
                last = model(values, first.transcript)
                self.assertIs(type(last), UnifiedToolModelCallbackResult)
                self.assertIs(last.transcript, first.transcript)
                self.assertEqual(context._model_call_count, 2)

    def test_unsolicited_or_mismatched_native_callbacks_never_cross_ipc(self):
        for operation in ARGUMENTS:
            for pending in (False, True):
                with self.subTest(operation=operation, pending=pending):
                    values = build()
                    context, exchange, _, _ = values
                    exchange.responses[OPERATION] = (
                        frame("web_search")
                        if pending
                        else model_response(
                            response_kind="assistant",
                            assistant_text="Ready",
                            stop_reason="complete",
                        )
                    )
                    model(values)
                    args = dict(ARGUMENTS[operation])
                    if operation == "web_search":
                        args["query"] = "substituted"
                    before = len(exchange.calls)
                    with self.assertRaises(RuntimeError):
                        invoke(context, operation, args)
                    self.assertEqual(len(exchange.calls), before)
                    self.assertTrue(context._snapshot().revoked)

    def test_pending_operation_blocks_model_generic_tool_and_memory(self):
        for action in ("model", "generic", "memory"):
            with self.subTest(action=action):
                values = build()
                context, exchange, _, _ = values
                exchange.responses[OPERATION] = frame()
                first = model(values)
                before = len(exchange.calls)
                with self.assertRaises(RuntimeError):
                    if action == "model":
                        model(values, first.transcript)
                    elif action == "memory":
                        context.recall_bound_memory()
                    else:
                        context.invoke_bound_tool(proposal=object(), tool=object(), arguments={})
                self.assertEqual(len(exchange.calls), before)

    def test_file_purpose_and_positive_receipt_are_bound_to_the_proposal(self):
        operation = "computer_artifact_acquisition"
        preview = {"schema_version": 2, "path": "/fixture/desk.scene", "purpose": "preview"}
        artifact = {
            "artifact_id": str(uuid4()),
            "version_id": str(uuid4()),
            "display_name": "desk.scene",
            "media_type": "application/octet-stream",
            "content_size_bytes": 32,
        }
        for requested, received in (
            ("preview", "admitted"),
            ("inspect", "attached_to_conversation"),
        ):
            with self.subTest(requested=requested):
                values = build()
                context, exchange, _, _ = values
                arguments = preview | {"purpose": requested}
                exchange.responses[OPERATION] = frame(operation, arguments=arguments)
                model(values)
                exchange.responses[operation] = {
                    "schema_version": 2,
                    "state": received,
                    "artifact": artifact,
                }
                with self.assertRaises(RuntimeError):
                    invoke(context, operation, arguments)
        values = build()
        context, exchange, _, _ = values
        exchange.responses[OPERATION] = frame(operation, arguments=preview)
        model(values)
        before = len(exchange.calls)
        with self.assertRaises(RuntimeError):
            invoke(context, operation, preview | {"purpose": "inspect"})
        self.assertEqual(len(exchange.calls), before)

    def test_skill_preparation_precedes_models_but_later_reads_require_proposals(self):
        values = build()
        context, exchange, _, _ = values
        context.read_skill_resource(**ARGUMENTS["skill_read"])
        exchange.responses[OPERATION] = frame("skill_read")
        first = model(values)
        context.skill_catalog()  # Independent metadata read cannot consume the proposal.
        context.read_skill_resource(**first.result.arguments)
        before = len(exchange.calls)
        with self.assertRaises(RuntimeError):
            context.read_skill_resource(**ARGUMENTS["skill_read"])
        self.assertEqual(len(exchange.calls), before)

    def test_replayed_correlation_and_unavailable_role_poison_context(self):
        values = build()
        context, exchange, _, _ = values
        exchange.responses[OPERATION] = frame()
        first = model(values)
        invoke(context, "web_search", first.result.arguments)
        with self.assertRaises(RuntimeError):
            model(values, first.transcript)
        values = build(web_search_available=False)
        values[1].responses[OPERATION] = frame()
        with self.assertRaises(RuntimeError):
            model(values)
        self.assertNotIn("web_search", [name for name, _ in values[1].calls])

    def test_callback_failure_or_bad_result_cannot_continue_or_replay(self):
        for response in (RuntimeError("synthetic failure"), {"invalid": True}):
            with self.subTest(response=type(response).__name__):
                values = build()
                context, exchange, _, _ = values
                exchange.responses[OPERATION] = frame()
                first = model(values)
                exchange.responses["web_search"] = response
                with self.assertRaises(RuntimeError):
                    invoke(context, "web_search", first.result.arguments)
                before = len(exchange.calls)
                with self.assertRaises(RuntimeError):
                    model(values, first.transcript)
                self.assertEqual(len(exchange.calls), before)

    def test_closed_frame_canonical_arguments_and_legacy_profile_rejection(self):
        for changed in (
            {"schema_version": 1},
            {"transcript_ordinal": True},
            {"unexpected": True},
            {"operation": "capability.invoke"},
            {"model_call_id": "bad"},
            {"arguments_canonical_json": '{"query":"one","query":"two"}'},
            {"arguments_canonical_json": '{ "query": "one" }'},
            {"arguments_canonical_json": "[]"},
        ):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                operation_proposal_from_frame(frame() | changed)
        values = fixture(INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE, web_search_available=True)
        values[1].responses[OPERATION] = frame()
        with self.assertRaises(RuntimeError):
            model(values)

    def test_large_escaped_arguments_have_bounded_frame_and_no_truncation(self):
        arguments = {"query": '"' * 260_000}
        value = frame(arguments=arguments)
        result = _AgentRunSequentialWorkerOperationResult(OPERATION, 1, "succeeded", value)
        parsed = operation_proposal_from_frame(result.result)
        self.assertEqual(parsed.arguments, arguments)
        with self.assertRaises(ValueError):
            operation_proposal_from_frame(frame(arguments={"query": "x" * 524_288}))

    def test_parent_pending_gate_counters_and_exact_settlement(self):
        semantic, state = parent_fixture(UNIFIED_FUNCTION_TOOLS_PROFILE)
        request = _AgentRunSequentialWorkerOperationRequest(OPERATION, 1, request_payload())
        _admit_operation_request(request, semantic_input=semantic, state=state)
        response = _AgentRunSequentialWorkerOperationResult(OPERATION, 1, "succeeded", frame())
        _validate_and_record_operation_result(
            request, response, semantic_input=semantic, state=state
        )
        protocol = state.function_tools
        self.assertEqual((protocol.model_calls, protocol.proposals, protocol.results), (1, 0, 0))
        with self.assertRaises(ValueError):
            _admit_operation_request(request, semantic_input=semantic, state=state)
        semantic.provider_context["web_search_available"] = True
        native = _AgentRunSequentialWorkerOperationRequest("web_search", 2, ARGUMENTS["web_search"])
        _admit_operation_request(native, semantic_input=semantic, state=state)
        protocol.require_retained_role()
        with self.assertRaises(ValueError):
            _admit_operation_request(native, semantic_input=semantic, state=state)
        result = _AgentRunSequentialWorkerOperationResult(
            "web_search", 2, "succeeded", _web_result()
        )
        _validate_and_record_operation_result(native, result, semantic_input=semantic, state=state)
        self.assertIsNone(protocol.pending_operation)
        with self.assertRaises(ValueError):
            _admit_operation_request(native, semantic_input=semantic, state=state)
        self.assertEqual((protocol.proposals, protocol.results), (0, 0))

    def test_protocol_old_profile_cannot_admit_new_variant_or_exceed_model_budget(self):
        with self.assertRaises(ValueError):
            FunctionToolProtocolState([]).observe_operation_model(frame())
        protocol = FunctionToolProtocolState([], maximum_model_rounds=1, unified=True)
        protocol.observe_operation_model(frame())
        protocol.admit_operation_callback("web_search", ARGUMENTS["web_search"])
        protocol.settle_operation_callback()
        with self.assertRaises(ValueError):
            protocol.observe_operation_model(frame())

    def test_new_public_leaf_is_importable_only_for_exact_unified_profile(self):
        name = "branespace.plugin_api.runtime.agent_tool_execution_context_v1.unified"
        for profile in (INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE, UNIFIED_FUNCTION_TOOLS_PROFILE):
            with _restricted_plugin_imports(("fixture",), execution_profile=profile):
                if profile == UNIFIED_FUNCTION_TOOLS_PROFILE:
                    module = __import__(name, fromlist=("ValidatedOperationProposal",))
                    self.assertIs(module.ValidatedOperationProposal, ValidatedOperationProposal)
                else:
                    with self.assertRaises(ImportError):
                        __import__(name, fromlist=("ValidatedOperationProposal",))
