"""Profile roles share source only within one fresh post-callback observation."""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.runs.memory_aware import outer_evidence
from branespace.app.services.agents.runs.memory_aware.outer_evidence_values import (
    _AgentRunMemoryAwareOuterPrebindingUnavailable,
)
from branespace.app.services.agents.tools.preparation import profile
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    AgentToolProviderOptionsResolverReference,
)
from branespace.app.services.extensions.runtime.mounted import mounted_currentness
from branespace.kernel.domain.agents.sequential.contracts import (
    sequential_session_metadata as metadata,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginDiscovery
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture
from tests.support.agents.sequential.runtime import COMPUTER_PLUGIN_ID


class ProfileSourceObservationTests(unittest.TestCase):
    def harness(self, *, native=False):
        return fixture.FunctionToolProfilePreparationTests.harness(self, native=native)

    @staticmethod
    def native(harness, role="image_generation", capability="image.generate"):
        return profile._native(
            harness.home, (harness.root,), harness.mounted, harness.document, role, capability
        )

    def test_native_roles_discover_once_after_each_options_callback(self):
        harness = self.harness(native=True)
        before = harness.events.list_events()
        steps = []
        resolve = AgentToolProviderOptionsResolverReference.resolve

        def options(resolver, query, context):
            result = resolve(resolver, query, context)
            steps.append("options")
            return result

        def discovery(roots):
            steps.append("discovery")
            return discover_source_plugins(roots)

        with (
            patch.object(AgentToolProviderOptionsResolverReference, "resolve", options),
            patch.object(profile, "discover_source_plugins", discovery),
            patch.object(
                outer_evidence,
                "discover_source_plugins",
                side_effect=AssertionError("source evidence repeated discovery"),
            ),
            patch.object(
                mounted_currentness,
                "discover_source_plugins",
                side_effect=AssertionError("mounted check repeated discovery"),
            ),
        ):
            for role, capability in (
                ("image_generation", "image.generate"),
                ("web_search", "web.search"),
                ("image_generation", "image.generate"),
            ):
                self.assertIsNotNone(self.native(harness, role, capability))
        self.assertEqual(steps, ["options", "discovery"] * 3)
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_native_source_change_inside_options_callback_is_rejected(self):
        harness = self.harness(native=True)
        self.assertIsNotNone(self.native(harness))
        manifest = harness.root / "ai.fixture.native" / "plugin.json"
        original_bytes = manifest.read_bytes()
        original = AgentToolProviderOptionsResolverReference.resolve
        mutations = []

        def change_source(resolver, query, context):
            result = original(resolver, query, context)
            value = json.loads(original_bytes)
            value["version"] = "9.9.9"
            manifest.write_text(json.dumps(value))
            mutations.append(resolver.provider_id)
            return result

        try:
            with (
                patch.object(AgentToolProviderOptionsResolverReference, "resolve", change_source),
                self.assertRaises(_AgentRunMemoryAwareOuterPrebindingUnavailable),
            ):
                self.native(harness)
        finally:
            manifest.write_bytes(original_bytes)
        self.assertEqual(mutations, ["ai.fixture.native.image_generate"])
        self.assertIsNotNone(self.native(harness))
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_computer_checks_reuse_published_release_and_next_check_sees_disable(self):
        harness = self.harness()
        prepared = profile.prepare_function_tool_profile(
            **fixture.FunctionToolProfilePreparationTests.arguments(self, harness)
        )
        computer = fixture.FunctionToolProfilePreparationTests.computer(self, harness)
        before = harness.events.list_events()
        with (
            patch.object(profile, "discover_source_plugins", wraps=discover_source_plugins) as read,
            patch.object(
                outer_evidence,
                "discover_source_plugins",
                side_effect=AssertionError("source evidence repeated discovery"),
            ),
            patch.object(
                mounted_currentness,
                "discover_source_plugins",
                side_effect=AssertionError("mounted check repeated discovery"),
            ),
            patch.object(profile, "_source_evidence", side_effect=AssertionError("reconstruction")),
            patch.object(
                profile, "_require_source_activation", side_effect=AssertionError("stage")
            ),
        ):
            for _ in range(3):
                profile._require_computer_source(prepared, computer)
            self.assertEqual(read.call_count, 0)
        self.assertEqual(harness.events.list_events(), before)
        disable_plugin(
            home=harness.home,
            plugin_id=COMPUTER_PLUGIN_ID,
            plugin_source_roots=(harness.root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with (
            patch.object(profile, "discover_source_plugins", wraps=discover_source_plugins) as read,
            self.assertRaises(ValueError),
        ):
            profile._require_computer_source(prepared, computer)
        self.assertEqual(read.call_count, 0)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_retained_binding_check_avoids_reconstruction_and_distinguishes_json_types(self):
        harness = self.harness()
        prepared = profile.prepare_function_tool_profile(
            **fixture.FunctionToolProfilePreparationTests.arguments(self, harness)
        )
        computer = fixture.FunctionToolProfilePreparationTests.computer(self, harness)
        binding = prepared.bind(computer=computer)
        original = binding.payload
        with patch.object(
            metadata,
            "validate_sequential_agent_run_binding",
            wraps=metadata.validate_sequential_agent_run_binding,
        ) as validate:
            for _ in range(3):
                prepared.require_binding_current(binding, computer=computer)
            self.assertEqual(validate.call_count, 0)
        for mutate in (
            lambda value: value.update(schema_version=2.0),
            lambda value: value["function_tool_bindings"][0].update(schema_version=True),
            lambda value: value.update(model_id="different"),
        ):
            changed = json.loads(canonical_json_bytes(original))
            mutate(changed)
            try:
                object.__setattr__(binding, "payload", changed)
                with self.assertRaises(ValueError):
                    prepared.require_binding_current(binding, computer=computer)
            finally:
                object.__setattr__(binding, "payload", original)
        prepared.require_binding_current(binding, computer=computer)
        computer._revoke_initial_challenge_preparation()
        with self.assertRaises(RuntimeError):
            prepared.require_binding_current(binding, computer=computer)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_supplied_source_evidence_rejects_malformed_observation(self):
        for discovery in (
            object(),
            SourcePluginDiscovery(records=[]),
            SourcePluginDiscovery(errors=(object(),)),
        ):
            with (
                self.subTest(kind=type(discovery).__name__),
                self.assertRaises(_AgentRunMemoryAwareOuterPrebindingUnavailable),
            ):
                outer_evidence._source_evidence(
                    app_home=Path("/unused"),
                    source_roots=(),
                    selected_plugin_ids=(),
                    _source_discovery=discovery,
                )

    def test_computer_retained_binding_rejects_changed_sidecar_and_recipe(self):
        for member in ("_contract_sidecar", "_runtime_artifact_revision"):
            with self.subTest(member=member):
                harness = self.harness()
                prepared = profile.prepare_function_tool_profile(
                    **fixture.FunctionToolProfilePreparationTests.arguments(self, harness)
                )
                computer = fixture.FunctionToolProfilePreparationTests.computer(self, harness)
                facet = prepared.agent.generation.computer_provider_runtime_facets[0]
                target = facet if member == "_contract_sidecar" else facet.supervisor_launch_recipe
                original = getattr(target, member)
                changed = (
                    replace(original, contract_digest="sha256:" + "f" * 64)
                    if member == "_contract_sidecar"
                    else "sha256:" + "f" * 64
                )
                try:
                    object.__setattr__(target, member, changed)
                    with self.assertRaises(RuntimeError):
                        profile._require_computer_source(prepared, computer)
                finally:
                    object.__setattr__(target, member, original)
                with self.assertRaises(RuntimeError):
                    profile._require_computer_source(prepared, computer)
                self.assertEqual(harness.requests(), [])
                self.assertFalse(harness.computer_calls.exists())

    def test_computer_replacement_facet_must_match_retained_catalog_facet(self):
        harness = self.harness()
        prepared = profile.prepare_function_tool_profile(
            **fixture.FunctionToolProfilePreparationTests.arguments(self, harness)
        )
        computer = fixture.FunctionToolProfilePreparationTests.computer(self, harness)
        runtime = prepared.agent.generation
        original = runtime.computer_provider_runtime_facets
        facet = original[0]
        replacement = object.__new__(type(facet))
        for member in type(facet).__slots__:
            object.__setattr__(replacement, member, getattr(facet, member))
        object.__setattr__(
            replacement,
            "_contract_sidecar",
            replace(facet.contract_sidecar, contract_digest="sha256:" + "f" * 64),
        )
        try:
            object.__setattr__(runtime, "computer_provider_runtime_facets", (replacement,))
            with self.assertRaises(ValueError):
                profile._require_computer_source(prepared, computer)
        finally:
            object.__setattr__(runtime, "computer_provider_runtime_facets", original)
        profile._require_computer_source(prepared, computer)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())
