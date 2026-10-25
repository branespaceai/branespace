import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from branespace.app.services.models.context.journal import ContextJournal, _brane, _link, _registry
from branespace.app.services.models.context.readback import read_generation
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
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


class ContextJournalTests(unittest.TestCase):
    def prepare_provider(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = ensure_home(Path(directory.name) / "context")
        SQLiteCoreStorageBootstrap(database_path(home)).initialize(
            CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        )
        self.provider = SQLiteConversationStorageProvider(database_path(home))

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
            require_current=lambda: None,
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
        generation, summaries = journal.publish(
            (summary,),
            (SummaryDerivation(summary, (self.original,)),),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: session.require_coherent_read(),
        )
        reopened = ContextJournal(
            storage_provider=self.provider,
            principal=self.principal,
            conversation_id=self.conversation,
            operation_id=journal.operation_id,
            actor_id="reader",
            require_current=lambda: None,
        )
        self.assertEqual(reopened.read_status().phase, "completed")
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
        _, summaries = first.publish(
            (summary,),
            (SummaryDerivation(summary, (self.original,)),),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: None,
        )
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


if __name__ == "__main__":
    unittest.main()
