"""Actual v2 worker preparation, artifact custody, and pre-semantic child launch."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import unittest
from contextlib import ExitStack
from dataclasses import replace
from unittest.mock import patch

from branespace.app.runtime.agent_worker.session import launch_agent_run_sequential_worker
from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.services.agents.tools.preparation.agent import (
    FunctionToolAgentUnavailable,
    prepare_function_tool_agent,
    require_function_tool_model_consumer,
)
from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from tests.integration.agents.function_tools.execution import test_model_moves as fixture
from tests.support.extensions.contract_sidecars import base_manifest_data


class FunctionToolAgentPreparationTests(unittest.TestCase):
    def harness(self, **values):
        harness = fixture.FunctionToolModelMoveTests()
        harness.addCleanup = self.enterContext(ExitStack()).callback
        harness.setUp(**values)
        return harness

    def arguments(self, harness):
        return dict(
            home=harness.home,
            plugin_source_roots=(harness.root,),
            mounted_runtime=harness.mounted,
            document=harness.document,
        )

    def test_exact_mounted_recipe_prepares_without_effects_and_launches_only_when_requested(self):
        harness = self.harness()
        before = harness.events.list_events()
        arguments = self.arguments(harness)
        prepared = prepare_function_tool_agent(**arguments, model=harness.prepared_model)
        prepared.require_current(**arguments)
        self.assertIs(prepared.model, harness.prepared_model)
        self.assertIs(prepared.generation, harness.mounted.loading_result)
        self.assertEqual(
            prepared.worker_facet_digest,
            harness.requirements[0].payload["agent_worker_facet_digest"],
        )
        self.assertEqual(prepared.worker_recipe.facet_id, "agent.run.worker_handler.sequential.v2")
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.events.list_events(), before)
        # Only the explicit low-level launch below executes the staged module in
        # a child. No semantic start, callback, Run authority, or tool effect occurs.
        worker = launch_agent_run_sequential_worker(
            app_home=harness.home, recipe=prepared.worker_recipe
        )
        self.addCleanup(worker.terminate)
        self.assertTrue(worker.is_ready)
        self.assertEqual(worker.provider_identity, (fixture.AGENT_PROVIDER, fixture.AGENT_PLUGIN))
        self.assertEqual(
            worker.launch_identity[5:7], (FUNCTION_TOOLS_PROFILE, prepared.worker_recipe.facet_id)
        )
        worker.close()
        self.assertTrue(worker.is_closed)
        self.assertIsNotNone(worker.clean_termination_evidence)
        self.assertEqual(harness.events.list_events(), before)

    def test_contextual_worker_keeps_its_exact_profile_and_static_model_requirement(self):
        content = b"accepted artifact"
        harness = self.harness(
            profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            artifacts=(
                {
                    "type": "artifact",
                    "artifact_id": "00000000-0000-4000-8000-000000000001",
                    "artifact_version_id": "00000000-0000-4000-8000-000000000002",
                    "content_object_id": hashlib.sha256(content).hexdigest(),
                    "display_name": "empty.txt",
                    "media_type": "text/plain",
                    "size_bytes": len(content),
                    "encoding": "base64",
                    "data": base64.b64encode(content).decode(),
                },
            ),
        )
        prepared = prepare_function_tool_agent(
            **self.arguments(harness), model=harness.prepared_model
        )
        self.assertEqual(
            prepared.worker_recipe.execution_profile, CONTEXTUAL_FUNCTION_TOOLS_PROFILE
        )
        self.assertEqual(
            prepared.role.runtime_requirement.payload["model_contract_id"],
            "model.infer.contextual_tools.v1",
        )
        self.assertEqual(harness.requests(), [])

    def test_unselected_agent_or_wrong_home_cannot_borrow_the_only_mounted_worker(self):
        harness = self.harness()
        arguments = self.arguments(harness)
        changes = (
            {"document": replace(harness.document, agent_provider_id="ai.example.other.agent")},
            {"document": replace(harness.document, agent_provider_plugin_id="ai.example.other")},
            {"home": harness.home / "another-home"},
            {"plugin_source_roots": (harness.root / "another-source",)},
        )
        before = harness.events.list_events()
        for change in changes:
            with (
                self.subTest(fields=tuple(change)),
                self.assertRaises(FunctionToolAgentUnavailable),
            ):
                prepare_function_tool_agent(**(arguments | change), model=harness.prepared_model)
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])

    def test_source_manifest_and_staged_worker_drift_invalidate_prepared_evidence(self):
        harness = self.harness()
        arguments = self.arguments(harness)
        prepared = prepare_function_tool_agent(**arguments, model=harness.prepared_model)
        path = harness.root / fixture.AGENT_PLUGIN / "plugin.json"
        original = path.read_text()
        path.write_text(json.dumps(json.loads(original) | {"name": "Changed worker source"}))
        with self.assertRaises(FunctionToolAgentUnavailable):
            prepared.require_current(**arguments)
        path.write_text(original)
        stage = verify_plugin_runtime_artifact_stage(
            app_home=harness.home,
            plugin_id=fixture.AGENT_PLUGIN,
            runtime_artifact_revision=prepared.worker_recipe.runtime_artifact_revision,
        )
        worker = stage.root_path / "worker.py"
        worker.chmod(0o600)
        worker.write_text("raise RuntimeError('unapproved worker content')\n")
        worker.chmod(0o400)
        with self.assertRaises(FunctionToolAgentUnavailable):
            prepared.require_current(**arguments)
        self.assertEqual(harness.requests(), [])

    def test_closure_and_remount_cannot_reuse_prepared_worker_custody(self):
        harness = self.harness()
        arguments = self.arguments(harness)
        prepared = prepare_function_tool_agent(**arguments, model=harness.prepared_model)
        asyncio.run(harness.mounted.stop())
        with self.assertRaises(FunctionToolAgentUnavailable):
            prepared.require_current(**arguments)
        replacement = mount_plugin_runtime(
            home=harness.home, source_roots=(harness.root,), loading_result=prepared.generation
        )
        self.addCleanup(lambda: asyncio.run(replacement.stop()))
        with self.assertRaises(FunctionToolAgentUnavailable):
            prepared.require_current(**(arguments | {"mounted_runtime": replacement}))

    def test_conflicting_or_missing_mounted_worker_facet_never_substitutes_fresh_evidence(self):
        harness = self.harness()
        original = harness.mounted.loading_result
        for facets in ((), original.agent_run_sequential_worker_facets * 2):
            changed = replace(original, agent_run_sequential_worker_facets=facets)
            with (
                patch.object(harness.mounted, "loading_result_for_host", return_value=changed),
                self.assertRaises(FunctionToolAgentUnavailable),
            ):
                prepare_function_tool_agent(
                    **self.arguments(harness),
                    model=replace(harness.prepared_model, generation=changed),
                )
        self.assertEqual(harness.requests(), [])

    def test_substituted_handler_name_is_rejected_against_fresh_staged_declaration(self):
        harness = self.harness()
        arguments = self.arguments(harness)
        prepared = prepare_function_tool_agent(**arguments, model=harness.prepared_model)
        object.__setattr__(prepared.worker_recipe, "_handler_name", "foreign_handler")
        with self.assertRaises(FunctionToolAgentUnavailable):
            prepared.require_current(**arguments)
        self.assertEqual(harness.requests(), [])

    def test_each_claimed_agent_profile_requires_its_exact_static_model_package(self):
        requirements = tuple(
            AgentRunSequentialRuntimeRequirementDescriptor(
                provider_id=fixture.AGENT_PROVIDER,
                provider_plugin_id=fixture.AGENT_PLUGIN,
                execution_profile=profile,
            )
            for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE)
        )
        raw = base_manifest_data(
            plugin_id=fixture.AGENT_PLUGIN,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {
                        "name": "agent.run",
                        "risk_class": "high",
                        "contract_references": [
                            {
                                "steward_plugin_id": "ai.branespace.core.agent_runtime",
                                "contract_id": item.execution_profile,
                                "contract_digest": agent_run_sequential_contract_digest(
                                    item.execution_profile
                                ),
                            }
                            for item in requirements
                        ],
                    }
                ],
                "requires": ["model.infer"],
                "contract_requirements": [
                    {
                        "name": "model.infer",
                        "accepts": [
                            {
                                "steward_plugin_id": "ai.branespace.core.models",
                                "contract_id": item.payload["model_contract_id"],
                                "contract_digest": item.payload["model_contract_digest"],
                            }
                            for item in requirements
                        ],
                    }
                ],
            },
        )
        manifest = PluginManifest.from_mapping(raw)
        for requirement in requirements:
            require_function_tool_model_consumer(manifest, requirement)
        raw["capabilities"]["contract_requirements"][0]["accepts"].pop()
        with self.assertRaisesRegex(ValueError, "model_consumer_requirement_missing"):
            require_function_tool_model_consumer(PluginManifest.from_mapping(raw), requirements[0])
