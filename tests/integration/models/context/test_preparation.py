"""Full request accounting and publication through the shared owner pipeline."""

import unittest
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch

from branespace.app.services.models.context.preparation import (
    NativeRequestBudget,
    prepare_context_request,
)
from branespace.app.services.models.context.readback import read_generation
from branespace.kernel.domain.model_context.budgets import ContextBudgetError, ModelContextFacts
from branespace.kernel.domain.model_context.compaction import ContextTextReference
from branespace.kernel.domain.model_context.native_request import prepared_native_model_request
from branespace.kernel.domain.substrate.json_values import to_json_compatible

from . import test_journal as journal_fixture


class MeasurementFixture:
    def __init__(self, target, facts, counter):
        self.target, self.facts, self.counter = target, facts, counter
        self.plans, self.allocations = [], []
        self.active = True

    def prepare(self, payload, *, requested_context_tokens=None):
        if not self.active:
            raise ContextBudgetError("authority changed")
        facts = self.facts
        if facts.requires_runtime_allocation and requested_context_tokens is not None:
            facts = replace(facts, runtime_context_tokens=requested_context_tokens, revision="pin")
        self.allocations.append(requested_context_tokens)
        native = {"native_input": to_json_compatible(payload)}
        value = prepared_native_model_request(
            core_request=payload,
            native_request=native,
            facts=facts,
            input_tokens=self.counter(payload),
            kind="measured",
            method="fixture-native-count",
        )
        if not self.active:
            raise ContextBudgetError("authority changed")
        self.plans.append(value)
        return value

    def require_dispatch(self, value):
        if not self.active:
            raise ContextBudgetError("authority changed")
        self.require_prepared_identity(value)

    def require_prepared_identity(self, value):
        if not self.plans or value is not self.plans[-1]:
            raise ContextBudgetError("prepared request identity changed")


