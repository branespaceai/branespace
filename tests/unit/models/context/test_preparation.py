import unittest
from hashlib import sha256

from branespace.kernel.domain.model_context.budgets import (
    ContextBudgetError,
    ContextBudgetPolicy,
    ModelContextFacts,
    ModelContextTarget,
    resolve_context_budget,
)
from branespace.kernel.domain.model_context.preparation import (
    ModelContextPreparation,
    ModelRequestMeasurement,
    TokenCountKind,
)


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.target = ModelContextTarget("provider", "connection", "model", "r1")
        self.facts = ModelContextFacts("f1", context_window_tokens=1000)
        self.policy = ContextBudgetPolicy(
            "p1", 32000, 100, 20, 70, preparation_source_bytes=1_048_576, output_reserve_percent=50
        )
        self.budget = resolve_context_budget(self.target, self.facts, self.policy)

    def test_complete_native_request_is_committed_including_tools_and_instructions(self):
        native = b'{"input":"hello","tools":[{"name":"work"}],"instructions":"be careful"}'
        measurement = ModelRequestMeasurement(sha256(native).hexdigest(), 20, "measured", "test")
        prepared = ModelContextPreparation(self.budget, measurement)
        prepared.require_dispatch(
            native_request=native, target=self.target, facts=self.facts, policy=self.policy
        )
        for changed in (
            native + b" ",
            native.replace(b"work", b"other"),
            native.replace(b"careful", b"brief"),
        ):
            with self.assertRaises(ContextBudgetError):
                prepared.require_dispatch(
                    native_request=changed, target=self.target, facts=self.facts, policy=self.policy
                )

    def test_estimate_uses_margin_and_measured_count_uses_actual_budget(self):
        digest = sha256(b"request").hexdigest()
        self.assertTrue(ModelRequestMeasurement(digest, 800, "measured", "test").fits(self.budget))
        self.assertFalse(
            ModelRequestMeasurement(digest, 800, "estimated", "test").fits(self.budget)
        )
        self.assertFalse(ModelRequestMeasurement(digest, 901, "measured", "test").fits(self.budget))

    def test_invalid_counts_are_not_zero_or_assumed_exact(self):
        for count in (True, -1, 2.0, None):
            with self.subTest(count=count), self.assertRaises((ContextBudgetError, ValueError)):
                ModelRequestMeasurement(
                    sha256(b"x").hexdigest(), count, TokenCountKind.MEASURED, "test"
                )
