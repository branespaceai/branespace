"""Actual v2 worker preparation, artifact custody, and pre-semantic child launch."""

from __future__ import annotations

import unittest
from contextlib import ExitStack
from dataclasses import replace

from branespace.app.runtime.agent_worker.session import launch_agent_run_sequential_worker
from branespace.app.services.agents.tools.preparation.agent import (
    FunctionToolAgentUnavailable,
    prepare_function_tool_agent,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FUNCTION_TOOLS_PROFILE,
)
from tests.integration.agents.function_tools.execution import test_model_moves as fixture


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

    def test_substituted_handler_name_is_rejected_against_fresh_staged_declaration(self):
        harness = self.harness()
        arguments = self.arguments(harness)
        prepared = prepare_function_tool_agent(**arguments, model=harness.prepared_model)
        object.__setattr__(prepared.worker_recipe, "_handler_name", "foreign_handler")
        with self.assertRaises(FunctionToolAgentUnavailable):
            prepared.require_current(**arguments)
        self.assertEqual(harness.requests(), [])
