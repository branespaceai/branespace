"""Real worker IPC and private custody; fixture observations produce no leaf effects."""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.recipe import AgentRunSequentialWorkerLaunchRecipe
from branespace.app.runtime.agent_worker.semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
)
from branespace.app.runtime.agent_worker.session import launch_agent_run_sequential_worker
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import tool_definition_set_digest
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolObservation
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from tests.integration.extensions.runtime_agents.worker_protocol_fixtures import (
    RecordingHostCallbacks,
    _semantic_input,
)
from tests.support.agents.sequential.worker import stage_sequential_worker_recipe
from tests.unit.app.runtime.test_agent_run_worker_context import _web_result
from tests.unit.app.services.agent_tools.test_function_tool_custody import (
    DEADLINE,
    NOW,
    PRIVATE,
    custody_fixture,
    failure,
    pre_move_observation,
    success,
)
from tests.unit.app.services.agent_tools.test_function_tool_worker_context import (
    model_response,
    observation,
)

SOURCE = """
from branespace.plugin_api.runtime.agent_run_provider_context_v2 import ValidatedToolProposal

def handle(request, context):
    base = context.seal_base_blocks(tuple(request['goal']))
    first = context.invoke_bound_tool_model_inference(layout=base, generation={})
    proposal = first.result
    if type(proposal) is not ValidatedToolProposal:
        raise RuntimeError('proposal did not use the exact public worker ABI')
    result = context.invoke_bound_tool(proposal=proposal.handle, tool=proposal.tool, arguments=proposal.arguments)
    if result.result is not None and hasattr(result.result, 'payload'):
        raise RuntimeError('result material escaped host custody')
    final = context.invoke_bound_tool_model_inference(layout=base, generation={}, transcript=result.transcript)
    return {'schema_version': 1, 'output': [{'type': 'text', 'text': final.result.text}]}
"""


class CustodyHost(RecordingHostCallbacks):
    def __init__(self, outcome="failed"):
        super().__init__()
        self.custody, self.scope, self.tool_scopes = custody_fixture()
        self.outcome = outcome
        self.sent_model_exchanges = []
        self.proposal = None
        self.call = str(uuid4())

    def invoke_bound_tool_model_inference(self, *, operation_ordinal, payload):
        self._record("tool_model_inference", operation_ordinal, payload)
        self.model_count += 1
        self.sent_model_exchanges.append(
            self.custody.release_for_model(
                self.custody.transcript_handle(),
                model_scope=self.scope,
                source_scopes=self.tool_scopes,
                model_call_ordinal=self.model_count,
                deadline=DEADLINE,
                now=NOW,
            )
        )
        if self.model_count == 1:
            self.proposal = self.custody.admit_proposal(
                source_model_move_id=str(uuid4()),
                model_call_id=self.call,
                tool_alias="tool_0001",
                arguments_json='{"document_id":"one"}',
            )
            return model_response(
                response_kind="tool_proposal",
                proposal_ordinal=1,
                tool_ordinal=1,
                model_call_id=self.call,
                arguments_canonical_json='{"document_id":"one"}',
            )
        return model_response(
            response_kind="assistant",
            assistant_text="Finished with a known tool observation.",
            stop_reason="complete",
        )

    def invoke_bound_tool(self, *, operation_ordinal, payload):
        self._record("tool_use", operation_ordinal, payload)
        self.custody.require_proposal(
            self.proposal.handle,
            tool=self.proposal.tool,
            arguments=parse_bounded_json(
                payload["arguments_canonical_json"], require_canonical=True
            ),
        )
        if self.outcome == "interrupt":
            raise RuntimeError("fixture callback interrupted")
        succeeded = self.outcome == "succeeded"
        if self.outcome == "denied_before_move":
            safe = pre_move_observation(self.call)
            self.custody.reject_before_move(self.proposal.handle, observation=safe)
        else:
            frame = success(self.call) if succeeded else failure(self.call)
            self.custody.admit_known_result(
                self.proposal.handle, source_move_id=str(uuid4()), frame=frame
            )
            safe = ToolObservation(
                observation(self.call, settlement="succeeded" if succeeded else "failed")
            )
        result = {
            "schema_id": "agent.run.tool_use.response.v1",
            "schema_version": 1,
            "proposal_ordinal": 1,
            "result_ordinal": 1 if succeeded else None,
            "transcript_ordinal": 1,
            "observation": safe.payload,
        }
        if self.outcome == "invalid_frame":
            result["raw_result"] = PRIVATE
        return result


