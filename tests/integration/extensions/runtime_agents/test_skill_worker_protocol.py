import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from branespace.app.runtime.agent_run_worker import launch_agent_run_sequential_worker
from branespace.app.runtime.agent_run_worker_recipe import AgentRunSequentialWorkerLaunchRecipe
from branespace.app.runtime.agent_run_worker_semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.integration.agents.function_tools.execution.test_worker_custody_protocol import (
    launch_fixture,
)
from tests.integration.extensions.runtime_agents.test_sequential_agent_worker_protocol import (
    RecordingHostCallbacks,
    _semantic_input,
)
from tests.support.agents.sequential_worker import stage_sequential_worker_recipe
from tests.unit.app.runtime.test_skill_worker_context import CATALOG, RESOURCE

SOURCE = """def handle(request, context):
    catalog = context.skill_catalog()
    identity = catalog['explicit'][0]
    resource = context.read_skill_resource(skill_id=identity, path='SKILL.md')
    return {'schema_version': 1, 'output': [{'type': 'text', 'text': resource['text']}]}
"""


def bind_skills(host):
    def catalog(*, operation_ordinal, payload):
        host._record("skill_catalog", operation_ordinal, payload)
        return CATALOG

    def read(*, operation_ordinal, payload):
        host._record("skill_read", operation_ordinal, payload)
        return RESOURCE

    host.skill_catalog, host.read_skill_resource = catalog, read


class SkillWorkerProtocolTests(unittest.TestCase):
    def test_optional_skill_extension_crosses_the_real_native_worker_membrane(self):
        with TemporaryDirectory() as temporary:
            home, old = stage_sequential_worker_recipe(Path(temporary), {"sequential.py": SOURCE})
            profile = "agent.run.sequential.conversation_tools_trusted_host.v4"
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
            original = _semantic_input()
            context = to_json_compatible(original.provider_context) | {
                "execution_profile": profile,
                "image_generation_available": False,
                "web_search_available": False,
            }
            semantic = AgentRunSequentialWorkerSemanticInput(
                request=original.request,
                provider_context=context,
                run_id=original.run_id,
                session_id=original.session_id,
            )
            host = RecordingHostCallbacks()
            bind_skills(host)
            worker = launch_agent_run_sequential_worker(app_home=home, recipe=recipe)
            try:
                result = worker.execute(semantic_input=semantic, host_callbacks=host)
                self.assertEqual(result.text_outputs, (RESOURCE["text"],))
                self.assertEqual(
                    [item[0] for item in host.operations], ["skill_catalog", "skill_read"]
                )
                self.assertNotIn(RESOURCE["text"], repr(host.operations))
            finally:
                worker.close()

    def test_same_skill_extension_crosses_the_function_tool_worker_membrane(self):
        with TemporaryDirectory() as temporary:
            worker, host, semantic = launch_fixture(Path(temporary), source=SOURCE)
            bind_skills(host)
            try:
                result = worker.execute(semantic_input=semantic, host_callbacks=host)
                self.assertEqual(result.text_outputs, (RESOURCE["text"],))
                self.assertEqual(
                    [item[0] for item in host.operations], ["skill_catalog", "skill_read"]
                )
            finally:
                worker.close()
                host.custody.close()
