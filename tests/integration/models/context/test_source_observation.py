"""Writer-local Context equality evidence keeps native custody and selection."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.transactions import observations as read
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    CoreWriterReadObservation,
    TransactionError,
    TransactionScopeError,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native import test_history as history_fixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.models.context_publication import (
    assert_conversation_sources_return_claim_graph_and_exact_bytes_in_one_acquisition,
)


class ContextSourceObservationContract:
    def test_admitted_writer_uses_its_history_when_caller_pin_is_optional(self):
        provider = self.provider()
        if self.dialect != "sqlite":
            from tests.integration.relevance.storage.fixture import (
                select_initialized_native_provider,
            )

            provider = select_initialized_native_provider(
                self,
                provider,
                engine=self.dialect,
                identity=self.identity,
            )
            # A retained owner pins history itself and cannot be unpinned by a
            # caller. Exercise optional history on a separately admitted lease.
            if self.dialect == "sqlserver":
                from branespace.data_layer.sqlserver.transactions.ownership import (
                    SQLServerRuntimeConnections,
                )

                connections = SQLServerRuntimeConnections(
                    provider.destination,
                    retain=False,
                    expected_revision=provider.expected_revision,
                )
                self.addCleanup(connections.close)
                provider = replace(provider, connections=connections)
            else:
                slot = {
                    "postgresql": "connection_owner",
                    "mysql": "resources",
                    "oracle": "connection_owner",
                }[self.dialect]
                provider = replace(provider, **{slot: None})
        provider = replace(provider, expected_history=None)
        with (
            provider.phase_session() as owner,
            owner.admitted_readback_transaction() as (session, scope, history),
        ):
            self.assertIsNone(session._expected_history)
            phase = session.transactions._storage_phase
            initial, admission = phase._initial, phase.observation
            first = session.observe_core_writer_reads(scope=scope)
            self.assertEqual(first.history, history)
            self.assertEqual(first.revision, session._expected_revision)
            self.assertEqual(first, session.observe_core_writer_reads(scope=scope))
            self.assertIs(phase._initial, initial)
            self.assertIs(phase.observation, admission)
            self.assertIsNone(session._expected_history)

        acquire, reached = read.read_serialized_clock, []

        with (
            self.assertRaises((TransactionError, ConversationStorageError)),
            provider.phase_session() as owner,
            owner.admitted_readback_transaction() as (session, scope, history),
        ):

            def substitute_pin(*args, **kwargs):
                result = acquire(*args, **kwargs)
                reached.append(True)
                session._expected_history = history
                return result

            try:
                with patch.object(read, "read_serialized_clock", substitute_pin):
                    session.observe_core_writer_reads(scope=scope)
            finally:
                session._expected_history = None
        self.assertEqual(reached, [True])

    def test_writer_read_observation_accepts_only_pristine_admitted_phase(self):
        provider = self.selected_provider()
        with (
            provider.phase_session() as owner,
            owner.admitted_readback_transaction() as (session, scope, history),
        ):
            phase = session.transactions._storage_phase
            initial = phase._accepted
            # Guarded SQLite stamps use local counters. Count its explicit
            # native boundaries, keeping network adapters' witness assertions.
            native_method = "checkpoint" if self.dialect == "sqlite" else "_observe"
            if self.dialect == "sqlite":
                self.assertIsNotNone(session.transactions._phase_guard)
                self.assertTrue(session.transactions._phase_guard_active)
            with patch.object(phase, native_method, wraps=getattr(phase, native_method)) as native:
                first = session.observe_core_writer_reads(scope=scope)
                self.assertEqual(native.call_count, 2)
                self.assertEqual(first, session.observe_core_writer_reads(scope=scope))
                self.assertEqual(native.call_count, 4)
            self.assertEqual(first.history, history)
            self.assertIs(phase._accepted, initial)
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None:
            self.assertTrue(cleanup.confirmed)

        class Refused(Exception):
            pass

        with (
            self.assertRaises(Refused),
            provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            session.events.append(
                event_type="fixture.context.phase",
                actor_id=None,
                source="fixture.context",
                payload={},
            )
            with self.assertRaises(TransactionScopeError):
                session.observe_core_writer_reads(scope=scope)
            raise Refused

    def test_writer_read_observation_rejects_rolled_back_acquisition_write(self):
        provider = self.selected_provider()
        acquire, reached = read.read_serialized_clock, []
        with provider.session(readonly=True) as session, session.read_snapshot():
            head = session.events.head_sequence()

        def mutated(session, *, scope, **options):
            result = acquire(session, scope=scope, **options)
            reached.append(True)
            phase = session.transactions._storage_phase
            accepted = phase._accepted
            connection = session._connection
            if self.dialect in {"sqlite", "postgresql"}:

                def execute(sql):
                    connection.execute(sql).close()
            else:
                from importlib import import_module

                statements = import_module(
                    f"branespace.data_layer.{self.dialect}.database.statements"
                )

                def execute(sql):
                    statements.execute(connection, sql)

            if self.dialect == "sqlserver":
                execute("SAVE TRANSACTION fixture_clock")
            else:
                execute("SAVEPOINT fixture_clock")
            session.events.append(
                event_type="fixture.context_source_rollback",
                source="fixture",
                actor_id=None,
                payload={},
            )
            if self.dialect == "sqlserver":
                execute("ROLLBACK TRANSACTION fixture_clock")
            elif self.dialect == "oracle":
                execute("ROLLBACK TO fixture_clock")
            else:
                execute("ROLLBACK TO SAVEPOINT fixture_clock")
                execute("RELEASE SAVEPOINT fixture_clock")
            self.assertEqual(session.events.head_sequence(), head)
            self.assertEqual(acquire(session, scope=scope, **options)[1], result[1])
            self.assertIs(phase._accepted, accepted)
            return result

        with (
            self.assertRaises(TransactionScopeError),
            provider.phase_session() as owner,
            owner.admitted_readback_transaction() as (session, scope, _),
            patch.object(read, "read_serialized_clock", mutated),
        ):
            session.observe_core_writer_reads(scope=scope)
        self.assertEqual(reached, [True])
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.head_sequence(), head)

    def test_writer_read_observation_binds_original_phase_and_admission(self):
        provider = self.selected_provider()
        acquire = read.read_serialized_clock
        for attribute in ("observation", "_initial", "session"):
            with (
                self.subTest(attribute=attribute),
                provider.phase_session() as owner,
                owner.admitted_readback_transaction() as (session, scope, _),
            ):
                phase = session.transactions._storage_phase
                original = getattr(phase, attribute)

                def replaced(*args, original=original, attribute=attribute, phase=phase, **kwargs):
                    result = acquire(*args, **kwargs)
                    value = (
                        replace(original)
                        if attribute == "observation"
                        else tuple(list(original))
                        if attribute == "_initial"
                        else object()
                    )
                    setattr(phase, attribute, value)
                    return result

                try:
                    with (
                        patch.object(read, "read_serialized_clock", replaced),
                        self.assertRaises(TransactionScopeError),
                    ):
                        session.observe_core_writer_reads(scope=scope)
                finally:
                    setattr(phase, attribute, original)

    def test_source_graph_set_preserves_repeated_missing_and_non_message_sources(self):
        from branespace.data_layer.agent_custody.context_currentness import sources as graph_read
        from branespace.kernel.domain.substrate.branes import RelationParticipant
        from branespace.kernel.ports.models.currentness import ContextMessageGraphFacts

        owner, journal, sources = self.local_message_sources()
        selectors = (
            *sources,
            sources[0],
            replace(sources[0], source_id=str(uuid4())),
            replace(sources[0], source_id=owner.conversation_id),
            replace(sources[0], source_revision=sources[1].source_revision),
        )
        with (
            journal.provider.phase_session(readonly=True) as phase,
            phase.admitted_read() as (session, _),
        ):
            expected = []
            for source in selectors:
                message = session.branes.get_brane(source.source_id)
                creation, parents, contents = None, (), ()
                if message is not None and message.brane_type == "core.message":
                    creation = session.events.get_event(message.source_event_id)
                    parents = session.relations.list_relations_for_target_by_types(
                        target_type="brane",
                        target_id=source.source_id,
                        relation_types=("core.conversation.has_message",),
                        limit=2,
                    )
                    content = session.relations.find_relation_by_type_and_participants(
                        relation_type="core.message.has_content_object",
                        participants=(
                            RelationParticipant("message", "brane", source.source_id, 1),
                            RelationParticipant("content", "object", source.source_revision, 2),
                        ),
                    )
                    contents = () if content is None else (content,)
                expected.append(
                    ContextMessageGraphFacts(
                        message,
                        creation,
                        *(
                            tuple(
                                (relation, session.events.get_event(relation.source_event_id))
                                for relation in rows
                            )
                            for rows in (parents, contents)
                        ),
                    )
                )
            with patch.object(graph_read, "_read", wraps=graph_read._read) as acquired:
                actual = session.context_message_graphs(
                    selectors * 40, conversation_id=owner.conversation_id
                )
            self.assertEqual(actual, tuple(expected) * 40)
            self.assertEqual(acquired.call_count, 1)
            if self.dialect == "sqlite":
                sql, parameters = acquired.call_args.args[1:3]
                plan = session._connection.execute(
                    "EXPLAIN QUERY PLAN " + sql, parameters
                ).fetchall()
                # The complete source set is materialized before the output
                # join. No per-source scalar re-runs the selected graph set.
                grouped = next(row for row in plan if row["detail"] == "MATERIALIZE source_graphs")
                self.assertEqual(grouped["parent"], 0)

    def prompt_source_fixture(self):
        from hashlib import sha256

        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.models.context.sources import conversation_units
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner

        owner, journal, sources = self.local_message_sources()
        provider = journal.provider
        if self.dialect == "sqlite":
            connection_owner = SQLiteConnectionOwner(provider.path)
            self.addCleanup(connection_owner.close)
            provider = replace(provider, connection_owner=connection_owner)
        observed = self.enterContext(
            PreparationObservations(
                provider=provider, history=provider.expected_history, require_local=lambda: None
            )
        )
        owner = replace(owner, storage_provider=provider, prompt_observations=observed)
        texts = ("first source", "second source")
        units = conversation_units(
            tuple(
                SimpleNamespace(
                    message_id=source.source_id,
                    content_object_id=source.source_revision,
                    text_blocks=(),
                    role="user",
                    text_metadata=(
                        len(text),
                        len(text.encode()),
                        sha256(text.encode()).hexdigest(),
                    ),
                )
                for source, text in zip(sources, texts, strict=True)
            ),
            owner=owner,
        )
        return owner, sources, units, observed

    def test_prompt_reuses_source_graph_and_independently_reads_message_content(self):
        from branespace.app.services.models.context import sources as source_read
        from branespace.app.services.models.context.agent_layout import history_text
        from branespace.data_layer.agent_custody.context_currentness import sources as graph_read

        owner, sources, units, observed = self.prompt_source_fixture()
        with (
            patch.object(graph_read, "_read", wraps=graph_read._read) as graphs,
            patch.object(
                source_read, "_read_message_content", wraps=source_read._read_message_content
            ) as content,
        ):
            first = history_text(units)
            self.assertEqual(history_text(units), first)
            self.assertEqual(graphs.call_count, 1)
            self.assertEqual(content.call_count, 2 * len(sources))
            observed.discard_prompt_facts()
            self.assertEqual(history_text(units), first)
            self.assertEqual(graphs.call_count, 2)
            observed.close()
            self.assertEqual(history_text(units), first)
            self.assertEqual(graphs.call_count, 3)

    def test_retained_source_graph_keeps_native_reader_dispatch_and_detached_values(self):
        from branespace.app.services.models.context.agent_layout import history_text
        from branespace.app.services.models.context.sources import _message_graph_facts

        owner, sources, units, observed = self.prompt_source_fixture()
        history_text(units)
        with (
            owner.storage_provider.phase_session(readonly=True) as phase,
            phase.admitted_read() as (session, _),
        ):
            from branespace.app.services.agents.sessions.context.history import history_body_reader

            bodies = history_body_reader(session, observed, owner.conversation_id)
            selectors = tuple((source.source_id, source.source_revision) for source in sources)
            store = session.structured_content
            self.assertEqual(set(bodies(selectors, store=store)), set(selectors))
            self.assertIsNone(bodies(selectors, store=object()))
            with patch.object(store, "read", wraps=store.read):
                self.assertIsNone(bodies(selectors, store=store))
            with patch.object(store, "_require_readable", wraps=store._require_readable):
                self.assertIsNone(bodies(selectors, store=store))

            def read():
                return _message_graph_facts(session, sources, owner.conversation_id, owner=owner)

            _, first = read()
            original = first[0].creation.payload
            object.__setattr__(first[0].creation, "payload", {"consumer": "changed"})
            _, second = read()
            self.assertEqual(second[0].creation.payload, original)
            with patch.object(
                session.branes, "get_branes", wraps=session.branes.get_branes
            ) as custom:
                messages, facts = read()
            self.assertIsNone(facts)
            self.assertEqual(len(messages), len(sources))
            self.assertEqual(custom.call_count, 1)

    def test_rolled_back_writer_discards_retained_source_graph(self):
        from branespace.app.services.models.context.agent_layout import history_text
        from branespace.data_layer.agent_custody.context_currentness import sources as graph_read

        owner, _, units, _ = self.prompt_source_fixture()
        with patch.object(graph_read, "_read", wraps=graph_read._read) as graphs:
            first = history_text(units)
            with (
                self.assertRaisesRegex(ValueError, "discard writer"),
                owner.storage_provider.session() as session,
                session.transaction(),
            ):
                session.events.append(
                    event_type="fixture.source_rollback",
                    source="fixture",
                    actor_id=None,
                    payload={},
                )
                raise ValueError("discard writer")
            self.assertEqual(history_text(units), first)
            self.assertEqual(graphs.call_count, 2)

    def selected_provider(self):
        history = self.enroll()
        provider = self.provider(history)
        if self.dialect != "sqlite":
            from tests.integration.relevance.storage.fixture import (
                select_initialized_native_provider,
            )

            provider = select_initialized_native_provider(
                self,
                provider,
                engine=self.dialect,
                identity=history.identity,
            )
        return provider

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

    def test_source_observation_binds_exact_writer_and_tracks_owned_writes(self):
        provider = self.selected_provider()
        with provider.session() as session:
            with session.transaction() as scope:
                first = session.observe_core_writer_reads(scope=scope)
                self.assertIs(type(first), CoreWriterReadObservation)
                self.assertEqual(first, session.observe_core_writer_reads(scope=scope))
                session.events.append_in_current_transaction(
                    scope=scope,
                    event_type="fixture.context_source",
                    source="fixture",
                    actor_id=None,
                    payload={},
                )
                after = session.observe_core_writer_reads(scope=scope)
                self.assertNotEqual(first, after)
                self.assertEqual(after, session.observe_core_writer_reads(scope=scope))
                original = session._expected_history
                session._expected_history = replace(original)
                try:
                    self.assertNotEqual(after, session.observe_core_writer_reads(scope=scope))
                finally:
                    session._expected_history = original
            with self.assertRaises(TransactionScopeError):
                session.observe_core_writer_reads(scope=scope)
            with session.transaction() as later:
                self.assertNotEqual(after, session.observe_core_writer_reads(scope=later))

    def test_source_observation_rejects_acquisition_mutation_and_pin_substitution(self):
        provider = self.selected_provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            head = session.events.head_sequence()
        original = read.read_serialized_clock
        for fault in ("write", "history", "connection"):
            reached = []

            def changed(session, *, fault=fault, reached=reached, **options):
                result = original(session, **options)
                reached.append(True)
                if fault == "write":
                    session.events.append_in_current_transaction(
                        scope=options["scope"],
                        event_type="fixture.context_source_unowned",
                        source="fixture",
                        actor_id=None,
                        payload={},
                    )
                elif fault == "history":
                    session._expected_history = replace(session._expected_history)
                else:
                    session._connection = object()
                return result

            with (
                self.subTest(fault=fault),
                self.assertRaises((TransactionError, ConversationStorageError)),
                provider.session() as session,
                session.transaction() as scope,
                patch.object(read, "read_serialized_clock", changed),
            ):
                connection, history = session._connection, session._expected_history
                try:
                    session.observe_core_writer_reads(scope=scope)
                finally:
                    session._connection, session._expected_history = connection, history
            self.assertEqual(reached, [True])
            with provider.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(session.events.head_sequence(), head)

    def test_source_observation_requires_selection_and_original_mysql_isolation(self):
        provider = self.selected_provider()
        with provider.session() as session, session.transaction() as scope:
            history, revision = session._expected_history, session._expected_revision
            for attribute in ("_expected_history", "_expected_revision"):
                with self.subTest(attribute=attribute):
                    setattr(session, attribute, None)
                    try:
                        with self.assertRaises(TransactionScopeError):
                            session.observe_core_writer_reads(scope=scope)
                    finally:
                        session._expected_history, session._expected_revision = history, revision
            if self.dialect == "mysql":
                initial = scope.native_observation
                scope.native_observation = replace(initial, isolation="READ-COMMITTED")
                try:
                    with self.assertRaises(TransactionScopeError):
                        session.observe_core_writer_reads(scope=scope)
                finally:
                    scope.native_observation = initial
            session.observe_core_writer_reads(scope=scope)


class SQLiteContextSourceObservationTests(ContextSourceObservationContract, unittest.TestCase):
    dialect = "sqlite"
    setUp = history_fixture.SQLiteStorageHistoryTests.setUp
    enroll = history_fixture.SQLiteStorageHistoryTests.enroll
    provider = history_fixture.SQLiteStorageHistoryTests.provider

    def _prompt_source_graph_mutation(self, *, external):
        import json
        import subprocess
        import sys

        from branespace.app.services.models.context.agent_layout import history_text
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        owner, sources, units, _ = self.prompt_source_fixture()
        history_text(units)
        sql = "UPDATE relation_participants SET target_id=? WHERE target_id=? AND role='message'"
        parameters = (sources[1].source_id, sources[0].source_id)
        if external:
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); "
                    "c.execute(sys.argv[2],json.loads(sys.argv[3])); c.commit(); c.close()",
                    str(owner.storage_provider.path),
                    sql,
                    json.dumps(parameters),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            with owner.storage_provider.session() as session, session.transaction():
                session._connection.execute(sql, parameters)
        with self.assertRaises(ContextBudgetError):
            history_text(units)

    def test_prompt_source_graph_refuses_local_relation_change(self):
        self._prompt_source_graph_mutation(external=False)

    def test_prompt_source_graph_refuses_other_process_relation_change(self):
        self._prompt_source_graph_mutation(external=True)

    def test_message_graph_batch_preserves_positions_and_bounded_body_reads(self):
        from branespace.app.services.models.context.sources import try_validate_message_sources

        owner, journal, sources = self.local_message_sources()
        spans = (sources[0], replace(sources[0], start=3, end=7), sources[1], sources[0])
        with journal.provider.session() as session, session.transaction() as scope:
            with (
                patch.object(
                    session.relations, "read_matches", wraps=session.relations.read_matches
                ) as graphs,
                patch.object(
                    session.events, "get_events", wraps=session.events.get_events
                ) as events,
                patch.object(
                    session.structured_content, "read", wraps=session.structured_content.read
                ) as bodies,
            ):
                self.assertTrue(
                    try_validate_message_sources(
                        journal, session, scope, spans, owner.validate_source
                    )
                )
            self.assertEqual(graphs.call_count, 1)
            self.assertEqual(len(graphs.call_args.args[0]), 2 * len(spans))
            self.assertEqual(events.call_count, 1)
            self.assertEqual(len(events.call_args.args[0]), 3 * len(spans))
            self.assertEqual(bodies.call_count, len(spans))
            self.assertTrue(all(call.kwargs["max_bytes"] > 0 for call in bodies.call_args_list))
            self.assertEqual(
                tuple(owner.read_source(session, source) for source in spans),
                ("first source", "st s", "second source", "first source"),
            )

    def test_message_graph_batch_rejects_every_second_parent_before_body(self):
        from branespace.app.services.agents.conversations.messages.storage import (
            create_owned_conversation,
            registry_for,
        )
        from branespace.app.services.models.context.sources import try_validate_message_sources
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from branespace.kernel.domain.substrate.branes import RelationParticipant

        owner, journal, sources = self.local_message_sources()
        for other_parent in (False, True):
            with (
                self.subTest(other_parent=other_parent),
                self.assertRaises(ContextBudgetError),
                journal.provider.session() as session,
                session.transaction() as scope,
            ):
                parent_id = (
                    create_owned_conversation(session, scope, actor_id="local.node.operator").id
                    if other_parent
                    else owner.conversation_id
                )
                registry_for(session).create_relation_in_current_transaction(
                    scope=scope,
                    relation_type="core.conversation.has_message",
                    participants=(
                        RelationParticipant("conversation", "brane", parent_id, 1),
                        RelationParticipant("message", "brane", sources[0].source_id, 2),
                    ),
                    actor_id="local.node.operator",
                )
                with patch.object(session.structured_content, "read", side_effect=AssertionError):
                    try_validate_message_sources(
                        journal, session, scope, sources, owner.validate_source
                    )

    def test_message_graph_batch_rejects_misalignment_and_bad_provenance_before_body(self):
        from branespace.app.services.models.context.sources import try_validate_message_sources
        from branespace.kernel.domain.governance.identity import ResourceAuthorityError
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        owner, journal, sources = self.local_message_sources()
        with journal.provider.session() as session, session.transaction() as scope:
            original = session.relations.read_matches

            def malformed(selectors, fault):
                rows = original(selectors)
                if fault == "short":
                    return rows[:-1]
                relation = rows[0][0]
                if fault == "wrong_source":
                    relation = replace(relation, source_event_id=str(uuid4()))
                else:
                    relation = replace(
                        relation,
                        participants=tuple(
                            replace(participant, position=index + 1)
                            for index, participant in enumerate(reversed(relation.participants))
                        ),
                    )
                return ((relation,), *rows[1:])

            for fault in ("short", "wrong_source", "reordered"):
                with (
                    self.subTest(fault=fault),
                    patch.object(
                        session.relations,
                        "read_matches",
                        side_effect=lambda selectors, fault=fault: malformed(selectors, fault),
                    ),
                    patch.object(session.structured_content, "read", side_effect=AssertionError),
                    self.assertRaises((ContextBudgetError, ResourceAuthorityError)),
                ):
                    try_validate_message_sources(
                        journal, session, scope, sources, owner.validate_source
                    )
            events = session.events.get_events
            for fault in ("short", "missing", "wrong_event"):

                def malformed_events(identities, fault=fault):
                    values = events(identities)
                    if fault == "short":
                        return values[:-1]
                    # The first body must wait for its own canonical message creation.
                    position = 2 * len(sources)
                    replacement = (
                        None
                        if fault == "missing"
                        else replace(values[position], event_type="fixture.unrelated")
                    )
                    return (*values[:position], replacement, *values[position + 1 :])

                with (
                    self.subTest(fault=fault),
                    patch.object(session.events, "get_events", malformed_events),
                    patch.object(session.structured_content, "read", side_effect=AssertionError),
                    self.assertRaises((ContextBudgetError, ResourceAuthorityError)),
                ):
                    try_validate_message_sources(
                        journal, session, scope, sources, owner.validate_source
                    )

    def test_message_graph_batch_keeps_exact_source_identity_and_content_validation(self):
        from branespace.app.services.models.context.sources import try_validate_message_sources
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        owner, journal, sources = self.local_message_sources()
        with journal.provider.session() as session, session.transaction() as scope:
            get_brane = session.branes.get_brane

            def wrong_message(identity):
                return get_brane(
                    sources[1].source_id if identity == sources[0].source_id else identity
                )

            with (
                patch.object(session.branes, "get_brane", wrong_message),
                patch.object(session.structured_content, "read", side_effect=AssertionError),
                self.assertRaises(ContextBudgetError),
            ):
                try_validate_message_sources(
                    journal, session, scope, sources, owner.validate_source
                )
            for changed in (
                replace(sources[0], source_revision=sources[1].source_revision),
                replace(sources[0], end=999),
            ):
                with self.assertRaises(ContextBudgetError):
                    try_validate_message_sources(
                        journal, session, scope, (changed, sources[1]), owner.validate_source
                    )
            with (
                patch.object(session.structured_content, "read", return_value=None),
                self.assertRaises(ContextBudgetError),
            ):
                try_validate_message_sources(
                    journal, session, scope, sources, owner.validate_source
                )

    def test_unpinned_context_owner_keeps_the_original_message_loop(self):
        from branespace.app.services.models.context.sources import try_validate_message_sources

        selected_owner, journal, sources = self.local_message_sources()
        # Removing only revision is a valid ordinary owner. Dropping this
        # already-enrolled fixture's history would fail original admission.
        provider = replace(selected_owner.storage_provider, expected_revision=None)
        owner = replace(selected_owner, storage_provider=provider)
        journal.provider = provider
        with provider.session() as session, session.transaction() as scope:
            with patch.object(session, "observe_core_writer_reads", side_effect=AssertionError):
                self.assertFalse(
                    try_validate_message_sources(
                        journal, session, scope, sources, owner.validate_source
                    )
                )
            for source in sources:
                owner.validate_source(session, scope, source)


class PostgreSQLContextSourceObservationTests(
    ContextSourceObservationContract, PostgreSQLRestoreFixture
):
    dialect = "postgresql"


class MySQLContextSourceObservationTests(ContextSourceObservationContract, MySQLRestoreFixture):
    dialect = "mysql"


class OracleContextSourceObservationTests(ContextSourceObservationContract, OracleRestoreFixture):
    dialect = "oracle"

    def test_upgrade_guard_spelling_admits_a_fresh_writer_observation(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.migrations import load_migrations
        from branespace.data_layer.oracle.database.statements import execute

        provider = self.selected_provider()
        migration = next(
            item
            for item in load_migrations()
            if item.source.startswith("CREATE TRIGGER ORACLE_CHANGED_")
            and " ON worker_wake_state\n" in item.source
        )
        # Fresh provisioning regenerates guards; an upgraded home keeps the
        # original migration body. Exercise that installed form explicitly.
        with open_connection(self.operator) as operator:
            execute(
                operator,
                migration.source.replace(
                    "CREATE TRIGGER",
                    "CREATE OR REPLACE TRIGGER",
                    1,
                ),
            )
        with provider.session() as session, session.transaction() as scope:
            before = session.observe_core_writer_reads(scope=scope)
            self.assertEqual(before, session.observe_core_writer_reads(scope=scope))
            session.events.append_in_current_transaction(
                scope=scope,
                event_type="fixture.clock_probe",
                source="fixture",
                actor_id=None,
                payload={},
            )
            self.assertNotEqual(before, session.observe_core_writer_reads(scope=scope))


class SQLServerContextSourceObservationTests(
    ContextSourceObservationContract, SQLServerRestoreFixture
):
    dialect = "sqlserver"