def launch_fixture(root, source=SOURCE, *, profile=FUNCTION_TOOLS_PROFILE):
    home, old = stage_sequential_worker_recipe(root, {"sequential.py": source})
    recipe = AgentRunSequentialWorkerLaunchRecipe(
        provider_id=old.provider_id,
        provider_plugin_id=old.provider_plugin_id,
        activated_manifest_digest=old.activated_manifest_digest,
        runtime_artifact_revision=old.runtime_artifact_revision,
        runtime_artifact_paths=old.runtime_artifact_paths,
        staged_module_name=old.staged_module_name,
        handler_name=old.handler_name,
        execution_profile=profile,
    )
    old_input = _semantic_input()
    host = CustodyHost()
    definitions = [item.definition.payload for item in host.custody.worker_definitions()]
    root_digest = host.scope.payload["tool_context"]["saved_profile_tool_binding_set_digest"]
    context = to_json_compatible(old_input.provider_context) | {
        "schema_id": "agent.run.sequential.provider_context.v2",
        "schema_version": 2,
        "execution_profile": profile,
        "image_generation_available": False,
        "web_search_available": False,
        "tool_definitions": definitions,
        "tool_binding_set_digest": root_digest,
        "tool_definition_set_digest": tool_definition_set_digest(root_digest, definitions),
    }
    semantic = AgentRunSequentialWorkerSemanticInput(
        request=old_input.request,
        provider_context=to_json_compatible(context),
        run_id=old_input.run_id,
        session_id=old_input.session_id,
    )
    return launch_agent_run_sequential_worker(app_home=home, recipe=recipe), host, semantic


