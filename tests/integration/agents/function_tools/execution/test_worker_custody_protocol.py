"""Real worker IPC and private custody; fixture observations produce no leaf effects."""

from __future__ import annotations

import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from branespace.app.runtime.agent_worker.recipe import AgentRunSequentialWorkerLaunchRecipe
from branespace.app.runtime.agent_worker.semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
)
from branespace.app.runtime.agent_worker.session import launch_agent_run_sequential_worker
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import tool_definition_set_digest
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolObservation
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from tests.integration.extensions.runtime_agents.worker_protocol_fixtures import (
    RecordingHostCallbacks,
    _semantic_input,
)
from tests.support.agents.sequential.worker import stage_sequential_worker_recipe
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
        try:
            self.outcome = outcome
            self.sent_model_exchanges = []
            self.proposal = None
            self.call = str(uuid4())
        except BaseException:
            self.custody.close()
            raise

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
    try:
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
    except BaseException:
        host.custody.close()
        raise


@contextmanager
def _worker(source=SOURCE, *, profile=FUNCTION_TOOLS_PROFILE):
    with TemporaryDirectory() as temporary:
        session, host, semantic = launch_fixture(Path(temporary), source, profile=profile)
        try:
            yield session, host, semantic
        finally:
            try:
                session.terminate()
            finally:
                host.custody.close()


class FunctionToolWorkerCustodyProtocolTests(unittest.TestCase):
    def test_interruption_or_invalid_result_aborts_without_a_fabricated_failed_observation(self):
        for outcome in ("interrupt", "invalid_frame"):
            with self.subTest(outcome=outcome), _worker() as (session, host, semantic):
                host.outcome = outcome
                with self.assertRaises(RuntimeError):
                    session.execute(semantic_input=semantic, host_callbacks=host)
                self.assertEqual(host.model_count, 1)
                self.assertEqual(len(host.sent_model_exchanges), 1)
                self.assertIsNotNone(session.termination_evidence)


if __name__ == "__main__":
    unittest.main()
