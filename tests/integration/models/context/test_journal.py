import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from branespace.app.services.models.context.journal import ContextJournal, _brane, _link, _registry
from branespace.app.services.models.context.readback import read_generation
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.kernel.domain.governance.identity import (
    PRINCIPAL_BRANE_TYPE,
    PRIVATE_SPACE_BRANE_TYPE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.domain.model_context.budgets import (
    ContextBudgetPolicy,
    ModelContextFacts,
    ModelContextTarget,
    resolve_context_budget,
)
from branespace.kernel.domain.model_context.compaction import (
    CompactionProgress,
    ContextSourceSpan,
    ContextUnit,
    SummaryDerivation,
)
from branespace.kernel.domain.model_context.persistence import CONTEXT_INPUT_RECORDED
from branespace.kernel.domain.model_context.preparation import ModelRequestMeasurement
from branespace.kernel.domain.substrate.objects import ObjectNotFoundError
from branespace.kernel.domain.substrate.storage import CoreStoreIdentity
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.support.models import context_begin, context_progress, context_publication

from . import cache_candidates


class ContextJournalTests(unittest.TestCase):
    def test_answer_window_finds_publication_by_its_full_context_digest(self):
        from branespace.data_layer.agent_custody.context_journal.answer import _answer_part
        from branespace.data_layer.agent_custody.currentness.parents import _read
        from branespace.data_layer.agent_custody.turns.graph import _Native
        from branespace.kernel.domain.model_context.persistence import CONTEXT_GENERATION_PUBLISHED

        journal, _ = self._publish_summary()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            (publication,) = session.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,),
                operation_id=journal.operation_id,
            )
            self.assertRegex(publication.payload["parent_operation_id"], r"^sha256:[0-9a-f]{64}$")
            dialect = type(session.events).__module__.split(".")[2]
            native = _Native(dialect)
            definitions, *_ = _answer_part(native, str(uuid4()), self.conversation)
            lifecycle = (
                f"generation_lifecycles AS (SELECT id FROM {native.table('events')} "
                f"WHERE id={native.bind('published')})"
            )
            ancestry = [
                cte
                for cte in definitions
                if cte.startswith(("answer_publication AS", "record_window AS"))
            ]
            rows = _read(
                session._connection,
                "WITH " + ",".join([lifecycle, *ancestry]) + " SELECT id FROM record_window",
                {
                    "published": publication.id,
                    "publication_kind": publication.event_type,
                },
                dialect=dialect,
                bound=2,
            )
            self.assertEqual([row["id"] for row in rows], [publication.id])

    def test_generation_delta_digest_is_verified_from_native_records(self):
        context_publication.reject_corrupt_generation(self, {"digest": "sha256:" + "0" * 64})

    def test_generation_delta_requires_its_exact_parent(self):
        context_publication.reject_corrupt_generation(self, {"parent_event_id": str(uuid4())})

    def test_generation_delta_cannot_remove_an_unknown_unit(self):
        context_publication.reject_corrupt_generation(self, {"removed": ["unknown-unit"]})

    def test_summary_candidates_preserve_membership_and_bound_plain_growth(self):
        cache_candidates.summary_membership_and_growth(self)

    def test_summary_candidates_skip_plain_generations(self):
        cache_candidates.summary_selector_preserves_absence(self)

    def test_publication_chained_summaries_use_prepared_graph(self):
        context_publication.chained_summaries_use_prepared_graph(self)

    def test_unit_batches_preserve_lineage_and_atomic_failure(self):
        context_publication.unit_batches_preserve_lineage_and_atomic_failure(self)

    def test_publication_source_mutation_aborts_entire_writer(self):
        context_publication.source_mutation_aborts_publication(self)

    def test_publication_rejects_changed_caller_metadata(self):
        context_publication.caller_metadata_mutation_is_rejected(self)

    def test_publication_rejects_changed_callback_input(self):
        context_publication.callback_input_mutation_is_rejected(self)

    def test_publication_authority_belongs_to_its_writer(self):
        context_publication.publication_authority_belongs_to_its_writer(self)

    def test_publication_requires_original_one_use_acquisition(self):
        context_publication.original_acquisition_is_required(self)

    def test_publication_caught_projection_failure_cannot_commit(self):
        context_publication.caught_projection_failure_cannot_commit(self)

    def test_begin_preserves_canonical_graph_without_intermediate_reads(self):
        context_begin.canonical_graph_without_intermediate_reads(self)

    def test_context_event_sets_keep_native_order_and_rollback_across_chunks(self):
        context_begin.bounded_event_groups_rollback(self)

    def test_begin_preserves_ownership_and_original_history(self):
        context_begin.ownership_and_history(self)

    def test_begin_projection_failure_aborts_complete_graph(self):
        context_begin.failures_abort_complete_graph(self)

    def test_begin_rejects_acquisition_mutation(self):
        context_begin.acquisition_mutation_is_rejected(self)

    def test_begin_cleanup_preserves_committed_outcome(self):
        context_begin.cleanup_retains_committed_outcome(self)

    def test_begin_rejects_caller_values_before_native_entry(self):
        context_begin.caller_values_precede_native_entry(self)

    def test_progress_set_keeps_foreign_status_rejection(self):
        context_progress.fixed_set_keeps_foreign_status_rejection(self)

    def test_progress_set_overflow_keeps_unbounded_status_validation(self):
        context_progress.fixed_set_overflow_keeps_unbounded_status_validation(self)

    def test_progress_set_has_one_read_for_ownership_and_status(self):
        context_progress.fixed_set_statement_budget(self)

    def test_progress_set_rejects_competing_context_relation(self):
        context_progress.fixed_set_rejects_changed_relation(self)

    def test_progress_set_preserves_supplied_ownership_reader(self):
        context_progress.fixed_set_supplied_ownership_reader_is_not_bypassed(self)

    def test_progress_preserves_original_history_pin(self):
        context_progress.history_pin_is_not_rebased(self)

    def test_progress_uses_one_fixed_owner_and_preserves_transitions(self):
        context_progress.fixed_owner_and_transitions(self)

    def test_progress_preserves_private_ownership_and_conversation_binding(self):
        context_progress.ownership_and_binding(self)

    def test_progress_append_failure_rolls_back(self):
        context_progress.append_failure_rolls_back(self)

    def test_progress_acquisition_mutation_rolls_back(self):
        context_progress.acquisition_mutation_rolls_back(self)

    def test_progress_cleanup_preserves_committed_outcome(self):
        context_progress.cleanup_preserves_committed_outcome(self)

    def test_progress_rejects_caller_values_before_native_entry(self):
        context_progress.caller_values_rejected_before_native_entry(self)

    def test_completion_uses_committed_progress_without_reopening_storage(self):
        from contextlib import contextmanager
        from unittest.mock import patch

        from branespace.app.services.models.context.preparation import prepare_context_request
        from tests.integration.models.context.test_preparation import ContextPreparationTests

        pipeline = ContextPreparationTests()
        pipeline.fixture = self
        arguments, journal, _, _, progress = pipeline.pipeline()
        original_session, publish = type(self.provider).session, journal.publish
        original_phase = type(self.provider).phase_session
        publications = []

        def published(*args, **kwargs):
            result = publish(*args, **kwargs)
            publications.append(result)
            return result

        def no_reopen(factory):
            @contextmanager
            def checked(provider, **options):
                if publications:
                    raise AssertionError("completion opened storage after publication")
                with factory(provider, **options) as session:
                    yield session

            return checked

        with (
            patch.object(journal, "publish", published),
            patch.object(type(self.provider), "session", no_reopen(original_session)),
            patch.object(type(self.provider), "phase_session", no_reopen(original_phase)),
        ):
            prepared = prepare_context_request(**arguments)
        self.assertEqual(progress, ["measuring", "compacting", "completed"])
        self.assertEqual(len(publications), 1)
        self.assertEqual(prepared.generation_id, publications[0].generation_id)
        self.assertEqual(journal.read_status(), publications[0].completion)

    def test_publication_cleanup_failure_preserves_committed_terminal_fact(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.kernel.domain.model_context.persistence import CONTEXT_GENERATION_PUBLISHED
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        for mode in ("raised", "unconfirmed"):
            with self.subTest(mode=mode):
                journal = self.begin()
                original = type(self.provider).phase_session

                @contextmanager
                def failed_cleanup(provider, *, _original=original, _mode=mode, **options):
                    with _original(provider, **options) as owner:
                        yield owner
                    if _mode == "raised":
                        raise RuntimeError("fixture failed after native commit and cleanup")
                    owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

                with (
                    patch.object(type(self.provider), "phase_session", failed_cleanup),
                    self.assertRaises(TransactionOutcomeUnknownError),
                ):
                    journal.publish(
                        (self.original,),
                        (),
                        self.measurement,
                        budget=self.budget,
                        validate_source=self.validate,
                        require_authority=lambda session, **_: None,
                    )
                self.assertEqual(journal.read_status().phase, "completed")
                with self.provider.session(readonly=True) as session, session.read_snapshot():
                    self.assertEqual(
                        len(
                            session.events.list_events_by_type(
                                event_types=(CONTEXT_GENERATION_PUBLISHED,),
                                operation_id=journal.operation_id,
                            )
                        ),
                        1,
                    )

    def test_admitted_context_reads_reject_foreign_private_owner(self):
        from dataclasses import replace

        journal, summary = self._publish_summary()
        self.assertEqual(read_generation(journal, read_source=self.read_source)[1], (summary,))
        journal.principal = replace(self.principal, principal_id=str(uuid4()))
        called = []

        def read(session, source):
            called.append(source)
            return self.read_source(session, source)

        with self.assertRaises(ResourceAuthorityError):
            read_generation(journal, read_source=read)
        self.assertEqual(called, [])

    def test_admitted_context_reads_keep_previously_selected_storage_identity(self):
        from dataclasses import replace

        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        journal, _ = self._publish_summary()
        foreign = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "b" * 64)
        pin = (
            dict(expected_identity=foreign)
            if hasattr(journal.provider, "expected_identity")
            else dict(expected_store_id=foreign.store_id)
        )
        journal.provider = replace(journal.provider, **pin)
        called = []

        def read(session, source):
            called.append(source)
            return self.read_source(session, source)

        with self.assertRaises(CoreStorageUnavailable):
            read_generation(journal, read_source=read)
        self.assertEqual(called, [])

    def test_admitted_context_reads_withhold_false_physical_cleanup(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.data_layer.transactions.phase import DeferredStorageSession
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        journal, _ = self._publish_summary()
        captured = []
        original_read = DeferredStorageSession.admitted_read
        original_phase = type(self.provider).phase_session

        @contextmanager
        def observed(owner):
            with original_read(owner) as pair:
                captured.append(pair[0])
                yield pair

        @contextmanager
        def unconfirmed(provider, **options):
            with original_phase(provider, **options) as owner:
                yield owner
            # Fault only after the actual native provider completed physical exit.
            receipt = getattr(captured[-1], "_fact_cleanup_receipt", None)
            if receipt is not None:
                self.assertTrue(receipt.confirmed)
            captured[-1]._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        with (
            patch.object(DeferredStorageSession, "admitted_read", observed),
            patch.object(type(self.provider), "phase_session", unconfirmed),
        ):
            for read in (
                lambda: read_generation(journal, read_source=self.read_source),
                self._reusable_summary,
            ):
                with self.subTest(read=read.__name__), self.assertRaises(ContextBudgetError):
                    read()
        self.assertEqual(len(captured), 2)

    def batched_graph_reads(self):
        from contextlib import ExitStack
        from unittest.mock import patch

        from branespace.app.services.models.context import readback

        stack = ExitStack()
        links = stack.enter_context(patch.object(readback, "_link_rows", wraps=readback._link_rows))
        events = stack.enter_context(
            patch.object(readback, "_event_rows", wraps=readback._event_rows)
        )
        stack.callback(lambda: self.assertGreater(links.call_count, 0))
        stack.callback(lambda: self.assertGreater(events.call_count, 0))
        return stack

    def test_batched_readback_preserves_lineage_and_publication_rollback(self):
        with self.batched_graph_reads():
            self.test_publish_and_read_after_reopening_preserves_source_and_summary_lineage()
            self.test_failed_publication_has_no_visible_generation()

    def test_batched_readback_keeps_fresh_evidence_after_source_callback(self):
        from branespace.app.services.models.context.readback import _read_generation_in_session
        from branespace.kernel.domain.model_context.persistence import (
            CONVERSATION_CONTEXT_OPERATION,
        )

        with self.batched_graph_reads():
            journal, summary = self._publish_summary()
            called = []
            with (
                self.assertRaises(ResourceAuthorityError),
                self.provider.session() as session,
                session.transaction() as scope,
            ):

                def change_after_read(active, source):
                    value = self.read_source(active, source)
                    called.append(True)
                    _link(
                        active,
                        scope,
                        CONVERSATION_CONTEXT_OPERATION,
                        None,
                        ("wrong-role", "brane", self.conversation),
                        ("operation", "brane", journal.operation_id),
                    )
                    return value

                _read_generation_in_session(journal, session, read_source=change_after_read)
            self.assertEqual(called, [True])
            self.assertEqual(read_generation(journal, read_source=self.read_source)[1], (summary,))

    def test_typed_ownership_preserves_private_type_guard_without_repeated_graph_reads(self):
        from branespace.app.services.models.context.journal import (
            _require_owned,
            _require_owned_typed,
        )
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        # Compare equivalent admitted reads. SQL Server's first observation
        # also fetches the immutable store-identity event; the next borrower
        # may retain that raw fact under the same current witness.
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            _require_owned(session, self.conversation, self.principal, "core.conversation")
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with (
            self.provider.session(readonly=True) as session,
            session.read_snapshot(),
            meter.enabled(),
            meter.measure("ordinary"),
        ):
            _require_owned(session, self.conversation, self.principal, "core.conversation")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            with meter.enabled(), meter.measure("typed"):
                _require_owned_typed(
                    session, self.conversation, self.principal, "core.conversation"
                )
            with self.assertRaises(ResourceAuthorityError):
                _require_owned_typed(session, self.conversation, self.principal, "core.message")
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(
            report["windows"]["ordinary"]["product"]["execute"],
            report["windows"]["typed"]["product"]["execute"],
        )

    def prepare_provider(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = ensure_home(Path(directory.name) / "context")
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        SQLiteCoreStorageBootstrap(database_path(home)).initialize(identity)
        self.provider = SQLiteConversationStorageProvider(
            database_path(home), expected_identity=identity
        )

    def setUp(self):
        self.prepare_provider()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            registry = _registry(session)
            principal = registry.create_brane_in_current_transaction(
                scope=scope, brane_type=PRINCIPAL_BRANE_TYPE, actor_id=None
            )
            space = registry.create_brane_in_current_transaction(
                scope=scope, brane_type=PRIVATE_SPACE_BRANE_TYPE, actor_id=None
            )
            _link(
                session,
                scope,
                PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                None,
                ("owner", "brane", principal.id),
                ("space", "brane", space.id),
            )
            self.principal = PrincipalScope(principal.id, space.id)
            self.conversation = _brane(session, scope, self.principal, "core.conversation", None)
            self.message = _brane(session, scope, self.principal, "core.message", None)
        self.text = "Original source text remains canonical."
        self.source = ContextSourceSpan(
            self.message, sha256(self.text.encode()).hexdigest(), 0, len(self.text)
        )
        self.original = ContextUnit("original", self.text, "user", (self.source,), True, True)
        self.target = ModelContextTarget("model.provider", "connection", "model-x", "release")
        self.budget = resolve_context_budget(
            self.target,
            ModelContextFacts("facts", 32000),
            ContextBudgetPolicy(
                "settings",
                32000,
                4000,
                10,
                70,
                preparation_source_bytes=1_048_576,
                output_reserve_percent=50,
            ),
        )
        self.measurement = ModelRequestMeasurement("a" * 64, 30, "measured", "fixture")

    def begin(self):
        journal = ContextJournal.begin(
            storage_provider=self.provider,
            principal=self.principal,
            conversation_id=self.conversation,
            actor_id="compaction.provider",
            require_authority=lambda session, **_: session.require_coherent_read(),
            model_target=self.target,
            compaction_provider_id="compaction.provider",
            profile_revision="profile-r1",
            turn_id="turn-1",
            process_generation="process-1",
        )
        journal.record_progress(
            CompactionProgress(
                journal.operation_id, "measuring", input_tokens=100, count_kind="measured"
            )
        )
        return journal

    def validate(self, session, scope, source):
        session.require_participants(scope)
        self.assertEqual(source, self.source)

    def read_source(self, session, source):
        session.require_coherent_read()
        self.assertEqual(source, self.source)
        return self.text

    def test_publish_and_read_after_reopening_preserves_source_and_summary_lineage(self):
        journal = self.begin()
        summary = ContextUnit(
            "summary-one", "Original facts.", "summary", (self.source,), True, False
        )
        publication = journal.publish(
            (summary,),
            (SummaryDerivation(summary, (self.original,)),),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: session.require_coherent_read(),
        )
        generation, summaries = publication.generation_id, publication.summaries
        reopened = ContextJournal(
            storage_provider=self.provider,
            principal=self.principal,
            conversation_id=self.conversation,
            operation_id=journal.operation_id,
            actor_id="reader",
        )
        self.assertEqual(reopened.read_status(), publication.completion)
        self.assertEqual(publication.completion.phase, "completed")
        self.assertEqual(
            read_generation(reopened, read_source=self.read_source),
            (generation, (summary,), summaries),
        )
        second = self.begin()
        reduced = ContextUnit("summary-two", "Facts.", "summary", (self.source,), True, False)
        second.publish(
            (reduced,),
            (SummaryDerivation(reduced, (summary,)),),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: session.require_coherent_read(),
            summary_sources=summaries,
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            inputs = session.events.list_events_by_type(
                event_types=(CONTEXT_INPUT_RECORDED,), operation_id=second.operation_id
            )
            self.assertEqual(len(inputs), 1)
            self.assertEqual(inputs[0].payload["parent_summary_id"], summaries["summary-one"])
            self.assertIsNone(inputs[0].payload["source"])
            self.assertIsNotNone(session.branes.get_brane(self.message))

    def test_failed_publication_has_no_visible_generation(self):
        journal = self.begin()
        summary = ContextUnit("summary", "Summary.", "summary", (self.source,), True, False)
        calls = 0

        def reject_after_summary(session, scope, source):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ValueError("source changed")
            self.validate(session, scope, source)

        with self.assertRaises(ValueError):
            journal.publish(
                (summary,),
                (SummaryDerivation(summary, (self.original,)),),
                self.measurement,
                budget=self.budget,
                validate_source=reject_after_summary,
                require_authority=lambda session, **_: session.require_coherent_read(),
            )
        self.assertIsNone(read_generation(journal, read_source=self.read_source))
        self.assertEqual(journal.read_status().phase, "measuring")

    def test_summary_cache_skips_raw_bodies_and_keeps_inherited_summaries(self):
        from unittest.mock import Mock

        raw = self.begin()
        raw.publish(
            (self.original,),
            (),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: None,
        )
        read = Mock(side_effect=self.read_source)
        self.assertIsNone(read_generation(raw, read_source=read, summaries_only=True))
        read.assert_not_called()
        first = self.begin()
        summary = ContextUnit("summary", "Facts.", "summary", (self.source,), True, False)
        publication = first.publish(
            (summary,),
            (SummaryDerivation(summary, (self.original,)),),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: None,
        )
        summaries = publication.summaries
        inherited = self.begin()
        inherited.publish(
            (summary,),
            (),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: None,
            summary_sources=summaries,
        )
        self.assertEqual(
            read_generation(inherited, read_source=read, summaries_only=True)[1], (summary,)
        )
        read.assert_called()

    def test_reusable_generation_keeps_source_reads_in_one_selected_snapshot(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.app.services.models.context import readback
        from branespace.app.services.models.context.cache import reusable_context

        journal = self.begin()
        summary = ContextUnit("summary", "Facts.", "summary", (self.source,), True, False)
        journal.publish(
            (summary,),
            (SummaryDerivation(summary, (self.original,)),),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: None,
        )
        sessions, sources = [], []

        def require_owner(session):
            session.require_coherent_read()
            sessions.append(session)

        def read_source(session, source):
            self.assertIs(session, sessions[0])
            sources.append(source)
            return self.read_source(session, source)

        owner = SimpleNamespace(
            storage_provider=self.provider,
            principal=self.principal,
            conversation_id=self.conversation,
            require_current=lambda: None,
            require_in_session=require_owner,
            read_source=read_source,
        )
        with (
            patch.object(readback, "_summary_text", wraps=readback._summary_text) as summary_reads,
        ):
            units, summaries = reusable_context(
                owner,
                (self.original,),
                target=self.target,
                compactor=SimpleNamespace(
                    provider_id="compaction.provider",
                    configuration_revision=None,
                    require_in_session=lambda session, **_: owner.require_in_session(session),
                ),
                profile_revision="profile-r1",
            )
        self.assertEqual(units, (summary,))
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sources, [self.source])
        self.assertIn(summary.handle, summaries)
        self.assertEqual(summary_reads.call_count, 1)
        self.assertIs(summary_reads.call_args.args[0], sessions[0])

    def _reusable_summary(self):
        from types import SimpleNamespace

        from branespace.app.services.models.context.cache import reusable_context

        owner = SimpleNamespace(
            storage_provider=self.provider,
            principal=self.principal,
            conversation_id=self.conversation,
            require_current=lambda: None,
            require_in_session=lambda session: session.require_coherent_read(),
            read_source=self.read_source,
        )
        return reusable_context(
            owner,
            (self.original,),
            target=self.target,
            compactor=SimpleNamespace(
                provider_id="compaction.provider",
                configuration_revision=None,
                require_in_session=lambda session, **_: owner.require_in_session(session),
            ),
            profile_revision="profile-r1",
        )

    def _publish_summary(self):
        journal = self.begin()
        summary = ContextUnit("summary", "Facts.", "summary", (self.source,), True, False)
        journal.publish(
            (summary,),
            (SummaryDerivation(summary, (self.original,)),),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: None,
        )
        return journal, summary

    def test_candidate_lookup_excludes_unrelated_corrupt_graph_but_rejects_matching_graph(self):

        from branespace.kernel.domain.model_context.persistence import (
            CONVERSATION_CONTEXT_OPERATION,
        )

        selected, summary = self._publish_summary()
        other = ContextJournal.begin(
            storage_provider=self.provider,
            principal=self.principal,
            conversation_id=self.conversation,
            actor_id="fixture",
            require_authority=lambda session, **_: session.require_coherent_read(),
            model_target=self.target,
            compaction_provider_id="other.compactor",
            profile_revision="profile-r1",
            turn_id="other",
            process_generation="process",
        )
        with self.provider.session() as session, session.transaction() as scope:
            _link(
                session,
                scope,
                CONVERSATION_CONTEXT_OPERATION,
                None,
                ("wrong-role", "brane", self.conversation),
                ("operation", "brane", other.operation_id),
            )
        self.assertEqual(self._reusable_summary()[0], (summary,))
        with self.provider.session() as session, session.transaction() as scope:
            _link(
                session,
                scope,
                CONVERSATION_CONTEXT_OPERATION,
                None,
                ("wrong-role", "brane", self.conversation),
                ("operation", "brane", selected.operation_id),
            )
        with self.assertRaises(ResourceAuthorityError):
            self._reusable_summary()

    def test_matching_wrong_source_is_returned_and_rejected(self):
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_STARTED

        selected, _ = self._publish_summary()
        with self.provider.session() as session, session.transaction():
            original = session.events.list_events_by_type(
                event_types=(CONTEXT_OPERATION_STARTED,),
                operation_id=selected.operation_id,
            )[0]
            session.events.append(
                event_type=CONTEXT_OPERATION_STARTED,
                actor_id="fixture",
                source="other.source",
                payload=dict(original.payload) | {"operation_id": str(uuid4())},
            )
        with self.assertRaises(ContextBudgetError):
            self._reusable_summary()

    def test_matching_candidate_missing_nullable_field_is_not_filtered_out(self):
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_STARTED

        selected, _ = self._publish_summary()
        with self.provider.session() as session, session.transaction():
            original = session.events.list_events_by_type(
                event_types=(CONTEXT_OPERATION_STARTED,),
                operation_id=selected.operation_id,
            )[0]
            payload = dict(original.payload) | {"operation_id": str(uuid4())}
            del payload["compaction_revision"]
            malformed = session.events.append(
                event_type=CONTEXT_OPERATION_STARTED,
                actor_id="fixture",
                source=original.source,
                payload=payload,
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            candidates = session.conversations.read_context_operation_candidates(
                conversation_id=self.conversation,
                model_target=self.target,
                compaction_provider_id="compaction.provider",
                compaction_revision=None,
                profile_revision="profile-r1",
                limit=1,
            )
            self.assertEqual(candidates, (malformed,))
        with self.assertRaises(ContextBudgetError):
            self._reusable_summary()

    def test_duplicate_start_with_other_binding_cannot_hide_outside_candidate_page(self):
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_STARTED

        selected, _ = self._publish_summary()
        with self.provider.session() as session, session.transaction():
            original = session.events.list_events_by_type(
                event_types=(CONTEXT_OPERATION_STARTED,),
                operation_id=selected.operation_id,
            )[0]
            session.events.append(
                event_type=CONTEXT_OPERATION_STARTED,
                actor_id="fixture",
                source=original.source,
                payload=dict(original.payload) | {"profile_revision": "other-profile"},
            )
        with self.assertRaises(ContextBudgetError):
            self._reusable_summary()

    def test_context_candidate_cursor_and_exact_nullable_bindings(self):
        from dataclasses import replace

        first, second = self.begin(), self.begin()
        values = dict(
            conversation_id=self.conversation,
            model_target=self.target,
            compaction_provider_id="compaction.provider",
            compaction_revision=None,
            profile_revision="profile-r1",
            limit=1,
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            read = session.conversations.read_context_operation_candidates
            page = read(**values)
            self.assertEqual(
                [event.payload["operation_id"] for event in page], [second.operation_id]
            )
            older = read(**values, before_sequence=page[0].sequence)
            self.assertEqual(
                [event.payload["operation_id"] for event in older], [first.operation_id]
            )
            self.assertEqual(read(**(values | {"compaction_revision": "different"})), ())
            self.assertEqual(
                read(**(values | {"model_target": replace(self.target, connection_id=None)})), ()
            )
            for invalid in (0, True, -1, 2**63):
                with self.subTest(cursor=invalid), self.assertRaises(ValueError):
                    read(**values, before_sequence=invalid)
            for invalid in (0, True, 101):
                with self.subTest(limit=invalid), self.assertRaises(ValueError):
                    read(**(values | {"limit": invalid}))

    def test_candidate_coordinates_preserve_long_unicode_and_null_values(self):
        from dataclasses import asdict, replace

        from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_STARTED

        selected = self.begin()
        long_value = "fixture-" + "雪🧭" * 2200 + "-end"
        target = replace(
            self.target,
            provider_id=long_value + "provider",
            connection_id=long_value + "connection",
            model_id=long_value + "model",
            revision=long_value + "revision",
        )
        values = dict(
            conversation_id=self.conversation,
            model_target=target,
            compaction_provider_id=long_value + "compactor",
            compaction_revision=long_value + "configuration",
            profile_revision=long_value + "profile",
        )
        with self.provider.session() as session, session.transaction():
            original = session.events.list_events_by_type(
                event_types=(CONTEXT_OPERATION_STARTED,),
                operation_id=selected.operation_id,
            )[0]
            records = []
            for nullable in (False, True):
                payload = dict(original.payload) | {
                    "operation_id": str(uuid4()),
                    "model_target": asdict(
                        replace(target, connection_id=None) if nullable else target
                    ),
                    "compaction_provider_id": values["compaction_provider_id"],
                    "compaction_revision": None if nullable else values["compaction_revision"],
                    "profile_revision": values["profile_revision"],
                }
                records.append(
                    session.events.append(
                        event_type=CONTEXT_OPERATION_STARTED,
                        source=original.source,
                        actor_id="fixture",
                        payload=payload,
                    )
                )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            read = session.conversations.read_context_operation_candidates
            self.assertEqual(read(**values), (records[0],))
            self.assertEqual(
                read(
                    **(
                        values
                        | {
                            "model_target": replace(target, connection_id=None),
                            "compaction_revision": None,
                        }
                    )
                ),
                (records[1],),
            )
            self.assertEqual(
                read(**(values | {"profile_revision": long_value + "profile-other"})), ()
            )
            self.assertEqual(
                read(**(values | {"model_target": replace(target, model_id=long_value + "other")})),
                (),
            )

    def test_candidate_paging_keeps_older_compatible_coverage(self):
        from unittest.mock import patch

        _, selected = self._publish_summary()
        newer = self.begin()
        with self.provider.session() as session, session.transaction() as scope:
            other_message = _brane(session, scope, self.principal, "core.message", None)
        other_source = ContextSourceSpan(
            other_message, self.source.source_revision, 0, len(self.text)
        )
        original = ContextUnit("other", self.text, "user", (other_source,), True, True)
        summary = ContextUnit(
            "other-summary", "Other facts.", "summary", (other_source,), True, False
        )
        newer.publish(
            (summary,),
            (SummaryDerivation(summary, (original,)),),
            self.measurement,
            budget=self.budget,
            validate_source=lambda session, scope, _: session.require_participants(scope),
            require_authority=lambda session, **_: None,
        )
        with self.provider.session(readonly=True) as session:
            metadata_type = type(session.conversations)
        read = metadata_type.read_context_operation_candidates
        cursors = []

        def page(store, **values):
            cursors.append(values.get("before_sequence"))
            return read(store, **(values | {"limit": 1}))

        def source(session, span):
            session.require_coherent_read()
            self.assertIn(span, (self.source, other_source))
            return self.text

        with (
            patch.object(metadata_type, "read_context_operation_candidates", page),
            patch.object(self, "read_source", source),
        ):
            self.assertEqual(self._reusable_summary()[0], (selected,))
        self.assertEqual(len(cursors), 2)
        self.assertIsNone(cursors[0])
        self.assertGreater(cursors[1], 0)

    def test_other_private_scope_cannot_read_status(self):
        journal = self.begin()
        journal.principal = PrincipalScope(
            self.principal.private_space_id, self.principal.principal_id
        )
        with self.assertRaises(ResourceAuthorityError):
            journal.read_status()

    def test_conversation_deletion_purges_derived_body_in_same_transaction(self):
        from branespace.app.services.models.context.lifecycle import remove_conversation_context

        journal = self.begin()
        summary = ContextUnit("summary", "Summary.", "summary", (self.source,), True, False)
        journal.publish(
            (summary,),
            (SummaryDerivation(summary, (self.original,)),),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: session.require_coherent_read(),
        )
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            remove_conversation_context(
                session,
                scope=scope,
                principal=self.principal,
                conversation_id=self.conversation,
            )
            raise RuntimeError("rollback")
        self.assertIsNotNone(read_generation(journal, read_source=self.read_source))
        with self.provider.session() as session, session.transaction() as scope:
            remove_conversation_context(
                session,
                scope=scope,
                principal=self.principal,
                conversation_id=self.conversation,
            )
        with self.assertRaises((ConversationStorageError, ObjectNotFoundError)):
            read_generation(journal, read_source=self.read_source)

    def test_both_profile_families_persist_and_replace_exact_compaction_binding(self):
        from dataclasses import replace

        from branespace.kernel.domain.agents.presets.composition_presets import (
            AgentRunCompositionPresetDocument,
            new_preset_id,
            new_preset_revision,
        )
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SequentialAgentRunCompositionPresetDocument,
        )

        fields = dict(
            display_name="Context fixture",
            agent_provider_id="agent.provider",
            agent_provider_plugin_id="agent.plugin",
            model_provider_id="model.provider",
            model_provider_plugin_id="model.plugin",
            model_id="model-x",
            compaction_provider_id="compaction.provider",
            compaction_provider_plugin_id="compaction.plugin",
        )
        basic = AgentRunCompositionPresetDocument(**fields)
        agent = SequentialAgentRunCompositionPresetDocument(
            **fields,
            memory_mode="disabled",
            memory_plugin_id=None,
            memory_recall_provider_id=None,
            memory_observe_provider_id=None,
            memory_scope_id=None,
            computer_resource_reference=str(uuid4()),
        )
        with self.provider.session() as session, session.transaction():
            for store, document in ((session.presets, basic), (session.sequential_presets, agent)):
                identity = new_preset_id()
                created = store.create(
                    preset_id=identity,
                    document=document,
                    revision=new_preset_revision(),
                    timestamp="2026-10-25T10:00:00.000Z",
                )
                self.assertEqual(created.document, document)
                changed = replace(
                    document,
                    compaction_provider_id="replacement.provider",
                    compaction_provider_plugin_id="replacement.plugin",
                )
                updated = store.replace(
                    preset_id=identity,
                    document=changed,
                    revision=new_preset_revision(),
                    timestamp="2026-10-25T10:01:00.000Z",
                )
                self.assertEqual(updated.document, changed)

    def test_router_and_captured_model_keep_exact_context_policy_after_reopen(self):
        from dataclasses import replace

        from branespace.kernel.domain.agents.presets.composition_presets import (
            AgentRunCompositionPresetDocument,
            new_preset_id,
        )
        from branespace.kernel.services.composition_presets.agent_run import (
            AgentRunCompositionPresetService,
        )
        from tests.integration.agents.routing.test_selected_storage import (
            RoutingStorageContract,
            document,
        )

        with self.provider.session() as session:
            profile = (
                AgentRunCompositionPresetService(
                    presets=session.presets,
                    events=session.events,
                    transactions=session.transactions,
                )
                .create(
                    preset_id=new_preset_id(),
                    document=AgentRunCompositionPresetDocument(
                        "Captured context Profile",
                        "test.agent",
                        "test.agent.plugin",
                        "test.model",
                        "test.model.plugin",
                        "test-model",
                        compaction_provider_id="test.compactor",
                        compaction_provider_plugin_id="test.compactor.plugin",
                    ),
                    timestamp="2026-10-25T10:00:00.000Z",
                    command_origin="local.cli",
                    actor_id=None,
                )
                .record
            )
            with session.transaction():
                session.managed_input_content.capture_profile(profile.preset_id, profile.revision)
        self._routing_candidate = (profile.preset_id, profile.revision)
        value = replace(
            document(),
            compaction_provider_id="test.compactor",
            compaction_provider_plugin_id="test.compactor.plugin",
            context_strategy="recent",
            recent_context_tokens=12345,
            preparation_timeout_seconds=240,
        )
        with self.provider.session() as session:
            result = RoutingStorageContract.mutate(self, value=value, session=session)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            captured = session.managed_input_content.profile_reference(
                profile.preset_id, profile.revision
            )
            self.assertEqual(captured, profile)
            stored = session.routing_profiles.get(result.record.profile_id)
            self.assertEqual(stored, result.record)
            self.assertEqual(stored.document.recent_context_tokens, 12345)
            self.assertEqual(stored.document.context_strategy, "recent")
            self.assertEqual(stored.document.preparation_timeout_seconds, 240)


class SQLiteContextLookupWorkTests(unittest.TestCase):
    prepare_provider = ContextJournalTests.prepare_provider
    setUp = ContextJournalTests.setUp
    begin = ContextJournalTests.begin
    validate = ContextJournalTests.validate
    read_source = ContextJournalTests.read_source
    _publish_summary = ContextJournalTests._publish_summary
    _reusable_summary = ContextJournalTests._reusable_summary

    def test_nonmatching_operation_growth_keeps_lookup_reads_and_work_bounded(self):
        cache_candidates.lookup_work_stays_bounded(self)


if __name__ == "__main__":
    unittest.main()
