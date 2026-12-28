"""Full request accounting and publication through the shared owner pipeline."""

import tempfile
import unittest
from dataclasses import replace
from importlib import import_module
from unittest.mock import Mock, patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.models.context.preparation import (
    NativeRequestBudget,
    prepare_context_request,
)
from branespace.app.services.models.context.readback import read_generation
from branespace.kernel.domain.model_context.budgets import ContextBudgetError, ModelContextFacts
from branespace.kernel.domain.model_context.compaction import (
    CompactionOutcomeUnknown,
    InitialContextProgressBusy,
)
from branespace.kernel.domain.model_context.native_request import prepared_native_model_request
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.models.context_journal import ContextProgressAdmissionBusy
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionScopeError,
)
from tests.support.substrate.home import initialized_home

from . import test_journal as journal_fixture


def fixed_join_checks_substituted_readers_and_keeps_outer_boundary(case):
    owner, request = case.context_request()
    with (
        owner.storage_provider.phase_session(
            readonly=True, expected_history=request.history
        ) as native,
        native.admitted_read() as (session, _),
    ):
        phase = session.transactions._storage_phase
        adapter = import_module(type(session).__module__)._CONTEXT_GRAPH
        case.assertTrue(adapter.current_context_program(session, request))
        with patch.object(phase, "checkpoint", wraps=phase.checkpoint) as checked:
            expected = session.context_currentness_facts(request, scope=None)
            checked.assert_not_called()
            with patch.object(session.presets, "get", wraps=session.presets.get):
                case.assertEqual(session.context_currentness_facts(request, scope=None), expected)
            case.assertEqual(checked.call_count, 2)
            checked.reset_mock()
            replacement = Mock(wraps=session.transactions)
            with patch.object(session.presets, "_transactions", replacement, create=True):
                case.assertFalse(adapter.current_context_program(session, request))
                case.assertEqual(session.context_currentness_facts(request, scope=None), expected)
                if hasattr(session.presets, "_snapshot"):
                    replacement.coherent_read.assert_called_once_with()
            case.assertEqual(checked.call_count, 2)
            case.assertTrue(adapter.current_context_program(session, request))
        # A native boundary still runs before the original owner releases any
        # result. Its mutation refusal is not replaced by the nested read check.
        with (
            patch.object(phase, "_observe", return_value=object()),
            case.assertRaises(TransactionScopeError),
        ):
            phase.finish()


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
    def setUp(self):
        self.fixture = journal_fixture.ContextJournalTests()
        self.fixture.addCleanup = self.addCleanup
        self.fixture.setUp()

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
            if observer_fails:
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

    def test_initial_journal_refusal_survives_provider_handling_and_preserves_uncertainty(self):
        for provider_error, expected_type, reason in (
            (None, InitialContextProgressBusy, "storage_busy"),
            (RuntimeError(), InitialContextProgressBusy, "storage_busy"),
            (CompactionOutcomeUnknown(), CompactionOutcomeUnknown, "outcome_unknown"),
            (
                TransactionCommittedCleanupError(),
                TransactionCommittedCleanupError,
                "outcome_unknown",
            ),
        ):
            with self.subTest(provider_error=provider_error):
                arguments, journal, _, effects, _ = self.pipeline()
                invoke, record = arguments["invoke_compactor"], journal.record_progress

                def refuse_first(value, record=record):
                    if value.phase == "measuring":
                        raise ContextProgressAdmissionBusy()
                    return record(value)

                def handle_refusal(request, context, invoke=invoke, provider_error=provider_error):
                    try:
                        return invoke(request, context)
                    except InitialContextProgressBusy as error:
                        if provider_error is not None:
                            raise provider_error from error
                        return request

                with (
                    patch.object(journal, "record_progress", side_effect=refuse_first) as recorded,
                    self.assertRaises(expected_type),
                ):
                    prepare_context_request(**(arguments | {"invoke_compactor": handle_refusal}))
                self.assertEqual(
                    [call.args[0].phase for call in recorded.call_args_list],
                    ["measuring", "outcome_unknown" if reason == "outcome_unknown" else "failed"],
                )
                self.assertEqual(journal.read_status().reason, reason)
                self.assertEqual(effects, [])
                self.assertIsNone(read_generation(journal, read_source=self.fixture.read_source))


class ContextPromptDomainTests(unittest.TestCase):
    def setUp(self):
        journal_fixture.ContextJournalTests.setUp(self)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.provider = replace(self.provider, expected_history=history)

    begin = journal_fixture.ContextJournalTests.begin
    validate = journal_fixture.ContextJournalTests.validate
    read_source = journal_fixture.ContextJournalTests.read_source

    def command(self, **changes):
        from .test_tool_retention import ToolSourceContract

        return ToolSourceContract.command(self, **changes)

    def prepare_provider(self):
        home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        selected = select_core_storage(home)
        self.addCleanup(selected.close)
        self.provider = selected.conversation_storage()
        for dependency in ("history", "catalog", "authorization"):
            self.addCleanup(self.provider.local_changes.track_prompt_dependency(dependency))

    def observations(self):
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            result = {
                kind: session.observe_prompt_reads(dependency=kind)
                for kind in ("history", "catalog", "authorization")
            }
        self.assertTrue(all(value is not None for value in result.values()))
        return result


def model_context_rejects_profile_fact_from_another_phase(self):
    from importlib import import_module

    from branespace.data_layer.common.agent_custody.context_currentness.read import (
        read_context_currentness,
    )
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError
    from tests.integration.agents.function_tools.storage.test_currentness_facts import (
        CurrentnessFactsContract,
    )

    model = CurrentnessFactsContract.request_facts(self)
    owner, request = self.context_request(model)
    provider = owner.storage_provider
    with (
        provider.phase_session(readonly=True, expected_history=request.history) as selected,
        selected.admitted_read() as (session, _),
    ):
        carried = (
            session.transactions._storage_phase,
            model.expected_profile.preset_id,
            model.expected_profile,
        )
    with (
        provider.phase_session(readonly=True, expected_history=request.history) as selected,
        selected.admitted_read() as (session, _),
    ):
        adapter = import_module(type(session).__module__)._CONTEXT_GRAPH
        with self.assertRaisesRegex(TransactionScopeError, "original read phase"):
            read_context_currentness(
                session, request, dialect=self.dialect, graph_adapter=adapter, profile_fact=carried
            )


def model_context_keeps_family_filter(self):
    from branespace.data_layer.common.agent_custody.currentness import read
    from tests.integration.agents.function_tools.storage.test_currentness_facts import (
        CurrentnessFactsContract,
    )

    request = CurrentnessFactsContract.request_facts(self)
    owner, context = self.context_request(request)
    ordinary = read.read_context_currentness

    def legacy_reader(session, *args, **kwargs):
        with patch.object(session.agent_profile_presets, "_legacy_only", True):
            return ordinary(session, *args, **kwargs)

    with patch.object(read, "read_context_currentness", legacy_reader):
        result = owner.storage_provider.function_tool_currentness_facts(
            replace(request, context=context)
        )
    self.assertEqual(result.profile, self.profile.record)
    self.assertIsNone(result.context.owner.profile)
