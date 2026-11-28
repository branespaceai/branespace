import unittest
from contextlib import suppress
from hashlib import sha256
from unittest.mock import Mock

from branespace.kernel.domain.model_context.budgets import (
    ContextBudgetError,
    ContextBudgetPolicy,
    ModelContextFacts,
    ModelContextTarget,
    resolve_context_budget,
)
from branespace.kernel.domain.model_context.compaction import (
    CompactionCancelled,
    CompactionOutcomeUnknown,
    CompactionPhase,
    ContextSourceSpan,
    ContextUnit,
    InitialContextProgressBusy,
    canonical_coverage,
)
from branespace.kernel.domain.model_context.preparation import ModelRequestMeasurement
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.capabilities.context_compaction import CompactionOperation


def unit(name, text, protected=False, role="user"):
    return ContextUnit(
        name,
        text,
        role,
        (ContextSourceSpan(name, "revision", 0, len(text)),),
        not protected,
        not protected and role != "tool_exchange",
    )


class CompactionCustodyTests(unittest.TestCase):
    def setUp(self):
        self.units = (unit("old", "history" * 80), unit("goal", "current request", True))
        self.progress, self.published, self.calls = [], [], []
        self.budget = resolve_context_budget(
            ModelContextTarget("provider", "connection", "model", "r1"),
            ModelContextFacts("f1", context_window_tokens=500),
            ContextBudgetPolicy(
                "p1",
                32000,
                100,
                0,
                70,
                preparation_source_bytes=1_048_576,
                output_reserve_percent=50,
            ),
        )
        self.current = True

    def operation(self, **kwargs):
        def require_current():
            if not self.current:
                raise ContextBudgetError("authority changed")
            return True

        def measure(units):
            # The host measurement port admits disclosure; the result is data.
            if operation._require_current() is not True:
                raise ContextBudgetError("authority changed")
            data = "|".join(item.text for item in units).encode()
            result = ModelRequestMeasurement(
                sha256(data).hexdigest(), 10 + len(data), "measured", "fixture"
            )
            return result

        def summarize(units, instructions, maximum):
            self.calls.append((units, maximum))
            return "remembered facts"

        def publish(*values):
            if operation._require_current() is not True:
                raise ContextBudgetError("authority changed")
            self.published.append(values)

        operation = CompactionOperation(
            operation_id="operation",
            units=self.units,
            budget=self.budget,
            summary_output_limit=100,
            measure=measure,
            summary_fits=lambda units, instructions, maximum: True,
            summarize=kwargs.get("summarize", summarize),
            require_current=require_current,
            progress=self.progress.append,
            publish=publish,
        )
        return operation

    @staticmethod
    def provider(request, context):
        context.started()
        handle = context.summarize(
            (request["units"][0],), instructions="summarize", max_output_tokens=100
        )
        return {"units": (handle, request["units"][1])}

    def test_provider_failure_is_closed_and_cannot_be_swallowed(self):
        for supplied, expected in (
            ("protected_context_exceeds_budget", "protected_context_exceeds_budget"),
            ("storage_busy", "invalid_compaction_result"),
            ("private provider error", "invalid_compaction_result"),
        ):

            def provider(request, context, reason=supplied):
                with suppress(ContextBudgetError):
                    context.fail(reason)
                return request

            with (
                self.subTest(reason=supplied),
                self.assertRaisesRegex(ContextBudgetError, expected),
            ):
                self.operation().run(provider)
            self.assertEqual(self.progress[-1].reason, expected)
            self.assertFalse(self.published)

    def test_failed_summary_measurement_cannot_be_retried_or_published(self):
        operation = self.operation()
        counter = Mock(side_effect=RuntimeError("private measurement details"))

        def provider(request, context):
            for _ in range(2):
                with self.assertRaisesRegex(ContextBudgetError, "^context_budget_unavailable$"):
                    context.summary_fits(("old",), instructions="Summarize", max_output_tokens=100)
            return {"units": request["units"]}

        operation._summary_fits = counter
        with self.assertRaisesRegex(ContextBudgetError, "^context_budget_unavailable$"):
            operation.run(provider)
        counter.assert_called_once()
        self.assertFalse(self.calls)
        self.assertFalse(self.published)
        self.assertEqual(self.progress[-1].reason, "context_budget_unavailable")

    def test_measurement_preserves_cancellation_and_uncertain_outcomes(self):
        for error, phase in (
            (CompactionCancelled(), "cancelled"),
            (TransactionOutcomeUnknownError(), "outcome_unknown"),
        ):
            operation = self.operation()
            operation._measure = Mock(side_effect=error)
            with self.subTest(phase=phase), self.assertRaises(type(error)) as raised:
                operation.run(self.provider)
            self.assertIs(raised.exception, error)
            self.assertEqual(self.progress[-1].phase, phase)
            self.assertFalse(self.published)

    def test_measurement_cannot_claim_an_initial_progress_refusal(self):
        operation = self.operation()
        operation._measure = Mock(side_effect=InitialContextProgressBusy())
        with self.assertRaisesRegex(ContextBudgetError, "context_budget_unavailable") as caught:
            operation.run(self.provider)
        self.assertIs(type(caught.exception), ContextBudgetError)
        self.assertEqual(self.progress[-1].reason, "context_budget_unavailable")
        self.assertFalse(self.calls)
        self.assertFalse(self.published)

    def test_uncertain_outer_result_survives_an_earlier_measurement_failure(self):
        operation = self.operation()

        def provider(request, context):
            with self.assertRaises(ContextBudgetError):
                context.summary_fits(("old",), instructions="Summarize", max_output_tokens=100)
            raise CompactionOutcomeUnknown()

        operation._summary_fits = Mock(side_effect=ValueError("measurement unavailable"))
        with self.assertRaises(CompactionOutcomeUnknown):
            operation.run(provider)
        self.assertEqual(self.progress[-1].phase, "outcome_unknown")
        self.assertFalse(self.published)

    def test_shared_operation_preserves_coverage_and_protected_content(self):
        result = self.operation().run(self.provider)
        self.assertEqual(result[-1], self.units[-1])
        self.assertEqual(
            canonical_coverage(s for u in result for s in u.sources),
            canonical_coverage(s for u in self.units for s in u.sources),
        )
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.published), 1)
        self.assertEqual(
            [p.phase for p in self.progress],
            [CompactionPhase.MEASURING, CompactionPhase.COMPACTING, CompactionPhase.COMPLETED],
        )

    def test_plugin_configures_policy_once_before_measurement(self):
        operation = self.operation()
        operation.budget = None
        operation._target = self.budget.target
        operation._facts = ModelContextFacts("f1", context_window_tokens=500)

        def provider(request, context):
            self.assertEqual(set(request), {"units"})
            configured = context.configure_policy(
                ContextBudgetPolicy(
                    "p1",
                    32000,
                    100,
                    0,
                    70,
                    preparation_source_bytes=1_048_576,
                    output_reserve_percent=50,
                )
            )
            self.assertEqual(configured["input_limit_tokens"], 400)
            with self.assertRaises(ContextBudgetError):
                context.configure_policy(
                    ContextBudgetPolicy(
                        "p2",
                        32000,
                        100,
                        0,
                        70,
                        preparation_source_bytes=1_048_576,
                        output_reserve_percent=50,
                    )
                )
            return self.provider(configured, context)

        self.assertEqual(operation.run(provider)[-1], self.units[-1])

    def test_omitted_source_or_substituted_handle_cannot_publish(self):
        for handles in (
            ("goal",),
            ("old",),
            ("foreign", "goal"),
            ("goal", "old"),
            ("old", "old", "goal"),
        ):
            with self.subTest(handles=handles), self.assertRaises(ContextBudgetError):
                self.operation().run(lambda request, ctx, selected=handles: {"units": selected})
        self.assertFalse(self.published)

    def test_protected_unit_never_reaches_summarizer(self):
        def provider(request, ctx):
            ctx.started()
            ctx.summarize(("goal",), instructions="summary", max_output_tokens=10)

        with self.assertRaises(ContextBudgetError):
            self.operation().run(provider)
        self.assertFalse(self.calls)

    def test_authority_change_after_summary_prevents_publication(self):
        def summary(*args):
            self.current = False
            return "summary"

        with self.assertRaises(ContextBudgetError):
            self.operation(summarize=summary).run(self.provider)
        self.assertFalse(self.published)

    def test_final_validation_reuses_checks_between_callback_boundaries(self):
        self.units = (unit("goal", "request", True),)
        operation = self.operation()
        require_current, measure = operation._require_current, operation._measure
        calls = []

        def current():
            calls.append("authority")
            return require_current()

        def measured(units):
            calls.append("measure")
            return measure(units)

        def provider(request, context):
            calls.clear()
            return {"units": request["units"]}

        operation._require_current, operation._measure = current, measured
        operation._publish = lambda *values: calls.append("publish")
        self.assertEqual(operation.run(provider), self.units)
        self.assertEqual(calls, ["measure", "authority", "publish"])

    def test_summary_admission_is_not_repeated_between_pure_helpers(self):
        operation = self.operation()
        require_current = operation._require_current
        calls = []

        def current():
            calls.append("authority")
            return require_current()

        def fits(*args):
            calls.append("fits")
            return True

        def summarize(*args):
            calls.append("summary")
            return "remembered facts"

        operation._require_current = current
        operation._summary_fits, operation._summarize = fits, summarize
        operation._started = True
        operation.summarize(("old",), instructions="summarize", max_output_tokens=100)
        self.assertEqual(calls, ["authority", "fits", "authority", "summary", "authority"])

    def test_result_mapping_mutation_denies_before_final_measurement(self):
        self.units = (unit("goal", "request", True),)
        operation = self.operation()
        measure, measured = operation._measure, []

        def observed(units):
            result = measure(units)
            measured.append(True)
            return result

        class ProviderResult(dict):
            def __getitem__(result, key):
                self.current = False
                return super().__getitem__(key)

        operation._measure = observed
        with self.assertRaisesRegex(ContextBudgetError, "authority changed"):
            operation.run(lambda request, context: ProviderResult(units=request["units"]))
        self.assertEqual(measured, [True])
        self.assertFalse(self.published)

    def test_final_measurement_revocation_denies_publication(self):
        self.units = (unit("goal", "request", True),)
        operation = self.operation()
        measure, measured = operation._measure, []

        def revoke_after_count(units):
            result = measure(units)
            measured.append(True)
            if len(measured) == 2:
                self.current = False
            return result

        operation._measure = revoke_after_count
        with self.assertRaisesRegex(ContextBudgetError, "authority changed"):
            operation.run(lambda request, context: {"units": request["units"]})
        self.assertEqual(measured, [True, True])
        self.assertFalse(self.published)

    def test_callbacks_expire_and_no_summary_retry_on_failure(self):
        operation = self.operation(
            summarize=lambda *args: (_ for _ in ()).throw(RuntimeError("failure"))
        )
        with self.assertRaises(RuntimeError):
            operation.run(self.provider)
        with self.assertRaises(ContextBudgetError):
            operation.measure(("old",))
        self.assertFalse(self.published)
        self.assertEqual(self.progress[-1].phase, CompactionPhase.FAILED)

    def test_split_preserves_ordered_source_spans_and_cannot_split_tools(self):
        def provider(request, ctx):
            ctx.started()
            pieces = ctx.split("old")
            summaries = []
            for piece in pieces:
                summaries.append(
                    ctx.summarize((piece,), instructions="summary", max_output_tokens=100)
                )
            return {"units": (*summaries, "goal")}

        result = self.operation().run(provider)
        self.assertEqual(
            canonical_coverage(s for u in result for s in u.sources),
            canonical_coverage(s for u in self.units for s in u.sources),
        )
        self.units = (unit("old", "tool result" * 60, role="tool_exchange"), self.units[-1])
        with self.assertRaises(ContextBudgetError):
            self.operation().run(provider)

    def test_consumed_handles_cannot_trigger_duplicate_model_effects(self):
        def provider(request, ctx):
            ctx.started()
            ctx.summarize(("old",), instructions="summary", max_output_tokens=100)
            ctx.summarize(("old",), instructions="summary", max_output_tokens=100)

        with self.assertRaises(ContextBudgetError):
            self.operation().run(provider)
        self.assertEqual(len(self.calls), 1)

    def test_provider_cannot_swallow_unknown_effect_then_retry_or_publish(self):
        calls = []

        def lost(*args):
            calls.append(args)
            raise CompactionOutcomeUnknown("lost acknowledgement")

        def provider(request, ctx):
            ctx.started()
            for _ in range(2):
                with suppress(CompactionOutcomeUnknown):
                    ctx.summarize(("old",), instructions="summary", max_output_tokens=100)
            return {"units": request["units"]}

        with self.assertRaises(CompactionOutcomeUnknown):
            self.operation(summarize=lost).run(provider)
        self.assertEqual(len(calls), 1)
        self.assertFalse(self.published)
        self.assertEqual(self.progress[-1].phase, CompactionPhase.OUTCOME_UNKNOWN)

    def test_unknown_provider_failure_is_content_free(self):
        with self.assertRaisesRegex(RuntimeError, "private"):
            self.operation().run(lambda *_: (_ for _ in ()).throw(RuntimeError("private")))
        self.assertEqual(self.progress[-1].reason, "provider_failed")
        self.assertNotIn("private", str(self.progress))
