"""Full request accounting and publication through the shared owner pipeline."""

import tempfile
import unittest
from dataclasses import replace
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.models.context.journal import _journal_transaction
from branespace.app.services.models.context.preparation import (
    NativeRequestBudget,
    prepare_context_request,
)
from branespace.app.services.models.context.readback import read_generation
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.common.agent_custody.context_journal import begin, publication_graph
from branespace.kernel.domain.model_context.budgets import ContextBudgetError, ModelContextFacts
from branespace.kernel.domain.model_context.compaction import (
    CompactionOutcomeUnknown,
    CompactionProgress,
    ContextTextReference,
    ContextUnit,
    InitialContextProgressBusy,
    SummaryDerivation,
)
from branespace.kernel.domain.model_context.native_request import prepared_native_model_request
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.models.context_journal import ContextProgressAdmissionBusy
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionScopeError,
)
from tests.support.models import context_begin

from . import test_journal as journal_fixture


def _catalog_probe(case, provider):
    """Retain actual connection rows to expose a falsely preserved command."""
    from branespace.app.services.agents.tools.preparation.observations import (
        PreparationObservations,
    )

    with provider.session() as session, session.transaction():
        session.connections.create(
            connection_id="conn_" + "a" * 32,
            display_name="1",
            connection_type_id="fixture.prompt",
            declaring_plugin_id="fixture.prompt",
            connection_type_digest="sha256:" + "a" * 64,
            settings={},
            secret_refs={},
        )
    with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (_, history):
        observed = case.enterContext(
            PreparationObservations(provider=provider, history=history, require_local=lambda: None)
        )

    def read():
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            return tuple(
                observed.read_in_session(
                    session,
                    kind,
                    lambda: int(
                        session._connection.execute(
                            "SELECT display_name FROM connections"
                        ).fetchone()[0]
                    ),
                    dependency=kind,
                )
                for kind in ("catalog", "authorization")
            )

    return read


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

    def test_model_input_is_rendered_again_and_changed_bytes_never_reach_the_provider(self):
        arguments, journal, measurement, _, _ = self.pipeline()
        render, measured, actual = arguments["render"], [], []

        def measure(units):
            measured.append(tuple(units))
            return render(units)

        def changed(units):
            actual.append(tuple(units))
            value = render(units)
            return value | {"input": [{"type": "text", "text": "changed after measurement"}]}

        with (
            patch.object(journal, "publish", wraps=journal.publish) as publish,
            patch.object(measurement, "prepare", wraps=measurement.prepare) as prepare,
        ):
            with self.assertRaisesRegex(ContextBudgetError, "model input changed"):
                prepare_context_request(
                    **(arguments | {"measurement_render": measure, "render": changed})
                )
            publish.assert_called_once()
            self.assertTrue(prepare.called)
            self.assertTrue(
                all(
                    call.args[0]["input"] != [{"type": "text", "text": "changed after measurement"}]
                    for call in prepare.call_args_list
                )
            )
        self.assertEqual(len(actual), 1)
        self.assertEqual(measured[-1], actual[0])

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
        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())) / "home")
        initialize_selected_core(home)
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

    def assert_domains_preserved(self, action):
        before = self.observations()
        result = action()
        after = self.observations()
        self.assertEqual(after["catalog"], before["catalog"])
        self.assertEqual(after["authorization"], before["authorization"])
        self.assertNotEqual(after["history"], before["history"])
        return result

    def test_context_begin_preserves_catalog_and_authorization(self):
        self.assert_domains_preserved(
            lambda: self.provider.begin_context_operation(context_begin.command(self))
        )

    def test_context_wakes_change_listeners_and_omits_an_unrelated_agent_work_read(self):
        changes = self.provider.local_changes
        commits, work = [], []
        self.addCleanup(changes.subscribe(lambda: commits.append(True)))
        self.addCleanup(changes.subscribe_agent_work(lambda: work.append(True)))
        self.provider.begin_context_operation(context_begin.command(self))
        self.assertEqual(commits, [True])
        self.assertEqual(work, [])
        original = begin._write

        def substituted(*args, **options):
            return original(*args, **options)

        with patch.object(begin, "_write", substituted):
            self.provider.begin_context_operation(context_begin.command(self))
        self.assertEqual(commits, [True, True])
        # The native entry and exit also verify that the work queue stayed empty.
        self.assertEqual(work, [])
        # Without either the original command or a work witness, wake the listener.
        with (
            patch.object(begin, "_write", substituted),
            patch.object(type(changes), "observing_agent_work", False),
        ):
            self.provider.begin_context_operation(context_begin.command(self))
        self.assertEqual(commits, [True, True, True])
        self.assertEqual(work, [True])

    def test_context_progress_preserves_catalog_and_authorization(self):
        journal = self.begin()
        self.assert_domains_preserved(
            lambda: journal.record_progress(
                CompactionProgress(
                    journal.operation_id, "compacting", input_tokens=100, count_kind="measured"
                )
            )
        )

    def test_context_publication_preserves_catalog_and_authorization(self):
        journal = self.begin()
        self.assert_domains_preserved(
            lambda: journal.publish(
                (self.original,),
                (),
                self.measurement,
                budget=self.budget,
                validate_source=self.validate,
                require_authority=lambda session, **_: session.require_coherent_read(),
            )
        )

    def test_summary_publication_preserves_catalog_and_authorization(self):
        journal = self.begin()
        summary = ContextUnit("summary", "Original facts.", "summary", (self.source,), True, False)
        self.assert_domains_preserved(
            lambda: journal.publish(
                (summary,),
                (SummaryDerivation(summary, (self.original,)),),
                self.measurement,
                budget=self.budget,
                validate_source=self.validate,
                require_authority=lambda session, **_: session.require_coherent_read(),
            )
        )

    def test_tool_source_publication_preserves_catalog_and_authorization(self):
        def publish():
            with _journal_transaction(self.provider, admitted=True) as (session, scope):
                return session.apply_context_tool_sources(self.command(), scope=scope)

        self.assert_domains_preserved(publish)

    def test_failed_projection_invalidates_all_domains_and_rolls_back(self):
        before, original = self.observations(), publication_graph.write_links

        def broken(phase, dialect, links):
            original(phase, dialect, links)
            raise RuntimeError("synthetic projection failure")

        with (
            patch.object(publication_graph, "write_links", broken),
            self.assertRaises(RuntimeError),
            _journal_transaction(self.provider, admitted=True) as (session, scope),
        ):
            session.apply_context_tool_sources(self.command(), scope=scope)
        after = self.observations()
        self.assertTrue(all(after[kind] != before[kind] for kind in before))

    def test_mutation_before_fixed_begin_is_not_acknowledged(self):
        before, original = self.observations(), begin.apply_context_begin

        def changed(session, *args, **kwargs):
            session.events.append(
                event_type="fixture.unowned", source="fixture", actor_id=None, payload={}
            )
            return original(session, *args, **kwargs)

        with (
            patch.object(begin, "apply_context_begin", changed),
            self.assertRaises(TransactionScopeError),
        ):
            self.provider.begin_context_operation(context_begin.command(self))
        after = self.observations()
        self.assertTrue(all(after[kind] != before[kind] for kind in before))

    def test_substituted_context_write_executes_but_cannot_retain_connection_facts(self):
        read, original = _catalog_probe(self, self.provider), begin._write
        self.assertEqual(read(), (1, 1))

        def write(phase, *args, **kwargs):
            result = original(phase, *args, **kwargs)
            phase.session._connection.execute("UPDATE connections SET display_name='0'")
            return result

        with patch.object(begin, "_write", write):
            result = self.provider.begin_context_operation(context_begin.command(self))
        self.assertIsNotNone(result)
        self.assertEqual(read(), (0, 0))

    def test_substituted_graph_fragment_cannot_retain_connection_facts(self):
        read, original = _catalog_probe(self, self.provider), publication_graph._insert
        self.assertEqual(read(), (1, 1))

        def insert(phase, *args, **kwargs):
            result = original(phase, *args, **kwargs)
            phase.session._connection.execute("UPDATE connections SET display_name='0'")
            return result

        with (
            patch.object(publication_graph, "_insert", insert),
            _journal_transaction(self.provider, admitted=True) as (session, scope),
        ):
            result = session.apply_context_tool_sources(self.command(), scope=scope)
        self.assertTrue(result)
        self.assertEqual(read(), (0, 0))

    def test_substituted_content_fragment_cannot_retain_connection_facts(self):
        read = _catalog_probe(self, self.provider)
        self.assertEqual(read(), (1, 1))
        with self.provider.session(readonly=True) as session:
            content = type(session.structured_content)
        original = content.publish

        def publish(store, *args, **kwargs):
            result = original(store, *args, **kwargs)
            store._connection.execute("UPDATE connections SET display_name='0'")
            return result

        with (
            patch.object(content, "publish", publish),
            _journal_transaction(self.provider, admitted=True) as (session, scope),
        ):
            result = session.apply_context_tool_sources(self.command(), scope=scope)
        self.assertTrue(result)
        self.assertEqual(read(), (0, 0))


