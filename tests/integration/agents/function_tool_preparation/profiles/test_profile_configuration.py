"""Saved configuration reuse retains current authority and per-consumer custody."""

from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.agent_tools import function_tool_profile_preparation as preparation
from branespace.app.services.agent_tools.function_tool_profile_preparation import (
    FunctionToolProfileUnavailable,
    prepare_function_tool_profile,
    warm_function_tool_profile_configuration,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture


class FunctionToolProfileConfigurationTests(unittest.TestCase):
    def arranged(self, *, native=True):
        case = fixture.FunctionToolProfilePreparationTests()
        self.addCleanup(case.doCleanups)
        return case, case.harness(native=native)

    def test_warm_profile_materializes_distinct_consumers_without_repeating_options(self):
        case, harness = self.arranged()
        before = harness.events.list_events()
        arguments = case.arguments(harness)
        with patch.object(
            preparation, "_compile_configuration", wraps=preparation._compile_configuration
        ) as compile_config:
            warm_function_tool_profile_configuration(**arguments)
            first = prepare_function_tool_profile(**arguments)
            second = prepare_function_tool_profile(**arguments)
            self.assertIsNot(first.record, second.record)
            self.assertIsNot(first.agent, second.agent)
            self.assertIsNot(first.agent.model, second.agent.model)
            self.assertIs(first.agent.model.handler, second.agent.model.handler)
            self.assertIs(first.agent.worker_recipe, second.agent.worker_recipe)
            with (
                patch.object(
                    preparation, "prepare_function_tool_model", side_effect=AssertionError
                ),
                patch.object(
                    preparation, "prepare_function_tool_agent", side_effect=AssertionError
                ),
                patch.object(preparation, "_native", side_effect=AssertionError),
                patch.object(preparation, "_projections", side_effect=AssertionError),
            ):
                for _ in range(17):
                    first.require_current()
                second.require_current()
            self.assertEqual(compile_config.call_count, 1)
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_mutated_consumer_cannot_change_cached_configuration_or_another_consumer(self):
        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
        first = prepare_function_tool_profile(**arguments)
        second = prepare_function_tool_profile(**arguments)
        original = first.record.document
        object.__setattr__(first.record, "document", replace(original, display_name="forged"))
        with self.assertRaises(FunctionToolProfileUnavailable):
            first.require_current()
        second.require_current()
        third = prepare_function_tool_profile(**arguments)
        self.assertEqual(third.record.document, original)
        third.require_current()
        self.assertEqual(harness.requests(), [])

    def test_worker_settings_change_invalidates_existing_configuration_without_resurrection(self):
        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
        old = prepare_function_tool_profile(**arguments)
        activation = old.agent.caller_activation
        for _ in range(2):
            case.replace_worker_settings(harness, activation)
            with self.assertRaises(FunctionToolProfileUnavailable):
                old.require_current()
            current = prepare_function_tool_profile(**arguments)
            current.require_current()
            self.assertNotEqual(current.worker_settings, old.worker_settings)
        self.assertEqual(harness.requests(), [])

    def test_new_consumer_resolves_computer_selection_again_before_reusing_configuration(self):
        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
        prepare_function_tool_profile(**arguments)
        catalog_type = type(harness.mounted.computer_resources)
        with (
            patch.object(
                catalog_type,
                "resolve_current_resource_reference_for_selection",
                side_effect=ValueError("resource unavailable"),
            ),
            self.assertRaises(FunctionToolProfileUnavailable),
        ):
            prepare_function_tool_profile(**arguments)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_oversize_metadata_uses_original_proof_without_retaining_prepared_values(self):
        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
        with patch.object(
            preparation,
            "capture_profile_metadata",
            side_effect=preparation._ProfileMetadataCacheIneligible,
        ):
            config = warm_function_tool_profile_configuration(**arguments)
        self.assertFalse(config.cacheable)
        before = harness.events.list_events()
        with patch.object(
            preparation, "_configuration_values", wraps=preparation._configuration_values
        ) as compile_values:
            first = prepare_function_tool_profile(**arguments)
            second = prepare_function_tool_profile(**arguments)
            self.assertIsNot(first.record, second.record)
            self.assertIsNot(first.agent.model, second.agent.model)
            prior = compile_values.call_count
            first.require_current()
            self.assertGreater(compile_values.call_count, prior)
        object.__setattr__(
            first.record, "document", replace(first.record.document, display_name="forged")
        )
        with self.assertRaises(FunctionToolProfileUnavailable):
            first.require_current()
        second.require_current()
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])

    def test_borrowed_lease_cannot_authorize_foreign_configuration_metadata(self):
        case, harness = self.arranged(native=False)
        original = prepare_function_tool_profile(**case.arguments(harness))
        calls = []

        class ForeignMetadata:
            def require_matches(self, *args):
                calls.append("called")

        real = original._configuration
        forged = preparation._PreparedFunctionToolConfiguration(
            ForeignMetadata(), real.dependency_keys, real.lease
        )
        with self.assertRaises(AttributeError):
            object.__setattr__(real, "metadata", ForeignMetadata())
        with self.assertRaises(FunctionToolProfileUnavailable):
            replace(original, _configuration=forged).require_current()
        original.require_current()
        self.assertEqual(calls, [])