class FunctionToolWorkerCustodyProtocolTests(unittest.TestCase):
    def test_unified_native_proposal_crosses_real_worker_then_resumes_same_transcript(self):
        source = """
from branespace.plugin_api.runtime.agent_model_input_v2 import AgentModelInputContextV2
from branespace.plugin_api.runtime.agent_tool_execution_context_v1.unified import (
    UnifiedToolModelCallbackResult, ValidatedOperationProposal,
)

def handle(request, context: AgentModelInputContextV2):
    base = context.seal_base_blocks(tuple(request['goal']))
    instructions = context.seal_transient_blocks(({'type': 'text', 'text': 'Engine guidance'},))
    first = context.invoke_bound_instruction_tool_model_inference(
        instructions=instructions, layout=base, generation={})
    if type(first) is not UnifiedToolModelCallbackResult or type(first.result) is not ValidatedOperationProposal:
        raise RuntimeError('unified public ABI mismatch')
    context.search_bound_web(**first.result.arguments)
    last = context.invoke_bound_instruction_tool_model_inference(
        instructions=instructions, layout=base, generation={}, transcript=first.transcript)
    if last.transcript is not first.transcript:
        raise RuntimeError('transcript changed')
    return {'schema_version': 1, 'output': [{'type': 'text', 'text': last.result.text}]}
"""
        with TemporaryDirectory() as temporary:
            worker, host, semantic = launch_fixture(
                Path(temporary), source, profile=UNIFIED_FUNCTION_TOOLS_PROFILE
            )
            semantic = AgentRunSequentialWorkerSemanticInput(
                request=semantic.request,
                provider_context=to_json_compatible(semantic.provider_context)
                | {"web_search_available": True},
                run_id=semantic.run_id,
                session_id=semantic.session_id,
            )
            received = []

            def infer(*, operation_ordinal, payload):
                host._record("tool_model_instruction_inference", operation_ordinal, payload)
                received.append(to_json_compatible(payload))
                if len(received) == 1:
                    return model_response(
                        response_kind="operation_proposal",
                        model_call_id=str(uuid4()),
                        operation="web.search",
                        arguments_canonical_json='{"query":"public facts"}',
                    )
                return model_response(
                    response_kind="assistant",
                    assistant_text="Known Web result received.",
                    stop_reason="complete",
                )

            def search(*, operation_ordinal, payload):
                host._record("web_search", operation_ordinal, payload)
                return _web_result()

            try:
                with (
                    patch.object(
                        host, "invoke_bound_instruction_tool_model_inference", infer, create=True
                    ),
                    patch.object(host, "search_bound_web", search, create=True),
                ):
                    result = worker.execute(semantic_input=semantic, host_callbacks=host)
                self.assertEqual(result.text_outputs, ("Known Web result received.",))
                self.assertEqual([item["transcript_ordinal"] for item in received], [None, 1])
                calls = [item for item in host.operations if item[0] == "web_search"]
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][2], {"query": "public facts"})
            finally:
                worker.terminate()
                host.custody.close()

    def test_instruction_worker_separates_handles_through_tool_settlement(self):
        source = SOURCE.replace(
            "from branespace.plugin_api.runtime.agent_run_provider_context_v2 import ValidatedToolProposal",
            "from branespace.plugin_api.runtime.agent_run_provider_context_v2 import ValidatedToolProposal\n"
            "from branespace.plugin_api.runtime.agent_model_input_v2 import AgentModelInputContextV2",
        ).replace(
            "def handle(request, context):",
            "def handle(request, context: AgentModelInputContextV2):",
        )
        source = source.replace(
            "    first = context.invoke_bound_tool_model_inference(layout=base, generation={})",
            "    instructions = context.seal_transient_blocks(({'type': 'text', 'text': 'Engine guidance'},))\n"
            "    first = context.invoke_bound_instruction_tool_model_inference(\n"
            "        instructions=instructions, layout=base, generation={})",
        ).replace(
            "context.invoke_bound_tool_model_inference(layout=base, generation={}, transcript=result.transcript)",
            "context.invoke_bound_instruction_tool_model_inference("
            "instructions=instructions, layout=base, generation={}, transcript=result.transcript)",
        )
        with TemporaryDirectory() as temporary:
            session, host, semantic = launch_fixture(
                Path(temporary), source, profile=INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE
            )
            received = []

            def instruction_model(*, operation_ordinal, payload):
                received.append(to_json_compatible(payload))
                return host.invoke_bound_tool_model_inference(
                    operation_ordinal=operation_ordinal, payload=payload
                )

            try:
                with patch.object(
                    host,
                    "invoke_bound_instruction_tool_model_inference",
                    instruction_model,
                    create=True,
                ):
                    result = session.execute(semantic_input=semantic, host_callbacks=host)
                self.assertEqual(result.text_outputs, ("Finished with a known tool observation.",))
                self.assertEqual(len(received), 2)
                for frame in received:
                    self.assertEqual(
                        set(frame), {"instructions", "layout", "generation", "transcript_ordinal"}
                    )
                    self.assertEqual(
                        frame["instructions"], [{"kind": "transient", "handle_ordinal": 0}]
                    )
                    self.assertEqual(frame["layout"], [{"kind": "base", "handle_ordinal": 0}])
                self.assertEqual([frame["transcript_ordinal"] for frame in received], [None, 1])
                self.assertEqual(host.sent_model_exchanges[1][1]["kind"], "failure")
                session.close()
            finally:
                session.terminate()
                host.custody.close()

    def test_real_worker_uses_captured_round_limit_above_thirty_three(self):
        source = """
def handle(request, context):
    if context.maximum_model_rounds != 42:
        raise RuntimeError('captured model budget was not propagated')
    try:
        context.maximum_model_rounds = 100
    except AttributeError:
        pass
    else:
        raise RuntimeError('captured model budget is mutable')
    base = context.seal_base_blocks(tuple(request['goal']))
    transcript = None
    for index in range(ROUND_COUNT):
        result = context.invoke_bound_tool_model_inference(
            layout=base, generation={}, transcript=transcript)
        transcript = result.transcript
    return {'schema_version': 1, 'output': [{'type': 'text', 'text': result.result.text}]}
"""
        for rounds in (42, 43):
            with self.subTest(rounds=rounds), TemporaryDirectory() as temporary:
                session, host, initial = launch_fixture(
                    Path(temporary), source.replace("ROUND_COUNT", str(rounds))
                )
                semantic = AgentRunSequentialWorkerSemanticInput(
                    request=initial.request,
                    provider_context=to_json_compatible(initial.provider_context)
                    | {"maximum_model_rounds": 42},
                    run_id=initial.run_id,
                    session_id=initial.session_id,
                )

                def assistant_only(*, operation_ordinal, payload, recording_host=host):
                    recording_host._record("tool_model_inference", operation_ordinal, payload)
                    recording_host.model_count += 1
                    return model_response(
                        response_kind="assistant",
                        assistant_text="Round completed.",
                        stop_reason="complete",
                    )

                try:
                    with patch.object(
                        host, "invoke_bound_tool_model_inference", side_effect=assistant_only
                    ):
                        if rounds == 42:
                            result = session.execute(semantic_input=semantic, host_callbacks=host)
                            self.assertEqual(result.text_outputs, ("Round completed.",))
                            session.close()
                        else:
                            with self.assertRaises(RuntimeError):
                                session.execute(semantic_input=semantic, host_callbacks=host)
                    self.assertEqual(host.model_count, 42)
                    self.assertEqual(len(host.operations), 43)  # One seal, then 42 model calls.
                    self.assertIsNotNone(session.termination_evidence)
                finally:
                    session.terminate()
                    host.custody.close()

    def test_v2_launch_rejects_v1_context_before_any_host_callback(self):
        with TemporaryDirectory() as temporary:
            session, host, _ = launch_fixture(Path(temporary))
            try:
                with self.assertRaises(RuntimeError):
                    session.execute(semantic_input=_semantic_input(), host_callbacks=host)
                self.assertEqual(host.operations, [])
                self.assertIsNotNone(session.termination_evidence)
            finally:
                session.terminate()
                host.custody.close()

    def test_real_worker_survives_known_failure_and_receives_final_assistant_output(self):
        with TemporaryDirectory() as temporary:
            session, host, semantic = launch_fixture(Path(temporary))
            try:
                result = session.execute(semantic_input=semantic, host_callbacks=host)
                self.assertEqual(result.text_outputs, ("Finished with a known tool observation.",))
                self.assertEqual(host.sent_model_exchanges[1][1]["kind"], "failure")
                self.assertEqual(
                    [item[0] for item in host.operations],
                    ["seal_base", "tool_model_inference", "tool_use", "tool_model_inference"],
                )
                session.close()
                self.assertIsNotNone(session.termination_evidence)
            finally:
                session.terminate()
                host.custody.close()

    def test_private_success_crosses_only_the_host_constructed_untrusted_model_exchange(self):
        with TemporaryDirectory() as temporary:
            session, host, semantic = launch_fixture(Path(temporary))
            host.outcome = "succeeded"
            try:
                result = session.execute(semantic_input=semantic, host_callbacks=host)
                self.assertNotIn(PRIVATE, str(result.text_outputs))
                self.assertNotIn(PRIVATE, str(host.operations))
                exchange = host.sent_model_exchanges[1]
                self.assertEqual([entry["kind"] for entry in exchange], ["proposal", "success"])
                self.assertIn(PRIVATE, exchange[1]["canonical_json_content"])
                session.close()
            finally:
                session.terminate()
                host.custody.close()

    def test_real_worker_finishes_after_pre_move_refusal_without_a_result_handle(self):
        with TemporaryDirectory() as temporary:
            session, host, semantic = launch_fixture(Path(temporary))
            host.outcome = "denied_before_move"
            try:
                result = session.execute(semantic_input=semantic, host_callbacks=host)
                self.assertEqual(result.text_outputs, ("Finished with a known tool observation.",))
                self.assertFalse(host.custody._results or host.custody._pending)
                frame = host.sent_model_exchanges[1][1]
                self.assertEqual(frame["stage"], "admission")
                self.assertEqual(frame["diagnostic_code"], "approval_denied")
                self.assertEqual(frame["effect_certainty"], "no_effect")
                session.close()
            finally:
                session.terminate()
                host.custody.close()

    def test_interruption_or_invalid_result_aborts_without_a_fabricated_failed_observation(self):
        for outcome in ("interrupt", "invalid_frame"):
            with self.subTest(outcome=outcome), TemporaryDirectory() as temporary:
                session, host, semantic = launch_fixture(Path(temporary))
                host.outcome = outcome
                try:
                    with self.assertRaises(RuntimeError):
                        session.execute(semantic_input=semantic, host_callbacks=host)
                    self.assertEqual(host.model_count, 1)
                    self.assertEqual(len(host.sent_model_exchanges), 1)
                    self.assertIsNotNone(session.termination_evidence)
                finally:
                    session.terminate()
                    host.custody.close()

    def test_argument_substitution_is_rejected_inside_worker_before_host_tool_callback(self):
        source = SOURCE.replace(
            "arguments=proposal.arguments", "arguments={'document_id': 'substituted'}"
        )
        with TemporaryDirectory() as temporary:
            session, host, semantic = launch_fixture(Path(temporary), source)
            try:
                with self.assertRaises(RuntimeError):
                    session.execute(semantic_input=semantic, host_callbacks=host)
                self.assertEqual(
                    [item[0] for item in host.operations], ["seal_base", "tool_model_inference"]
                )
                self.assertIsNotNone(session.termination_evidence)
            finally:
                session.terminate()
                host.custody.close()


if __name__ == "__main__":
    unittest.main()