class ContextPreparationTests(unittest.TestCase):
    def test_returned_preparation_is_data_and_dispatch_rechecks_authority(self):
        arguments, journal, measurement, _, _ = self.pipeline()
        publish, published_plan_counts = journal.publish, []

        def revoke_after_publication(*args, **kwargs):
            result = publish(*args, **kwargs)
            published_plan_counts.append(len(measurement.plans))
            measurement.active = False
            return result

        with patch.object(journal, "publish", revoke_after_publication):
            result = prepare_context_request(**arguments)
        self.assertEqual(published_plan_counts, [len(measurement.plans)])
        self.assertTrue(result.require_identity())
        with self.assertRaisesRegex(ContextBudgetError, "authority changed"):
            result.require_dispatch()
        with self.assertRaises(ContextBudgetError):
            replace(result, payload={"input": "substituted"}).require_identity()

    def setUp(self):
        self.fixture = journal_fixture.ContextJournalTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def pipeline(self, *, fail_summary=False, observer_fails=False):
        fixture = self.fixture
        from branespace.kernel.domain.model_context.budgets import ContextBudgetPolicy

        policy = ContextBudgetPolicy(
            "settings",
            100,
            10,
            0,
            70,
            preparation_source_bytes=1_048_576,
            output_reserve_percent=50,
        )
        facts = ModelContextFacts("facts", 100)
        model = MeasurementFixture(
            fixture.target,
            facts,
            lambda payload: 60 + sum(len(block["text"]) for block in payload["input"]),
        )
        summary = MeasurementFixture(fixture.target, facts, lambda payload: 20)

        def render(units):
            return {
                "input": [{"type": "text", "text": unit.materialized_text} for unit in units],
                "instructions": "Protected instructions",
                "tool_definitions": [{"name": "protected_tool", "schema": {"type": "object"}}],
                "generation": {},
            }

        def summary_request(units, instructions, output):
            return {
                "input": [{"text": unit.materialized_text} for unit in units],
                "instructions": instructions,
            }

        journal = fixture.begin()
        effects, progress = [], []

        def invoke_summary(payload, plan, require_current, selected):
            require_current(plan)
            plan.require_core_request(payload)
            effects.append(payload)
            self.assertEqual(selected, (fixture.original,))
            if fail_summary:
                raise ContextBudgetError("summary failed")
            return "Facts."

        def invoke_compactor(request, context):
            configured = context.configure_policy(policy)
            self.assertEqual(request["units"], configured["units"])
            self.assertGreater(context.measure(request["units"]), configured["input_limit_tokens"])
            context.started()
            result = context.summarize(
                request["units"], instructions="Summarize facts only.", max_output_tokens=10
            )
            return {"units": [result]}

        def observe(value):
            progress.append(value.phase.value)
            if observer_fails and value.phase.value == "completed":
                raise RuntimeError("observer disconnected")

        arguments = dict(
            units=(fixture.original,),
            render=render,
            model_budget=NativeRequestBudget(model, render(())),
            summary_budget=NativeRequestBudget(summary, summary_request((), "Summary", 10)),
            summary_request=summary_request,
            invoke_summary=invoke_summary,
            invoke_compactor=invoke_compactor,
            journal=journal,
            plugin_settings={},
            require_current=lambda: True,
            validate_source=fixture.validate,
            require_authority=lambda session, **_: session.require_coherent_read(),
            progress_sink=observe,
        )
        return arguments, journal, model, effects, progress

    def test_full_request_is_measured_and_generation_survives_reopening(self):
        arguments, journal, model, effects, progress = self.pipeline(observer_fails=True)
        result = prepare_context_request(**arguments)
        self.assertEqual(result.payload["instructions"], "Protected instructions")
        self.assertEqual(result.payload["tool_definitions"][0]["name"], "protected_tool")
        self.assertEqual(result.payload["generation"]["max_output_tokens"], 10)
        self.assertEqual(result.proof.measurement.input_tokens, 66)
        self.assertEqual(len(effects), 1)
        self.assertEqual(progress, ["measuring", "compacting", "completed"])
        self.assertEqual(journal.read_status().phase, "completed")
        self.assertEqual(
            read_generation(journal, read_source=self.fixture.read_source)[1], result.units
        )
        result.require_dispatch()
        model.active = False
        prepared_count = len(model.plans)
        _, cached, _ = arguments["model_budget"].prepare(result.payload)
        self.assertIs(cached, result.native_request)
        self.assertEqual(len(model.plans), prepared_count)
        with self.assertRaises(ContextBudgetError):
            result.require_dispatch()

    def test_summary_failure_does_not_publish_or_repeat_effect(self):
        arguments, journal, _, effects, _ = self.pipeline(fail_summary=True)
        with self.assertRaises(ContextBudgetError):
            prepare_context_request(**arguments)
        self.assertEqual(len(effects), 1)
        self.assertEqual(journal.read_status().phase, "failed")
        self.assertIsNone(read_generation(journal, read_source=self.fixture.read_source))

    def test_fitting_request_never_constructs_or_measures_a_summary_child(self):
        from unittest.mock import Mock

        from branespace.kernel.domain.model_context.budgets import ContextBudgetPolicy

        arguments, _, model, _, _ = self.pipeline()
        model.counter = lambda payload: 20
        factory = Mock(side_effect=AssertionError("unexpected summary preparation"))

        def compact(request, context):
            context.configure_policy(
                ContextBudgetPolicy(
                    "settings",
                    100,
                    10,
                    0,
                    70,
                    preparation_source_bytes=1_048_576,
                    output_reserve_percent=50,
                )
            )
            return request

        arguments.update(
            summary_budget=None,
            invoke_summary=None,
            summary_factory=factory,
            invoke_compactor=compact,
        )
        self.assertTrue(prepare_context_request(**arguments).require_dispatch())
        factory.assert_not_called()

    def test_large_deferred_sources_split_before_candidate_materialization(self):
        from branespace.kernel.domain.model_context.budgets import ContextBudgetPolicy

        arguments, journal, _, _, _ = self.pipeline()
        text = self.fixture.original.text
        reads = []

        def load():
            reads.append(True)
            return text

        deferred = replace(
            self.fixture.original,
            text=ContextTextReference(
                len(text), len(text.encode()), sha256(text.encode()).hexdigest(), load
            ),
        )
        arguments["units"] = (deferred,)
        arguments["invoke_summary"] = lambda *args: "F."

        def read_span(session, span):
            original = self.fixture.source
            self.assertEqual(
                (span.source_id, span.source_revision),
                (original.source_id, original.source_revision),
            )
            self.assertLessEqual(span.end, original.end)
            return self.fixture.read_source(session, original)[span.start : span.end]

        arguments["validate_source"] = lambda session, scope, span: read_span(session, span)

        def compact(request, context):
            context.configure_policy(
                ContextBudgetPolicy(
                    "small-memory",
                    100,
                    10,
                    0,
                    70,
                    preparation_source_bytes=25,
                    output_reserve_percent=50,
                )
            )
            handles = tuple(request["units"])
            self.assertIsNone(context.measure(handles))
            self.assertFalse(
                context.summary_fits(handles, instructions="Summarize.", max_output_tokens=10)
            )
            self.assertEqual(reads, [], "oversized candidates must not load source bodies")
            context.started()
            result, pending = [], list(handles)
            while pending:
                handle = pending.pop(0)
                if not context.summary_fits(
                    (handle,), instructions="Summarize.", max_output_tokens=10
                ):
                    pending[:0] = context.split(handle)
                else:
                    result.append(
                        context.summarize(
                            (handle,), instructions="Summarize.", max_output_tokens=10
                        )
                    )
            return {"units": result}

        arguments["invoke_compactor"] = compact
        result = prepare_context_request(**arguments)
        self.assertTrue(reads)
        self.assertEqual(journal.read_status().phase, "completed")
        self.assertEqual(read_generation(journal, read_source=read_span)[1], result.units)
        result.require_dispatch()

    def test_unknown_runtime_allocation_is_explicit_and_bounded_by_architecture(self):
        from branespace.kernel.domain.model_context.budgets import (
            ContextBudgetPolicy,
            resolve_context_budget,
        )

        facts = ModelContextFacts("unloaded", 8192, requires_runtime_allocation=True)
        measurement = MeasurementFixture(self.fixture.target, facts, lambda _: 20)
        owner = NativeRequestBudget(measurement, {"input": "text"})
        policy = ContextBudgetPolicy(
            "settings",
            32000,
            1024,
            15,
            70,
            preparation_source_bytes=1_048_576,
            output_reserve_percent=50,
        )
        budget = resolve_context_budget(owner.target, owner.facts, policy)
        owner.configure(policy, budget)
        payload, plan, resolved = owner.prepare({"input": "text"})
        self.assertEqual(measurement.allocations[-1], 8192)
        self.assertEqual(resolved.source, "module_fallback")
        self.assertEqual(payload["generation"]["max_output_tokens"], 1024)
        self.assertEqual(plan.facts.runtime_context_tokens, 8192)
