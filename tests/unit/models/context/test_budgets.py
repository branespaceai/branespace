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
from branespace.kernel.domain.model_context.metadata import (
    model_context_facts_payload,
    parse_model_context_facts,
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

    def test_module_fallback_is_explicit_and_reserves_output(self):
        budget = resolve_context_budget(self.target, self.unknown, self.policy)
        self.assertEqual(budget.input_token_limit, 27_904)
        self.assertEqual(budget.source, BudgetSource.MODULE_FALLBACK)
        self.assertEqual(budget.usable_input_tokens(estimated=True), 25_113)
        self.assertEqual(budget.usable_input_tokens(estimated=False), 27_904)

    def test_default_response_reserve_scales_to_small_runtime_windows(self):
        for capacity in (2048, 4096):
            with self.subTest(capacity=capacity):
                facts = ModelContextFacts("local", 128000, capacity)
                budget = resolve_context_budget(self.target, facts, self.policy)
                self.assertEqual(budget.output_tokens, capacity // 2)
                self.assertEqual(budget.input_token_limit, capacity // 2)

    def test_known_large_window_never_uses_fallback(self):
        budget = resolve_context_budget(
            self.target, ModelContextFacts("large", context_window_tokens=1_000_000), self.policy
        )
        self.assertEqual(budget.input_token_limit, 995_904)
        self.assertEqual(budget.source, BudgetSource.PROVIDER)

    def test_unallocated_local_model_uses_policy_bounded_by_architecture(self):
        facts = ModelContextFacts(
            "unloaded", context_window_tokens=1_000_000, requires_runtime_allocation=True
        )
        budget = resolve_context_budget(self.target, facts, self.policy)
        self.assertEqual(budget.input_token_limit, 27_904)
        self.assertEqual(budget.source, BudgetSource.MODULE_FALLBACK)
        small = replace(facts, context_window_tokens=8192)
        self.assertEqual(
            resolve_context_budget(self.target, small, self.policy).input_token_limit, 4096
        )
        allocated = replace(facts, runtime_context_tokens=128_000)
        self.assertEqual(
            resolve_context_budget(self.target, allocated, self.policy).input_token_limit, 123_904
        )

    def test_runtime_allocation_wins_over_architectural_and_configured_capacity(self):
        policy = replace(self.policy, overrides=(self.override(1_000_000),))
        facts = ModelContextFacts("small-runtime", 1_000_000, 8192)
        self.assertEqual(resolve_context_budget(self.target, facts, policy).input_token_limit, 4096)

    def test_separate_input_limit_does_not_subtract_output_twice(self):
        facts = ModelContextFacts("separate", input_token_limit=100_000, output_token_limit=8000)
        self.assertEqual(
            resolve_context_budget(self.target, facts, self.policy).input_token_limit, 100_000
        )

    def test_shared_and_independent_constraints_both_apply(self):
        facts = ModelContextFacts("both", context_window_tokens=100_000, input_token_limit=80_000)
        self.assertEqual(
            resolve_context_budget(self.target, facts, self.policy).input_token_limit, 80_000
        )

    def test_exact_override_is_qualified_by_provider_connection_and_model(self):
        policy = replace(self.policy, overrides=(self.override(1_000_000),))
        self.assertEqual(
            resolve_context_budget(self.target, self.unknown, policy).input_token_limit, 995_904
        )
        for change in (
            {"provider_id": "provider.other"},
            {"connection_id": "connection-b"},
            {"model_id": "auto"},
        ):
            with self.subTest(change=change):
                budget = resolve_context_budget(
                    replace(self.target, **change), self.unknown, policy
                )
                self.assertEqual(budget.source, BudgetSource.MODULE_FALLBACK)

    def test_known_output_limit_constrains_default_reserve_but_not_silently_explicit_request(self):
        facts = ModelContextFacts("output", context_window_tokens=8192, output_token_limit=1024)
        self.assertEqual(
            resolve_context_budget(self.target, facts, self.policy).output_tokens, 1024
        )
        with self.assertRaises(ContextBudgetError):
            resolve_context_budget(self.target, facts, self.policy, output_tokens=4096)

    def test_output_only_facts_preserve_output_constraint_and_use_fallback_for_input(self):
        facts = ModelContextFacts("partial", output_token_limit=1024)
        budget = resolve_context_budget(self.target, facts, self.policy)
        self.assertEqual((budget.input_token_limit, budget.output_tokens), (30_976, 1024))
        self.assertEqual(budget.source, BudgetSource.MODULE_FALLBACK)

    def test_explicit_reservation_is_rejected_when_it_consumes_the_window(self):
        with self.assertRaises(ContextBudgetError):
            resolve_context_budget(
                self.target,
                self.unknown,
                replace(self.policy, fallback_context_tokens=1000),
                output_tokens=1000,
            )

    def test_route_facts_settings_and_same_revision_value_changes_invalidate_preparation(self):
        budget = resolve_context_budget(self.target, self.unknown, self.policy)
        budget.require_current(self.target, self.unknown, self.policy)
        for target, facts, policy in (
            (replace(self.target, revision="route-2"), self.unknown, self.policy),
            (self.target, replace(self.unknown, runtime_context_tokens=8192), self.policy),
            (self.target, self.unknown, replace(self.policy, revision="settings-2")),
            (self.target, self.unknown, replace(self.policy, fallback_context_tokens=64_000)),
        ):
            with self.assertRaises(ContextBudgetError):
                budget.require_current(target, facts, policy)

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

    def test_closed_metadata_retains_absence_and_revision(self):
        value = model_context_facts_payload(input_token_limit=128_000, output_token_limit=8000)
        facts = parse_model_context_facts(value)
        self.assertEqual(facts.input_token_limit, 128_000)
        self.assertIsNone(facts.context_window_tokens)
        self.assertEqual(facts, parse_model_context_facts(value))
        with self.assertRaises(ContextBudgetError):
            parse_model_context_facts(value | {"arbitrary": "field"})
        self.assertIsNone(parse_model_context_facts(None).input_token_limit)

    def test_reported_model_revision_changes_fact_identity_without_inventing_capacity(self):
        first = parse_model_context_facts(model_context_facts_payload(model_revision="weights-a"))
        second = parse_model_context_facts(model_context_facts_payload(model_revision="weights-b"))
        self.assertNotEqual(first.revision, second.revision)
        self.assertIsNone(first.context_window_tokens)
        self.assertEqual(first.model_revision, "weights-a")

    def override(self, count):
        return ModelContextOverride(*self.target.selection, count)
