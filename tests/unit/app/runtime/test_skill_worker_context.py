import unittest

from tests.unit.app.runtime.test_agent_run_worker_context import _build
from tests.unit.app.services.agent_tools.test_function_tool_worker_context import worker_fixture

SKILL = {
    "id": "local.review:review",
    "plugin_id": "local.review",
    "plugin_version": "0.1.0",
    "name": "review",
    "description": "Review",
    "manifest_digest": "sha256:" + "a" * 64,
    "runtime_artifact_revision": "sha256:" + "b" * 64,
}
CATALOG = {"schema_version": 1, "skills": [SKILL], "explicit": [SKILL["id"]]}
RESOURCE = {
    "schema_version": 1,
    "skill_id": SKILL["id"],
    "path": "SKILL.md",
    "revision": SKILL["runtime_artifact_revision"],
    "text": "Private workflow",
    "resource_paths": ["SKILL.md"],
    "workspace_path": "",
}


class SkillWorkerContextTests(unittest.TestCase):
    def test_function_tool_context_uses_the_same_narrow_skill_extension(self):
        context, exchange, _, _ = worker_fixture()
        exchange.responses.update(skill_catalog=CATALOG, skill_read=RESOURCE)
        self.assertEqual(context.skill_catalog()["explicit"], (SKILL["id"],))
        result = context.read_skill_resource(skill_id=SKILL["id"])
        self.assertEqual(result["text"], "Private workflow")
        with self.assertRaises(TypeError):
            result["text"] = "Changed"

    def test_native_conversation_context_uses_closed_skill_callbacks(self):
        _, context, exchange = _build(
            execution_profile="agent.run.sequential.conversation_tools_trusted_host.v4"
        )
        exchange.responses.update(skill_catalog=CATALOG, skill_read=RESOURCE)
        self.assertEqual(context.skill_catalog()["explicit"], (SKILL["id"],))
        self.assertEqual(
            context.read_skill_resource(skill_id=SKILL["id"])["text"], "Private workflow"
        )
        self.assertEqual([call[0] for call in exchange.calls], ["skill_catalog", "skill_read"])

    def test_generic_context_rejects_skills_before_ipc(self):
        _, context, exchange = _build()
        with self.assertRaises(RuntimeError):
            context.skill_catalog()
        self.assertEqual(exchange.calls, [])

    def test_resource_escape_rejects_before_ipc(self):
        _, context, exchange = _build(
            execution_profile="agent.run.sequential.conversation_tools_trusted_host.v4"
        )
        with self.assertRaises(RuntimeError):
            context.read_skill_resource(skill_id=SKILL["id"], path="../private")
        self.assertEqual(exchange.calls, [])
