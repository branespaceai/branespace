"""Actual mounted routing boundary with a disposable first-party plugin and leaf."""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from threading import Event
from time import monotonic_ns
from unittest.mock import patch

from branespace.app.services.agents.routing import invocation
from branespace.app.services.governance.capabilities.invocations import diagnostics
from branespace.app.services.models.inference.bound_invocations import _bound_result

from .runtime_fixture import MODEL_ID, ROUTER_AVAILABLE, RuntimeFixture


@unittest.skipUnless(ROUTER_AVAILABLE, "Set BRANESPACE_PROFILE_ROUTER_SOURCE to the plugin source")
class MountedRoutingInvocationTests(unittest.TestCase):
    def fixture(self, **kwargs):
        fixture = RuntimeFixture(**kwargs)
        self.addCleanup(fixture.close)
        fixture.create_profile()
        return fixture

    def deferred_history(self, fixture, *, prompt_observations=None):
        from dataclasses import replace
        from hashlib import sha256

        from branespace.app.services.models.context.sources import conversation_units

        source = fixture.context_source(("First private message", "Second private message"))
        source = replace(
            source,
            context_owner=replace(source.context_owner, prompt_observations=prompt_observations),
        )
        messages = tuple(
            replace(
                message,
                text_blocks=(),
                text_metadata=(
                    len(message.text_blocks[0]),
                    len(message.text_blocks[0].encode()),
                    sha256(message.text_blocks[0].encode()).hexdigest(),
                ),
            )
            for message in source.messages
        )
        return source.context_owner, conversation_units(messages, owner=source.context_owner)

    def closed_context(self, fixture):
        from branespace.app.services.models.context.provider import BoundCompactionProvider

        owner = fixture.context_source(()).context_owner
        binding = owner.binding
        compactor = BoundCompactionProvider(
            home=fixture.home,
            roots=(fixture.root,),
            runtime=binding.runtime,
            storage_provider=fixture.storage_provider,
            caller_plugin_id=binding.plugin_id,
            command_origin="local.http",
            read_model_current=lambda request: None,
            context_owner=owner,
        )
        publication, request = compactor._context_request(owner)
        return owner, compactor, publication, request

    def test_routing_context_reads_once_per_boundary_and_observes_revocation(self):
        from branespace.app.services.agents.routing.context import read_routing_context_current
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        fixture = self.fixture()
        owner, compactor, publication, request = self.closed_context(fixture)
        provider_type = type(fixture.storage_provider)
        original, calls = provider_type.context_currentness_facts, []

        def read(provider, selected):
            calls.append(selected.acquisition_id)
            return original(provider, selected)

        with (
            patch.object(provider_type, "context_currentness_facts", read),
            patch.object(
                invocation,
                "runtime_authority_snapshot",
                side_effect=AssertionError("duplicate read"),
            ),
        ):
            for _ in range(2):
                facts = read_routing_context_current(
                    owner=owner, binding=owner.binding, request=request
                )
                self.assertTrue(
                    compactor.require_facts(facts, request=request, publication=publication)
                )
            self.assertEqual(len(calls), 2)
            fixture.revoke("classifier_model")
            with self.assertRaises(ContextBudgetError):
                read_routing_context_current(owner=owner, binding=owner.binding, request=request)
            self.assertEqual(len(calls), 3)

    def test_routing_context_rejects_foreign_selectors_and_cancelled_attempt(self):
        from dataclasses import replace

        from branespace.app.services.agents.routing.context import read_routing_context_current
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from branespace.kernel.domain.model_context.compaction import CompactionCancelled

        fixture = self.fixture()
        owner, _, _, request = self.closed_context(fixture)
        for changed in (
            replace(request, owner=replace(request.owner, generation_id="foreign-process")),
            replace(request, authority=replace(request.authority, scoped_grants=())),
        ):
            with self.subTest(request=changed), self.assertRaises(ContextBudgetError):
                read_routing_context_current(owner=owner, binding=owner.binding, request=changed)
        with fixture.storage_provider.session() as session, session.transaction() as scope:
            attempt = session.routing_attempts.get(owner.attempt_id)
            session.routing_attempts.advance(attempt, scope=scope, cancellation_requested=True)
        with self.assertRaises(CompactionCancelled):
            read_routing_context_current(owner=owner, binding=owner.binding, request=request)

    def test_routing_context_keeps_custom_binding_checks_and_runs_in_real_invocation(self):
        from branespace.app.services.agents.routing import context
        from branespace.app.services.agents.routing.inspection import RouterBinding

        fixture = self.fixture()
        owner, _, _, request = self.closed_context(fixture)
        with patch.object(
            RouterBinding, "require_session_current", side_effect=ValueError("custom guard")
        ):
            self.assertIs(
                context.read_routing_context_current(
                    owner=owner,
                    binding=owner.binding,
                    request=request,
                ),
                NotImplemented,
            )
        original, results = context.read_routing_context_current, []

        def read(**values):
            result = original(**values)
            results.append(result)
            return result

        with patch.object(context, "read_routing_context_current", read):
            result = fixture.invoke()
        self.assertEqual(result.state, "selected")
        self.assertTrue(results)
        self.assertTrue(all(value is not NotImplemented for value in results))

    def test_deferred_history_uses_one_fresh_read_per_render(self):
        import json

        from branespace.app.services.agents.routing_profiles.errors import RoutingProfileUnavailable
        from branespace.app.services.models.context.agent_layout import history_text

        fixture = self.fixture()
        owner, units = self.deferred_history(fixture)
        provider_type = type(owner.storage_provider)
        original = provider_type.phase_session
        phases = []
        with owner.storage_provider.session(readonly=True) as session:
            attempt_type = type(session.routing_attempts)
        original_get, attempt_reads = attempt_type.get, []

        def read_attempt(store, attempt_id):
            attempt_reads.append(attempt_id)
            return original_get(store, attempt_id)

        def opened(provider, **kwargs):
            phase = original(provider, **kwargs)
            phases.append(phase)
            return phase

        with (
            patch.object(provider_type, "phase_session", opened),
            patch.object(attempt_type, "get", read_attempt),
        ):
            first = history_text(units)
            self.assertEqual(len(phases), 1)
            self.assertEqual(history_text(units), first)
            self.assertEqual(len(phases), 2)
            self.assertIsNot(phases[0], phases[1])
        self.assertEqual(attempt_reads, [owner.attempt_id, owner.attempt_id])
        self.assertEqual(
            json.loads(first)["conversation_history"],
            [
                {"role": "user", "text": "First private message"},
                {"role": "user", "text": "Second private message"},
            ],
        )
        fixture.revoke("classifier_model")
        with self.assertRaises(RoutingProfileUnavailable):
            history_text(units)

    def test_routing_source_publication_batches_owner_and_preserves_revocation(self):
        from branespace.app.services.agents.routing.inspection import RouterBinding
        from branespace.app.services.agents.routing_profiles.errors import RoutingProfileUnavailable
        from branespace.app.services.models.context.journal import ContextJournal
        from branespace.app.services.models.context.sources import try_validate_message_sources

        fixture = self.fixture()
        owner, units = self.deferred_history(fixture)
        journal = ContextJournal(
            storage_provider=owner.storage_provider,
            principal=owner.principal,
            conversation_id=owner.conversation_id,
            operation_id="publication-fixture",
            actor_id=None,
        )
        sources = tuple(source for unit in units for source in unit.sources)
        with owner.storage_provider.session() as session, session.transaction() as scope:
            with patch.object(
                session.routing_attempts, "get", wraps=session.routing_attempts.get
            ) as attempts:
                self.assertTrue(
                    try_validate_message_sources(
                        journal, session, scope, sources, owner.validate_source
                    )
                )
                self.assertEqual(attempts.call_count, 1)
            with patch.object(
                RouterBinding, "require_session_current", side_effect=AssertionError("custom")
            ):
                self.assertFalse(
                    try_validate_message_sources(
                        journal, session, scope, sources, owner.validate_source
                    )
                )
        fixture.revoke("classifier_model")
        with (
            owner.storage_provider.session() as session,
            session.transaction() as scope,
            self.assertRaises(RoutingProfileUnavailable),
        ):
            try_validate_message_sources(journal, session, scope, sources, owner.validate_source)

    def test_conversation_layout_batches_history_and_denies_later_revocation(self):
        from branespace.app.services.agents.routing_profiles.errors import RoutingProfileUnavailable
        from branespace.app.services.models.context.layout import ConversationTextLayout

        fixture = self.fixture()
        owner, units = self.deferred_history(fixture)
        originals = tuple(({"type": "text", "text": "issued placeholder"},) for _ in units)
        prefix = ({"type": "text", "text": "protected instruction"},)
        suffix = ({"type": "text", "text": "current request"},)
        layout = ConversationTextLayout(
            owner, units, {"model": MODEL_ID}, originals, prefix, suffix, originals
        )
        provider_type = type(owner.storage_provider)
        original, reads = provider_type.phase_session, []

        def opened(provider, **values):
            reads.append(True)
            return original(provider, **values)

        with patch.object(provider_type, "phase_session", opened):
            first = layout.render(units)
            self.assertEqual(len(reads), 1)
            self.assertEqual(layout.render(units), first)
            self.assertEqual(len(reads), 2)
        self.assertEqual(
            [block["text"] for block in first["input"]],
            [
                "protected instruction",
                "First private message",
                "Second private message",
                "current request",
            ],
        )
        fixture.revoke("classifier_model")
        with self.assertRaises(RoutingProfileUnavailable):
            layout.render(units)

    def test_conversation_layout_rejects_changed_original_before_reading_it(self):
        from dataclasses import replace

        from branespace.app.services.models.context.layout import ConversationTextLayout
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        fixture = self.fixture()
        owner, units = self.deferred_history(fixture)
        originals = tuple(({"type": "text", "text": "placeholder"},) for _ in units)
        layout = ConversationTextLayout(owner, units, {}, originals, (), (), originals)
        calls = []
        changed = replace(units[0], text=replace(units[0].text, reader=lambda: calls.append(True)))
        with self.assertRaisesRegex(ContextBudgetError, "original context unit changed"):
            layout.render((changed, units[1]))
        self.assertEqual(calls, [])

    def test_custom_history_reader_keeps_independent_authority_boundaries(self):
        from dataclasses import replace

        from branespace.app.services.agents.routing.context import RoutingContextOwner
        from branespace.app.services.agents.routing_profiles.errors import RoutingProfileUnavailable
        from branespace.app.services.models.context.agent_layout import history_text

        fixture = self.fixture()
        _, units = self.deferred_history(fixture)
        original, calls = RoutingContextOwner.read_source, []

        def custom(owner, session, source, **kwargs):
            calls.append(session)
            return original(owner, session, source, **kwargs)

        with patch.object(RoutingContextOwner, "read_source", custom):
            history_text(units)
        self.assertEqual(len(calls), 2)
        self.assertIsNot(calls[0], calls[1])

        def supplied():
            result = units[0].text.read()
            fixture.revoke("classifier_model")
            return result

        reference = replace(units[0].text, reader=supplied)
        with self.assertRaises(RoutingProfileUnavailable):
            history_text((replace(units[0], text=reference), units[1]))

    def test_deferred_history_denies_changed_digest_and_foreign_source(self):
        from dataclasses import replace

        from branespace.app.services.models.context.agent_layout import history_text
        from branespace.kernel.domain.governance.identity import ResourceAuthorityError
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        fixture = self.fixture()
        _, units = self.deferred_history(fixture)
        _, foreign = self.deferred_history(fixture)
        for reference in (
            replace(units[0].text, digest="0" * 64),
            replace(
                units[0].text,
                reader=replace(
                    units[0].text.reader,
                    source=foreign[0].sources[0],
                ),
            ),
        ):
            with (
                self.subTest(reference=reference),
                self.assertRaises((ContextBudgetError, ResourceAuthorityError)),
            ):
                history_text((replace(units[0], text=reference), units[1]))

    def test_deferred_history_observes_cancellation_before_next_render(self):
        from branespace.app.services.models.context.agent_layout import history_text
        from branespace.kernel.domain.model_context.compaction import CompactionCancelled

        fixture = self.fixture()
        owner, units = self.deferred_history(fixture)
        history_text(units)
        with fixture.storage_provider.session() as session, session.transaction() as scope:
            attempt = session.routing_attempts.get(owner.attempt_id)
            session.routing_attempts.advance(attempt, scope=scope, cancellation_requested=True)
        with self.assertRaises(CompactionCancelled):
            history_text(units)

    def test_deferred_history_withholds_result_after_owner_substitution(self):
        from branespace.app.services.models.context.agent_layout import history_text
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        fixture = self.fixture()
        owner, units = self.deferred_history(fixture)
        with fixture.storage_provider.session(readonly=True) as session:
            content_type = type(session.structured_content)
        original, generation = content_type.read, owner.generation_id
        calls = []

        def substitute(reader, **kwargs):
            result = original(reader, **kwargs)
            calls.append(True)
            object.__setattr__(owner, "generation_id", "substituted-generation")
            return result

        try:
            with (
                patch.object(content_type, "read", substitute),
                self.assertRaisesRegex(ContextBudgetError, "owner changed"),
            ):
                history_text(units)
        finally:
            object.__setattr__(owner, "generation_id", generation)
        self.assertTrue(calls)

    def test_numerical_policy_changes_keep_consent_but_invalidate_preparation(self):
        from branespace.app.services.agents.routing_profiles.authority import compaction_record
        from branespace.app.services.extensions.management.settings.commands import (
            replace_plugin_settings,
        )
        from branespace.app.services.models.context.provider import (
            BoundCompactionProvider,
            read_compaction_selection,
        )
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        fixture = self.fixture()
        source = fixture.context_source(())
        binding = fixture.binding()
        record = compaction_record(fixture.profile, binding)
        with fixture.storage_provider.session(readonly=True) as session, session.read_snapshot():
            before = read_compaction_selection(
                session=session, runtime=binding.runtime, record=record
            )
        compactor = BoundCompactionProvider(
            home=fixture.home,
            roots=(fixture.root,),
            runtime=binding.runtime,
            storage_provider=fixture.storage_provider,
            caller_plugin_id=binding.plugin_id,
            command_origin="local.http",
            read_model_current=lambda request: (source.context_owner.require_current(), None)[1],
            context_owner=source.context_owner,
        )
        # Construction is inert; the first admitted check selects configuration.
        compactor.require_current()
        replace_plugin_settings(
            home=fixture.home,
            plugin_source_roots=(fixture.root,),
            plugin_id=record.document.compaction_provider_plugin_id,
            settings={"fallback_context_tokens": 64000},
            expected_revision=None,
            command_origin="local.cli",
            storage_provider=fixture.storage_provider,
        )
        with fixture.storage_provider.session(readonly=True) as session, session.read_snapshot():
            after = read_compaction_selection(
                session=session, runtime=binding.runtime, record=record
            )
        self.assertEqual(before.authority.digest, after.authority.digest)
        self.assertNotEqual(before.configuration_revision, after.configuration_revision)
        with self.assertRaises((ContextBudgetError, ValueError)):
            compactor.require_current()

    def test_uncertain_summary_wins_over_cancellation_without_classifier_dispatch(self):
        from branespace.app.services.models.context.summary import BoundSummaryModel
        from branespace.kernel.domain.model_context.compaction import CompactionOutcomeUnknown

        fixture = self.fixture(summary_contract=True)
        cancellation = Event()

        def uncertain(*args, **kwargs):
            cancellation.set()
            raise CompactionOutcomeUnknown("summary outcome unknown")

        with patch.object(BoundSummaryModel, "invoke", side_effect=uncertain):
            result = fixture.invoke(
                context_text_blocks=("Earlier facts. " * 6000,), cancellation=cancellation
            )
        self.assertEqual(result.state, "outcome_unknown", result)
        self.assertEqual(fixture.model_calls(), [])

    def test_router_recent_mode_omits_old_sources_without_summary_calls(self):
        fixture = RuntimeFixture()
        self.addCleanup(fixture.close)
        fixture.create_profile(context_strategy="recent", recent_context_tokens=500)
        result = fixture.invoke(
            context_text_blocks=("old private history " * 3000, "LATEST " * 100)
        )
        self.assertEqual(result.state, "selected", result)
        calls = fixture.model_calls()
        self.assertEqual(len(calls), 1)
        prompt = "\n".join(item["text"] for item in calls[0]["input"])
        self.assertNotIn("old private history", prompt)
        self.assertIn("LATEST", prompt)
        with fixture.storage_provider.session(readonly=True) as session, session.read_snapshot():
            omissions = session.events.list_events_by_type(
                event_types=("kernel.context.source.omitted",)
            )
            self.assertTrue(omissions)
            summaries = session.events.list_events_by_type(
                event_types=("kernel.context.summary.requested",)
            )
            self.assertEqual(summaries, ())

    def test_router_compaction_records_attempt_progress_and_summary_lineage(self):
        fixture = RuntimeFixture(summary_contract=True)
        self.addCleanup(fixture.close)
        fixture.create_profile()
        result = fixture.invoke(context_text_blocks=("Important earlier facts. " * 4000,))
        self.assertEqual(result.state, "selected", result)
        calls = fixture.model_calls()
        self.assertGreater(len(calls), 1)
        self.assertTrue(calls[-1]["result_schema"])
        with fixture.storage_provider.session(readonly=True) as session, session.read_snapshot():
            from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
                require_personal_scope,
            )
            from branespace.app.services.models.context.progress import routing_context_progress

            events = session.events.list_events_by_type(
                event_types=("kernel.context.operation.started",)
            )
            self.assertEqual(len(events), 1)
            self.assertIsNone(events[0].payload["turn_id"])
            attempt = session.routing_attempts.get(events[0].payload["routing_attempt_id"])
            progress = routing_context_progress(session, require_personal_scope(session), attempt)
            self.assertEqual(progress["progress"]["phase"], "completed")
            self.assertGreater(
                len(
                    session.events.list_events_by_type(
                        event_types=("kernel.context.summary.requested",)
                    )
                ),
                0,
            )

    def test_exhausted_measuring_progress_writer_reports_storage_busy_before_classifier(self):
        self.check_exhausted_progress_writer()

    def test_uncertain_context_cleanup_takes_precedence_over_progress_refusal(self):
        from branespace.kernel.domain.model_context.compaction import CompactionOutcomeUnknown
        from branespace.kernel.ports.substrate.transactions import TransactionCommittedCleanupError

        for error in (CompactionOutcomeUnknown(), TransactionCommittedCleanupError()):
            with self.subTest(error=type(error).__name__):
                self.check_exhausted_progress_writer(cleanup_error=error)

    def check_exhausted_progress_writer(self, *, cleanup_error=None):
        from concurrent.futures import ThreadPoolExecutor
        from contextvars import Context

        from branespace.app.services.governance.connection_context import ProviderInvocationContext
        from branespace.kernel.domain.model_context.compaction import CompactionPhase
        from branespace.kernel.domain.substrate.operational_failures import OBSERVED
        from branespace.kernel.ports.models.context_journal import ContextProgressAdmissionBusy

        fixture = self.fixture(summary_contract=True)
        provider_type = type(fixture.storage_provider)
        record = provider_type.record_context_progress
        refused = []
        invalidate = ProviderInvocationContext._invalidate_operation_scope

        def cleanup(context):
            is_compactor = context._compaction_context is not None
            invalidate(context)
            if is_compactor and cleanup_error is not None:
                self.assertEqual(len(refused), 1)
                raise cleanup_error

        def record_with_contention(provider, command, *, expected_history=None):
            if command.progress.phase is not CompactionPhase.MEASURING:
                return record(provider, command, expected_history=expected_history)
            pool = provider.connection_owner._owner
            ready, release = Event(), Event()

            def hold_root():
                with provider.phase_session(readonly=True, expected_history=expected_history):
                    ready.set()
                    self.assertTrue(release.wait(5))

            with (
                patch.object(pool, "_root_capacity", 1),
                patch.object(pool, "_wait_timeout", 0.01),
                ThreadPoolExecutor(max_workers=1) as workers,
            ):
                holder = workers.submit(Context().run, hold_root)
                try:
                    self.assertTrue(ready.wait(5))
                    return record(provider, command, expected_history=expected_history)
                except ContextProgressAdmissionBusy:
                    refused.append(command.progress.operation_id)
                    raise
                finally:
                    release.set()
                    holder.result(timeout=5)

        with (
            patch.object(ProviderInvocationContext, "_invalidate_operation_scope", cleanup),
            patch.object(provider_type, "record_context_progress", record_with_contention),
            self.assertNoLogs(diagnostics.__name__, level="WARNING"),
        ):
            result = fixture.invoke(context_text_blocks=("Important earlier facts. " * 4000,))

        self.assertEqual(len(refused), 1)
        expected = (
            ("failed", "routing_storage_busy")
            if cleanup_error is None
            else ("outcome_unknown", "routing_context_outcome_unknown")
        )
        self.assertEqual((result.state, result.reason_code), expected)
        self.assertIsNone(result.target_alias)
        self.assertEqual(fixture.model_calls(), [])
        self.assertEqual(fixture.model_events(), ())
        with fixture.storage_provider.session(readonly=True) as session, session.read_snapshot():
            (status,) = session.events.list_events_by_type(
                event_types=("kernel.context.operation.status",)
            )
            self.assertEqual(
                (status.payload["operation_id"], status.payload["phase"], status.payload["reason"]),
                (
                    refused[0],
                    expected[0],
                    "storage_busy" if cleanup_error is None else "outcome_unknown",
                ),
            )
            self.assertEqual(
                session.events.list_events_by_type(
                    event_types=(OBSERVED, "kernel.context.summary.requested")
                ),
                (),
            )

    def test_provider_raised_storage_signals_do_not_impersonate_host_progress_refusal(self):
        from unittest.mock import Mock

        from branespace.app.services.models.context.provider import BoundCompactionProvider
        from branespace.kernel.domain.model_context.compaction import InitialContextProgressBusy
        from branespace.kernel.domain.substrate.operational_failures import OBSERVED
        from branespace.kernel.ports.models.context_journal import ContextProgressAdmissionBusy

        fixture = self.fixture()
        dispatch = BoundCompactionProvider.invoke
        for error_type in (InitialContextProgressBusy, ContextProgressAdmissionBusy):
            with self.subTest(error=error_type.__name__):
                handler = Mock(side_effect=error_type())

                def dispatch_with_provider_error(compactor, payload, operation, handler=handler):
                    compactor.handler = replace(compactor.handler, handler=handler)
                    return dispatch(compactor, payload, operation)

                with (
                    patch.object(BoundCompactionProvider, "invoke", dispatch_with_provider_error),
                    self.assertLogs(diagnostics.__name__, level="WARNING"),
                ):
                    result = fixture.invoke()
                handler.assert_called_once()
                self.assertEqual(
                    (result.state, result.reason_code), ("failed", "routing_classifier_unavailable")
                )
        self.assertEqual(fixture.model_calls(), [])
        with fixture.storage_provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.events.list_events_by_type(event_types=(OBSERVED,))), 2)

    def test_classifier_receives_configured_memory_only_on_its_pinned_candidate(self):
        fixture = self.fixture()
        source = fixture.context_source(())
        source = replace(
            source, context_owner=replace(source.context_owner, memory_candidate_aliases=("act",))
        )
        result = fixture.invoke(context_source=source)
        self.assertEqual(result.state, "selected", result)
        (call,) = fixture.model_calls()
        data = json.loads(call["input"][-1]["text"].split("\n", 1)[1])
        labels = {item["alias"]: item["label"] for item in data["candidates"]}
        self.assertEqual(labels, {"act": "Saves and recalls memories", "answer": "Run profile"})
        self.assertTrue(
            all(set(item) == {"alias", "description", "label"} for item in data["candidates"])
        )

    def test_real_plugin_selects_exact_model_once_preserving_authorized_inputs(self):
        fixture = self.fixture()
        result = fixture.invoke()
        self.assertEqual((result.state, result.target_alias), ("selected", "act"), result)
        calls = fixture.model_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["model"]["requested_model_id"], MODEL_ID)
        prompt = "\n".join(item["text"] for item in calls[0]["input"])
        self.assertIn("Earlier authorized context.", prompt)
        self.assertIn("Complete that action, then explain the result.", prompt)
        self.assertIn('"media_type":"text/plain","size_bytes":12', prompt)
        self.assertIn("Use the explicit complete-task candidate.", prompt)
        self.assertNotIn(fixture.profile.profile_id, prompt)
        self.assertTrue(result.classifier_invocation_id)
        events = fixture.model_events()
        self.assertEqual(
            [event.event_type for event in events],
            ["kernel.model.invocation.started", "kernel.model.invocation.completed"],
        )
        for event in events:
            self.assertEqual(event.payload["invocation_id"], result.classifier_invocation_id)
            self.assertEqual(event.payload["selected_model_id"], MODEL_ID)
            self.assertFalse(event.payload["payload_persisted"])
            self.assertNotIn("Earlier authorized context.", repr(event.payload))

    def test_valid_uncertain_is_preserved_without_applying_fallback_here(self):
        fixture = self.fixture()
        fixture.configure("uncertain")
        result = fixture.invoke()
        self.assertEqual((result.state, result.target_alias), ("uncertain", None), result)
        self.assertEqual(len(fixture.model_calls()), 1)
        self.assertEqual(fixture.profile.document.fallback_alias, "answer")

    def test_configured_output_reservation_is_enforced_for_every_classifier_call(self):
        fixture = self.fixture()
        fixture.configure("selected", "answer")
        first = fixture.invoke(task_text_blocks=("Hi",), context_text_blocks=())
        self.assertEqual((first.state, first.target_alias), ("selected", "answer"))
        fixture.configure("budgeted", "act")
        followup = fixture.invoke(
            task_text_blocks=("Find tomorrow's weather and generate an image of it.",),
            context_text_blocks=("User: Hi\nAssistant: How can I help?",),
            previous_target_alias="answer",
        )
        self.assertEqual((followup.state, followup.target_alias), ("selected", "act"), followup)
        calls = fixture.model_calls()
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["generation"], {"max_output_tokens": 4096})
        self.assertEqual(calls[1]["generation"], {"max_output_tokens": 4096})
        self.assertEqual(calls[1]["result_schema"]["max_result_bytes"], 2_048)

    def test_custom_budget_reaches_provider_without_changing_decision_bound(self):
        fixture = self.fixture(router_settings={"max_output_tokens": 8_192})
        fixture.configure("budgeted", "act")
        result = fixture.invoke()
        self.assertEqual((result.state, result.target_alias), ("selected", "act"), result)
        calls = fixture.model_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["generation"], {"max_output_tokens": 8_192})
        self.assertEqual(calls[0]["result_schema"]["max_result_bytes"], 2_048)

    def test_insufficient_custom_budget_does_not_retry_with_provider_default(self):
        fixture = self.fixture(router_settings={"max_output_tokens": 256})
        fixture.configure("budgeted", "act")
        result = fixture.invoke()
        self.assertEqual(
            (result.state, result.reason_code),
            ("failed", "routing_classifier_max_output_tokens"),
            result,
        )
        self.assertIsNone(result.target_alias)
        calls = fixture.model_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["generation"], {"max_output_tokens": 256})

    def test_invalid_callback_budget_poisons_routing_before_model_egress(self):
        fixture = self.fixture(router_behavior="catch_failure")
        original = invocation._RoutingContext.invoke_bound_classifier
        for invalid in (True, False, 0, -1, 1.5, "4096", {}):
            with self.subTest(budget=invalid):

                def invalid_budget(context, prompt, invalid=invalid, **kwargs):
                    return original(
                        context, prompt, layout=kwargs["layout"], max_output_tokens=invalid
                    )

                with patch.object(
                    invocation._RoutingContext, "invoke_bound_classifier", invalid_budget
                ):
                    result = fixture.invoke()
                self.assertEqual(
                    (result.state, result.reason_code),
                    ("failed", "routing_classifier_invalid"),
                    result,
                )
                self.assertIsNone(result.target_alias)
                self.assertEqual(fixture.model_calls(), [])

    def test_real_plugin_without_classifier_is_unavailable_without_egress(self):
        fixture = self.fixture(classifier=False, optional_classifier=True)
        result = fixture.invoke()
        self.assertEqual(result.state, "failed", result)
        self.assertIsNone(result.target_alias)
        self.assertIsNone(result.classifier_invocation_id)
        self.assertEqual(fixture.model_calls(), [])

    def test_missing_authority_denies_before_any_model_egress(self):
        fixture = RuntimeFixture()
        self.addCleanup(fixture.close)
        fixture.create_profile(authorize=False)
        result = fixture.invoke()
        self.assertEqual(result.state, "failed")
        self.assertEqual(fixture.model_calls(), [])
        self.assertIsNone(result.classifier_invocation_id)

    def test_each_exact_grant_revocation_prevents_model_egress(self):
        for purpose in ("routing_disclosure", "classifier_model"):
            with self.subTest(purpose=purpose):
                fixture = self.fixture()
                fixture.revoke(purpose)
                result = fixture.invoke()
                self.assertEqual(result.state, "failed", result)
                self.assertEqual(fixture.model_calls(), [])
                self.assertIsNone(result.classifier_invocation_id)

    def test_caught_typed_child_failure_and_unknown_never_become_uncertain(self):
        fixture = self.fixture(router_behavior="catch_failure")
        for outcome, expected in (
            ("provider_failed", "failed"),
            ("outcome_unknown", "outcome_unknown"),
            ("max_output_tokens", "failed"),
            ("provider_stopped", "failed"),
            ("refused", "failed"),
        ):
            with (
                self.subTest(outcome=outcome),
                patch.object(
                    invocation,
                    "_invoke_presealed_structured_model_inference",
                    return_value=_bound_result(outcome),
                ) as child,
            ):
                result = fixture.invoke()
                self.assertEqual(
                    (result.state, result.reason_code),
                    (expected, "routing_classifier_" + outcome),
                    result,
                )
                self.assertEqual(child.call_count, 1)
                self.assertEqual(fixture.model_calls(), [])
                self.assertIsNone(result.target_alias)

    def test_caught_provider_exception_after_entry_preserves_unknown_outcome(self):
        fixture = self.fixture(router_behavior="catch_failure")
        fixture.configure("failed")
        result = fixture.invoke()
        self.assertEqual(result.state, "outcome_unknown", result)
        self.assertIsNone(result.target_alias)
        self.assertEqual(len(fixture.model_calls()), 1)
        self.assertNotIn("private", repr(result))

    def test_authority_revoked_after_real_model_result_blocks_release(self):
        fixture = self.fixture()
        original = invocation._invoke_presealed_structured_model_inference

        def revoke_after_result(**kwargs):
            result = original(**kwargs)
            self.assertEqual(result.invocation_state, "succeeded")
            fixture.revoke("classifier_model")
            return result

        with patch.object(
            invocation,
            "_invoke_presealed_structured_model_inference",
            side_effect=revoke_after_result,
        ):
            result = fixture.invoke()
        self.assertEqual(result.state, "failed", result)
        self.assertIsNone(result.target_alias)
        self.assertEqual(len(fixture.model_calls()), 1)

    def test_combined_dispatch_checks_fresh_revocation_before_provider_entry(self):
        from branespace.app.services.models.context.preparation import PreparedContextRequest

        fixture = self.fixture()
        original, checks = PreparedContextRequest.require_dispatch, []

        def revoked(request, **options):
            checks.append(True)
            if len(checks) == 1:
                fixture.revoke("classifier_model")
            return original(request, **options)

        with patch.object(PreparedContextRequest, "require_dispatch", revoked):
            result = fixture.invoke()
        self.assertTrue(checks)
        self.assertNotEqual(result.state, "selected")
        self.assertIsNone(result.target_alias)
        self.assertEqual(fixture.model_calls(), [])

    def test_caught_second_callback_poison_preserves_single_model_attempt(self):
        fixture = self.fixture(router_behavior="double")
        result = fixture.invoke()
        self.assertEqual(
            (result.state, result.reason_code),
            ("failed", "routing_classifier_already_used"),
            result,
        )
        self.assertEqual(len(fixture.model_calls()), 1)

    def test_caught_invalid_prompt_poison_cannot_produce_model_egress(self):
        fixture = self.fixture(router_behavior="invalid_prompt")
        result = fixture.invoke()
        self.assertEqual(
            (result.state, result.reason_code), ("failed", "routing_classifier_invalid"), result
        )
        self.assertEqual(fixture.model_calls(), [])

    def test_malformed_model_and_invented_alias_are_unavailable_not_fallback(self):
        fixture = self.fixture()
        for mode, alias in (("malformed", "act"), ("selected", "invented")):
            with self.subTest(mode=mode):
                fixture.configure(mode, alias)
                before = len(fixture.model_calls())
                result = fixture.invoke()
                self.assertEqual(result.state, "failed", result)
                self.assertIsNone(result.target_alias)
                self.assertEqual(len(fixture.model_calls()), before + 1)

    def test_retained_callback_is_revoked_after_success(self):
        fixture = self.fixture()
        captured = []
        original = invocation._RoutingContext.__init__

        def capture(context, **kwargs):
            original(context, **kwargs)
            captured.append(context)

        with patch.object(invocation._RoutingContext, "__init__", capture):
            result = fixture.invoke()
        self.assertEqual(result.state, "selected", result)
        self.assertEqual(len(captured), 1)
        with self.assertRaises(RuntimeError):
            captured[0].invoke_bound_classifier("Retained attempt")
        with self.assertRaises(RuntimeError):
            _ = captured[0].plugin_settings
        self.assertEqual(len(fixture.model_calls()), 1)
        self.assertIsNone(captured[0].request)
        self.assertIsNone(captured[0].vault)

    def test_prompt_graph_owner_closes_after_success_cancellation_failure_and_denial(self):
        from branespace.app.services.agents.routing import layout

        fixture = self.fixture()
        captured, original = [], invocation._RoutingContext.__init__

        def capture(context, **kwargs):
            original(context, **kwargs)
            captured.append(context)

        cancelled = Event()
        cancelled.set()
        with patch.object(invocation._RoutingContext, "__init__", capture):
            with patch.object(layout, "history_text", wraps=layout.history_text) as history:
                selected = fixture.invoke()
            self.assertEqual(selected.state, "selected", selected)
            refreshes = [call.kwargs["refresh"] for call in history.call_args_list]
            self.assertIn(False, refreshes[:-1])
            self.assertIs(refreshes[-1], True)
            self.assertEqual(fixture.invoke(cancellation=cancelled).state, "cancelled")
            self.assertEqual(fixture.invoke(deadline_ns=monotonic_ns() - 1).state, "failed")
            fixture.configure("malformed", "act")
            self.assertEqual(fixture.invoke().state, "failed")
            with patch.object(
                invocation._RoutingContext, "require_current", side_effect=ValueError
            ):
                self.assertEqual(fixture.invoke().state, "failed")
        self.assertEqual(len(captured), 5)
        for context in captured:
            self.assertIsNotNone(context._graph_observations)
            self.assertTrue(context._graph_observations._closed)
            self.assertFalse(context._graph_observations._prompt_answers)
            self.assertIsNone(context.context_source)

    def test_routing_graph_reuse_keeps_current_classifier_permission(self):
        from branespace.app.services.agents.routing_profiles.errors import RoutingProfileUnavailable
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.models.context.agent_layout import history_text
        from branespace.data_layer.common.agent_custody.context_currentness import (
            sources as graph_read,
        )

        fixture = self.fixture()
        observed = self.enterContext(
            PreparationObservations(
                provider=fixture.storage_provider,
                history=fixture.binding().runtime._publication_metadata.history,
                require_local=lambda: None,
            )
        )
        _, units = self.deferred_history(fixture, prompt_observations=observed)
        with patch.object(graph_read, "_read", wraps=graph_read._read) as graphs:
            first = history_text(units)
            self.assertEqual(history_text(units), first)
            self.assertEqual(graphs.call_count, 1)
            fixture.revoke("classifier_model")
            with self.assertRaises(RoutingProfileUnavailable):
                history_text(units)

    def test_pre_cancelled_and_expired_attempts_have_no_model_egress(self):
        fixture = self.fixture()
        cancelled = Event()
        cancelled.set()
        result = fixture.invoke(cancellation=cancelled)
        self.assertEqual(result.state, "cancelled", result)
        result = fixture.invoke(deadline_ns=monotonic_ns() - 1)
        self.assertIn(result.state, ("failed", "outcome_unknown"))
        self.assertEqual(fixture.model_calls(), [])
