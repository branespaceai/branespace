"""Model facts and settings, not message counts, determine input capacity."""

import unittest
from dataclasses import replace

from branespace.kernel.domain.model_context.budgets import (
    BudgetSource,
    ContextBudgetError,
    ContextBudgetPolicy,
    ModelContextFacts,
    ModelContextOverride,
    ModelContextTarget,
    resolve_context_budget,
)


class ContextBudgetTests(unittest.TestCase):
    def setUp(self):
        self.target = ModelContextTarget("provider.local", "connection-a", "model-x", "route-1")
        self.policy = ContextBudgetPolicy(
            "settings-1",
            32_000,
            4096,
            10,
            70,
            preparation_source_bytes=1_048_576,
            output_reserve_percent=50,
        )
        self.unknown = ModelContextFacts("facts-1")

    def test_runtime_allocation_wins_over_architectural_and_configured_capacity(self):
        policy = replace(self.policy, overrides=(self.override(1_000_000),))
        facts = ModelContextFacts("small-runtime", 1_000_000, 8192)
        self.assertEqual(resolve_context_budget(self.target, facts, policy).input_token_limit, 4096)

    def test_separate_input_limit_does_not_subtract_output_twice(self):
        facts = ModelContextFacts("separate", input_token_limit=100_000, output_token_limit=8000)
        self.assertEqual(
            resolve_context_budget(self.target, facts, self.policy).input_token_limit, 100_000
        )

    def test_known_output_limit_constrains_default_reserve_but_not_silently_explicit_request(self):
        facts = ModelContextFacts("output", context_window_tokens=8192, output_token_limit=1024)
        self.assertEqual(
            resolve_context_budget(self.target, facts, self.policy).output_tokens, 1024
        )
        with self.assertRaises(ContextBudgetError):
            resolve_context_budget(self.target, facts, self.policy, output_tokens=4096)

    def test_duplicate_overrides_are_rejected_not_resolved_by_order(self):
        with self.assertRaises(ContextBudgetError):
            replace(self.policy, overrides=(self.override(32_000), self.override(1_000_000)))

    def test_model_override_works_without_connection_and_specific_connection_wins(self):
        broad = ModelContextOverride(self.target.provider_id, None, self.target.model_id, 64000)
        specific = self.override(128000)
        for order in ((broad, specific), (specific, broad)):
            policy = replace(self.policy, overrides=order)
            exact = resolve_context_budget(self.target, self.unknown, policy)
            self.assertEqual(exact.input_token_limit, 128000 - 4096)
            other = replace(self.target, connection_id="connection-b")
            result = resolve_context_budget(other, self.unknown, policy)
            self.assertEqual(result.input_token_limit, 64000 - 4096)
            self.assertEqual(result.source, BudgetSource.MODEL_OVERRIDE)
            known = resolve_context_budget(other, ModelContextFacts("known", 8192), policy)
            self.assertEqual(known.input_token_limit, 8192 - 4096)
            foreign = replace(other, provider_id="another-provider")
            self.assertEqual(
                resolve_context_budget(foreign, self.unknown, policy).source,
                BudgetSource.MODULE_FALLBACK,
            )

    def test_bool_float_zero_negative_are_not_token_counts(self):
        for value in (True, 1.5, 0, -1):
            with self.subTest(value=value), self.assertRaises(ContextBudgetError):
                ModelContextFacts("invalid", input_token_limit=value)

    def override(self, count):
        return ModelContextOverride(*self.target.selection, count)
