"""Message reads, publication and release from a retained source observation."""

import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from tests.support.models.context_publication import (
    assert_conversation_sources_return_claim_graph_and_exact_bytes_in_one_acquisition,
)


class MessageSourceContract:
    def local_message_sources(self):
        from branespace.app.services.agents.conversations.messages.message_graph import (
            prepare_text_blocks_content,
            record_message_graph_in_current_transaction,
        )
        from branespace.app.services.models.context.journal import ContextJournal
        from branespace.app.services.models.context.sources import ConversationContextOwner
        from branespace.bootstrap.home.paths import ensure_home
        from branespace.kernel.domain.agents.presets.composition_presets import (
            AgentRunCompositionPresetDocument,
            new_preset_id,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
            AgentSessionTurnSelection,
        )
        from branespace.kernel.domain.model_context.compaction import ContextSourceSpan
        from branespace.kernel.services.composition_presets.agent_run import (
            AgentRunCompositionPresetService,
        )
        from tests.integration.agents.runs.sequential.storage.turn_binding_fixture import (
            create_turn,
        )

        provider = self.selected_provider()
        fields = dict(
            agent_provider_id="agent.provider",
            agent_provider_plugin_id="agent.plugin",
            model_provider_id="model.provider",
            model_provider_plugin_id="model.plugin",
            model_id="model-x",
        )
        document = AgentRunCompositionPresetDocument(display_name="Context source proof", **fields)
        with provider.session() as session:
            record = (
                AgentRunCompositionPresetService(
                    presets=session.presets,
                    events=session.events,
                    transactions=session,
                )
                .create(
                    preset_id=new_preset_id(),
                    document=document,
                    timestamp="2026-10-25T10:00:00.000Z",
                    command_origin="local.cli",
                    actor_id="local.node.operator",
                )
                .record
            )
        home = ensure_home(Path(self.enterContext(TemporaryDirectory())) / "home")
        fixture = SimpleNamespace(provider=provider, home=home)
        selection = AgentSessionTurnSelection(
            record.preset_id, record.revision, document.display_name, **fields
        )
        turn = create_turn(
            fixture,
            selection,
            AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
            ("first source",),
        )
        content = prepare_text_blocks_content(("second source",))
        with provider.session() as session, session.transaction() as scope:
            registry = session.brane_commands
            message = record_message_graph_in_current_transaction(
                registry=registry,
                scope=scope,
                conversation_id=turn.conversation_id,
                content=content,
                content_store=session.structured_content,
                actor_id="local.node.operator",
            )
        owner = ConversationContextOwner(
            provider, fixture.principal, turn, turn.claimed_generation_id, profile_record=record
        )
        journal = ContextJournal(
            storage_provider=provider,
            principal=fixture.principal,
            conversation_id=turn.conversation_id,
            operation_id=str(uuid4()),
            actor_id="local.node.operator",
        )
        return (
            owner,
            journal,
            (
                ContextSourceSpan(
                    turn.submitted_message_id, turn.submitted_content_object_id, 0, 12
                ),
                ContextSourceSpan(message.message_id, content.object_id.value, 0, 13),
            ),
        )

    def test_message_source_loop_reuses_only_the_exact_common_owner(self):
        from branespace.app.services.models.context.sources import try_validate_message_sources

        owner, journal, sources = self.local_message_sources()
        with journal.provider.session() as session, session.transaction() as scope:
            with (
                patch.object(
                    session, "observe_core_writer_reads", wraps=session.observe_core_writer_reads
                ) as observations,
                patch.object(
                    session.personal_turns, "get", wraps=session.personal_turns.get
                ) as turns,
            ):
                self.assertTrue(
                    try_validate_message_sources(
                        journal, session, scope, sources, owner.validate_source
                    )
                )
            self.assertEqual(observations.call_count, 2)
            self.assertEqual(turns.call_count, 1)
            # The existing public scalar validator still performs both halves.
            for source in sources:
                owner.validate_source(session, scope, source)

    def test_conversation_sources_return_claim_graph_and_exact_bytes_in_one_acquisition(self):
        assert_conversation_sources_return_claim_graph_and_exact_bytes_in_one_acquisition(
            self, root=Path(__file__).resolve().parents[4]
        )

    def test_history_render_uses_one_owned_snapshot_and_confirms_cleanup(self):
        import json
        from contextlib import contextmanager
        from hashlib import sha256

        from branespace.app.services.models.context import readback
        from branespace.app.services.models.context.agent_layout import history_text
        from branespace.app.services.models.context.sources import conversation_units
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        owner, _, sources = self.local_message_sources()
        texts = ("first source", "second source")
        messages = tuple(
            SimpleNamespace(
                message_id=source.source_id,
                content_object_id=source.source_revision,
                text_blocks=(),
                role="user",
                text_metadata=(len(text), len(text.encode()), sha256(text.encode()).hexdigest()),
            )
            for source, text in zip(sources, texts, strict=True)
        )
        units = conversation_units(messages, owner=owner)
        original, sessions = readback._context_read_session, []

        @contextmanager
        def observed(provider):
            with original(provider) as session:
                sessions.append(session)
                yield session

        with patch.object(readback, "_context_read_session", observed):
            rendered = history_text(units)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(
            tuple(item["text"] for item in json.loads(rendered)["conversation_history"]), texts
        )

        @contextmanager
        def unconfirmed(provider):
            with original(provider) as session:
                yield session
            raise ContextBudgetError("context read cleanup is unconfirmed")

        with (
            patch.object(readback, "_context_read_session", unconfirmed),
            self.assertRaisesRegex(ContextBudgetError, "cleanup is unconfirmed"),
        ):
            history_text(units)

    def test_message_source_loop_denies_substitution_and_keeps_unknown_fallback(self):
        from branespace.app.services.models.context.journal import _brane
        from branespace.app.services.models.context.sources import try_validate_message_sources
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        owner, journal, sources = self.local_message_sources()
        with journal.provider.session() as session, session.transaction() as scope:
            with patch.object(session, "observe_core_writer_reads", side_effect=AssertionError):
                self.assertFalse(
                    try_validate_message_sources(journal, session, scope, sources, lambda *_: None)
                )
            with self.assertRaises(ContextBudgetError):
                try_validate_message_sources(
                    journal,
                    session,
                    scope,
                    (sources[0], replace(sources[1], source_id=str(uuid4()))),
                    owner.validate_source,
                )
            other = _brane(
                session, scope, journal.principal, "fixture.other", "local.node.operator"
            )
            with patch.object(session.structured_content, "read", side_effect=AssertionError):
                self.assertFalse(
                    try_validate_message_sources(
                        journal,
                        session,
                        scope,
                        (replace(sources[0], source_id=other), sources[1]),
                        owner.validate_source,
                    )
                )
            original, claimed = session.structured_content.read, owner.claimed

            def substituted(*args, **kwargs):
                value = original(*args, **kwargs)
                object.__setattr__(owner, "claimed", replace(claimed))
                return value

            try:
                with (
                    patch.object(session.structured_content, "read", substituted),
                    self.assertRaises(ContextBudgetError),
                ):
                    try_validate_message_sources(
                        journal, session, scope, sources, owner.validate_source
                    )
            finally:
                object.__setattr__(owner, "claimed", claimed)

    def test_mixed_tool_source_keeps_message_groups_batched_and_rechecks_after_callback(self):
        from branespace.app.services.models.context import tool_retention
        from branespace.app.services.models.context.journal import _brane
        from branespace.app.services.models.context.sources import try_validate_message_sources
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from branespace.kernel.domain.model_context.persistence import CONTEXT_TOOL_SOURCE_BRANE

        owner, journal, sources = self.local_message_sources()
        with journal.provider.session() as session, session.transaction() as scope:
            tool_id = _brane(
                session, scope, journal.principal, CONTEXT_TOOL_SOURCE_BRANE, journal.actor_id
            )
            tool = replace(sources[0], source_id=tool_id)
            selected = (*sources * 8, tool, *sources * 8)
            turn_reader, calls = type(session.personal_turns).get, []

            def counted(store, *args, **kwargs):
                calls.append(True)
                return turn_reader(store, *args, **kwargs)

            with (
                patch.object(type(session.personal_turns), "get", counted),
                patch.object(tool_retention, "read_tool_source", return_value="tool") as tool_read,
            ):
                self.assertTrue(
                    try_validate_message_sources(
                        journal, session, scope, selected, owner.validate_source
                    )
                )
            self.assertEqual(tool_read.call_count, 1)
            self.assertEqual(len(calls), 4)
            claimed = owner.claimed

            def substitute(*args):
                object.__setattr__(owner, "claimed", replace(claimed))
                return "tool"

            try:
                with (
                    patch.object(tool_retention, "read_tool_source", substitute),
                    self.assertRaises(ContextBudgetError),
                ):
                    try_validate_message_sources(
                        journal, session, scope, selected, owner.validate_source
                    )
            finally:
                object.__setattr__(owner, "claimed", claimed)

    def test_publication_restarts_observation_for_each_loop_and_deferred_text(self):
        from hashlib import sha256

        from branespace.app.services.models.context import journal as journals
        from branespace.app.services.models.context.readback import read_generation
        from branespace.kernel.domain.model_context.budgets import (
            ContextBudgetPolicy,
            ModelContextFacts,
            ModelContextTarget,
            resolve_context_budget,
        )
        from branespace.kernel.domain.model_context.compaction import (
            CompactionProgress,
            ContextTextReference,
            ContextUnit,
            SummaryDerivation,
        )
        from branespace.kernel.domain.model_context.preparation import ModelRequestMeasurement

        owner, _, sources = self.local_message_sources()
        target = ModelContextTarget("model.provider", "connection", "model-x", "release")
        budget = resolve_context_budget(
            target,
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
        journal = journals.ContextJournal.begin(
            storage_provider=owner.storage_provider,
            principal=owner.principal,
            conversation_id=owner.conversation_id,
            actor_id="local.node.operator",
            require_authority=lambda session, **_: session.require_coherent_read(),
            model_target=target,
            compaction_provider_id="compaction.provider",
            profile_revision=owner.claimed.selection.preset_revision,
            turn_id=owner.claimed.turn_id,
            process_generation=owner.generation_id,
        )
        journal.record_progress(
            CompactionProgress(
                journal.operation_id, "measuring", input_tokens=100, count_kind="measured"
            )
        )
        with journal.provider.session() as session:
            session_type = type(session)
        original_observe = session_type.observe_core_writer_reads
        observations, callbacks, fresh_checks = [], [], []

        def observed(session, **values):
            transactions = session.transactions
            programs = (
                ("checkpoint", transactions.phase_checkpoint.__code__),
                ("unchanged", transactions.require_phase_unchanged.__code__),
                ("native", transactions._storage_phase._observe.__code__),
            )
            checks = dict.fromkeys((name for name, _ in programs), 0)
            previous = sys.getprofile()

            def count(frame, kind, argument):
                if kind == "call":
                    for name, code in programs:
                        if frame.f_code is code:
                            checks[name] += 1
                if previous is not None:
                    previous(frame, kind, argument)

            sys.setprofile(count)
            try:
                result = original_observe(session, **values)
            finally:
                sys.setprofile(previous)
            observations.append(result)
            fresh_checks.append(checks)
            return result

        def summary(number):
            text = f"Summary {number}."

            def deferred():
                callbacks.append((number, len(observations)))
                return text

            reference = ContextTextReference(
                len(text), len(text), sha256(text.encode()).hexdigest(), deferred
            )
            return ContextUnit(f"summary-{number}", reference, "summary", sources, True, False)

        originals = tuple(
            ContextUnit(f"source-{index}", text, "user", (source,), True, True)
            for index, (source, text) in enumerate(
                zip(sources, ("first source", "second source"), strict=True)
            )
        )
        summaries = (summary(1), summary(2))
        with (
            patch.object(journals, "_validate_sources", journals._validate_sources_observed),
            patch.object(session_type, "observe_core_writer_reads", observed),
        ):
            publication = journal.publish(
                summaries,
                tuple(SummaryDerivation(item, originals) for item in summaries),
                ModelRequestMeasurement("a" * 64, 30, "measured", "fixture"),
                budget=budget,
                validate_source=owner.validate_source,
                require_authority=lambda session, **options: owner.require_in_session(
                    session, **options
                ),
            )
        self.assertEqual(len(observations), 8)
        for index in range(0, 8, 2):
            self.assertEqual(observations[index], observations[index + 1])
        # The immutable equality token may be reused. Every observer call must
        # still acquire and compare its native checkpoint around that reuse.
        self.assertEqual(len(fresh_checks), 8)
        for checks in fresh_checks:
            self.assertGreaterEqual(checks["checkpoint"], 1)
            self.assertGreaterEqual(checks["unchanged"], 1)
            self.assertGreaterEqual(checks["native"], 2)
        self.assertEqual(callbacks, [(1, 2), (2, 4), (1, 6), (2, 8)])
        actual_generation, units, _ = read_generation(journal, read_source=owner.read_source)
        self.assertEqual(actual_generation, publication.generation_id)
        self.assertEqual(
            tuple(unit.materialized_text for unit in units), ("Summary 1.", "Summary 2.")
        )
        self.assertTrue(all(unit.sources == sources for unit in units))
        self.assertEqual(journal.read_status().phase, "completed")

    def test_plain_publication_validates_all_message_units_in_one_observation(self):
        from branespace.app.services.models.context import journal as journals
        from branespace.app.services.models.context.readback import read_generation
        from branespace.kernel.domain.model_context.budgets import (
            ContextBudgetPolicy,
            ModelContextFacts,
            ModelContextTarget,
            resolve_context_budget,
        )
        from branespace.kernel.domain.model_context.compaction import (
            CompactionProgress,
            ContextUnit,
        )
        from branespace.kernel.domain.model_context.preparation import ModelRequestMeasurement

        owner, _, sources = self.local_message_sources()
        target = ModelContextTarget("model.provider", "connection", "model-x", "release")
        budget = resolve_context_budget(
            target,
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
        journal = journals.ContextJournal.begin(
            storage_provider=owner.storage_provider,
            principal=owner.principal,
            conversation_id=owner.conversation_id,
            actor_id="local.node.operator",
            require_authority=lambda session, **_: session.require_coherent_read(),
            model_target=target,
            compaction_provider_id="compaction.provider",
            profile_revision=owner.claimed.selection.preset_revision,
            turn_id=owner.claimed.turn_id,
            process_generation=owner.generation_id,
        )
        journal.record_progress(
            CompactionProgress(
                journal.operation_id, "measuring", input_tokens=100, count_kind="measured"
            )
        )
        originals = tuple(
            ContextUnit(f"source-{index}", text, "user", (source,), True, True)
            for index, (source, text) in enumerate(
                zip(sources, ("first source", "second source"), strict=True)
            )
        )
        with owner.storage_provider.session() as session:
            session_type, turn_type = type(session), type(session.personal_turns)
        observe, read_turn, observations, turn_reads = (
            session_type.observe_core_writer_reads,
            turn_type.get,
            [],
            [],
        )

        def observed(session, **values):
            result = observe(session, **values)
            observations.append(result)
            return result

        def turn(store, *args, **values):
            turn_reads.append(True)
            return read_turn(store, *args, **values)

        with (
            patch.object(session_type, "observe_core_writer_reads", observed),
            patch.object(turn_type, "get", turn),
        ):
            publication = journal.publish(
                originals,
                (),
                ModelRequestMeasurement("a" * 64, 30, "measured", "fixture"),
                budget=budget,
                validate_source=owner.validate_source,
                require_authority=lambda session, **_: session.require_coherent_read(),
            )
        self.assertEqual(len(observations), 2)
        self.assertEqual(observations[0], observations[1])
        self.assertEqual(len(turn_reads), 1)
        generation, units, summaries = read_generation(journal, read_source=owner.read_source)
        self.assertEqual(generation, publication.generation_id)
        self.assertEqual(units, originals)
        self.assertEqual(summaries, {})
