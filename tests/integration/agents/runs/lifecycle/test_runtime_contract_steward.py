from __future__ import annotations

import unittest

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_FAILURE_CLOSED_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_RECORDED_EVENT_TYPE,
    CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"
STEWARD_PLUGIN_ID = "ai.branespace.core.agent_runtime"


class AgentRuntimeContractStewardTests(unittest.TestCase):
    def test_source_catalog_manifest_is_inert_and_declares_exact_contracts(self) -> None:
        discovery = discover_source_plugins((PLUGIN_SOURCE_ROOT,))
        matching = tuple(
            record for record in discovery.records if record.manifest.id == STEWARD_PLUGIN_ID
        )

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(matching), 1)
        manifest = matching[0].manifest
        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.version, "0.1.11")
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(
            tuple(contract.contract_id for contract in manifest.capabilities.contracts),
            (
                "agent.run.conversation_artifacts.v1",
                "agent.run.sequential.trusted_host.v1",
                "agent.run.sequential.contextual_trusted_host.v1",
                "agent.run.sequential.response.transform.public_text.v1",
                "agent.run.sequential.conversation_tools_trusted_host.v4",
                "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
            ),
        )
        self.assertEqual(
            manifest.event_types,
            (
                AGENT_RUN_MODEL_INFERENCE_INTENT_RECORDED_EVENT_TYPE,
                AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
                AGENT_RUN_FAILURE_CLOSED_EVENT_TYPE,
            ),
        )
        self.assertEqual(
            manifest.relation_types,
            (CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE,),
        )
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(dict(manifest.settings_schema), {})

    def test_steward_has_no_runtime_source(self) -> None:
        plugin_dir = PLUGIN_SOURCE_ROOT / "core.agent_runtime"

        self.assertEqual(tuple(plugin_dir.glob("*.py")), ())
        self.assertEqual(tuple(plugin_dir.glob("**/__init__.py")), ())


if __name__ == "__main__":
    unittest.main()