def model_context_reuses_only_its_same_cut_agent_profile(self):
    from tests.integration.agents.function_tools.storage.test_currentness_facts import (
        CurrentnessFactsContract,
    )
    from tests.integration.extensions.authorization.costs.portable_driver_calls import (
        PortableDriverCalls,
    )

    request = CurrentnessFactsContract.request_facts(self)
    owner, context = self.context_request(request)
    meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
    with meter.enabled(), meter.measure("joint_profile"):
        facts = owner.storage_provider.function_tool_currentness_facts(
            replace(request, context=context)
        )
    self.assertEqual(facts.profile, self.profile.record)
    self.assertEqual(facts.context.owner.profile, facts.profile)
    report = meter.report()
    self.assertTrue(report["valid"])
    repeated = [
        call
        for call in report["calls"]
        if call["method"] == "execute"
        and not call["fixture"]
        and not call["driver_internal"]
        and any(
            "currentness/profiles.py:" in site and site.endswith(":_read") for site in call["sites"]
        )
    ]
    self.assertEqual(repeated, [])


def model_context_keeps_supplied_agent_profile_reader(self):
    from tests.integration.agents.function_tools.storage.test_currentness_facts import (
        CurrentnessFactsContract,
    )

    request = CurrentnessFactsContract.request_facts(self)
    owner, context = self.context_request(request)
    with owner.storage_provider.session(readonly=True) as session:
        reader = type(session.agent_profile_presets)
    with (
        patch.object(reader, "get", side_effect=ValueError("supplied profile reader")) as supplied,
        self.assertRaisesRegex(ValueError, "supplied profile reader"),
    ):
        owner.storage_provider.function_tool_currentness_facts(replace(request, context=context))
    supplied.assert_called_once_with(context.owner.claimed.selection.preset_id)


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
