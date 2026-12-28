from __future__ import annotations

from dataclasses import asdict
from uuid import uuid4

from branespace.app.runtime.storage.selection import conversation_storage_scope
from branespace.app.services.agents.conversations.messages.message_graph import (
    prepare_text_blocks_content,
)
from branespace.app.services.agents.conversations.messages.storage import registry_for
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.capabilities.invocations import invoke_capability_provider
from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialSemanticNeighborhoodQuery,
    SpatialSemanticNeighborhoodService,
)
from branespace.app.services.relevance.spatial_neighborhoods.candidates import (
    SpatialCandidateAccess,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import accepted_turn_event_payload
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.spatial import spatial_adversarial_fixtures as spatial_fixture
from tests.integration.substrate.persistence import test_direct_turn_storage as turns_fixture
from tests.support.conversations import selected as native_cli


class SelectedSpatialCliContract:
    graph = turns_fixture.DirectTurnContract.graph
    fact = turns_fixture.DirectTurnContract.fact
    claim = turns_fixture.DirectTurnContract.claim

    def prepare_spatial(self):
        self.provider = self.enterContext(conversation_storage_scope(self.home))
        self.source_roots = (
            spatial_fixture.CORE_PLUGIN_SOURCE_ROOT,
            spatial_fixture.CONFORMANCE_PLUGIN_SOURCE_ROOT,
        )
        plugin_id = spatial_fixture.SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID
        options = dict(home=self.home, plugin_id=plugin_id, command_origin="local.cli")
        install_plugin(**options, plugin_source_roots=self.source_roots)
        enable_plugin(**options)
        activated = activate_plugin(**options, plugin_source_roots=self.source_roots)
        self.assertTrue(activated.activated, activated.failure_detail)
        self.sessions = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=self.source_roots,
            storage_provider=self.provider,
        )

    def spatial_command(self, conversation_id):
        arguments = ["spatial", "neighborhood", conversation_id, "--home", str(self.home)]
        for root in self.source_roots:
            arguments.extend(("--plugin-source-root", str(root)))
        return self.run_cli(arguments)

    def complete_conversation(self, text, *, conversation=None):
        """Seed native canonical turn metadata; ranking and CLI remain real."""
        if conversation is None:
            conversation = self.sessions.create_session(
                command_origin="local.cli",
                authority_scope="spatial-native",
                idempotency_key=str(uuid4()),
            ).session.session_id
        prepared = prepare_text_blocks_content((text,))
        content = prepared.object_id.value
        with self.provider.session() as session, session.transaction() as scope:
            graph = registry_for(session)
            turn = graph.create_brane_in_current_transaction(
                scope=scope, brane_type="core.conversation.turn", actor_id=None
            )

            def publish_message():
                message = graph.create_brane_in_current_transaction(
                    scope=scope, brane_type="core.message", actor_id=None
                )
                session.structured_content.publish(
                    brane_id=message.id,
                    schema_id="core.message.content.v1",
                    content=prepared.content,
                    scope=scope,
                )
                return message

            message = publish_message()
            selection = AgentSessionTurnSelection(
                "preset_" + "a" * 32,
                "rev_" + "a" * 32,
                "Spatial fixture",
                "test.agent",
                "test.agent",
                "test.model",
                "test.model",
                "synthetic",
            )
            event = session.events.append(
                event_type="kernel.conversation.turn.accepted",
                source="kernel.conversation.runtime",
                actor_id=None,
                payload=accepted_turn_event_payload(
                    {
                        "turn_id": turn.id,
                        "conversation_id": conversation,
                        "submitted_message_id": message.id,
                        "submitted_content_object_id": content,
                        "execution_profile": turns_fixture.AGENT_SESSION_EXECUTION_PROFILE,
                        "command_origin": "local.http",
                        **{
                            key: value
                            for key, value in asdict(selection).items()
                            if key != "preset_display_name"
                        },
                        "conversation_authority_agent_provider_id": selection.agent_provider_id,
                        "conversation_authority_agent_provider_plugin_id": selection.agent_provider_plugin_id,
                        "web_presenter_session_id": None,
                        "attachments": [],
                        "attachment_egress_confirmed": False,
                    }
                ),
            )
            queued = session.turns.insert_queued(
                AgentSessionTurnRecord(
                    turn_id=turn.id,
                    conversation_id=conversation,
                    submitted_message_id=message.id,
                    submitted_content_object_id=content,
                    selection=selection,
                    state="queued",
                    revision=1,
                    command_origin="local.http",
                    accepted_event_id=event.id,
                    accepted_event_sequence=event.sequence,
                    latest_event_id=event.id,
                    latest_event_sequence=event.sequence,
                    reason_code="accepted",
                    reason="Synthetic input.",
                    created_at=turns_fixture.STAMP,
                    updated_at=turns_fixture.STAMP,
                )
            )
            running = self.claim(session, queued)
            runtime = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            job = runtime.create_job_in_current_transaction(
                scope=scope, job_type="test", payload={}, actor_id=None
            )
            run = runtime.create_run_in_current_transaction(
                scope=scope, job_id=job.id, actor_id=None
            )
            move = runtime.create_move_in_current_transaction(
                scope=scope, run_id=run.id, move_type="test", payload={}, actor_id=None
            )
            output = publish_message()
            invocation = str(uuid4())
            terminal = dict(
                agent_run_invocation_id=invocation,
                job_id=job.id,
                run_id=run.id,
                move_id=move.id,
                output_message_id=output.id,
                output_content_object_id=content,
            )
            event = self.fact(session, running, "completed", **terminal)
            return session.turns.mark_terminal(
                turn_id=turn.id,
                expected_revision=running.revision,
                state=turns_fixture.AgentSessionTurnState.COMPLETED,
                event_id=event.id,
                event_sequence=event.sequence,
                reason_code="completed",
                reason="Synthetic output.",
                timestamp=turns_fixture.LATER,
                **terminal,
            )

    def completed_turns(self, count, text, *, first=None):
        start = self.complete_conversation(text if first is None else first)
        return [start] + [
            self.complete_conversation(text, conversation=start.conversation_id)
            for _ in range(count - 1)
        ]

    def test_selected_cli_ranks_native_candidates_and_reopens(self):
        self.prepare_spatial()
        focus = self.complete_conversation("Mathematician John von Neumann developed game theory.")
        related = self.complete_conversation(
            "John von Neumann was a mathematician who studied game theory."
        )
        before = self.event_head()
        for _ in range(2):
            code, output, error = self.spatial_command(focus.conversation_id)
            self.assertEqual((code, error), (0, ""), output + error)
            self.assertIn("state: ready", output)
            self.assertIn(related.conversation_id, output)
        self.assertEqual(self.event_head(), before)

    def test_foreign_conversations_do_not_consume_candidate_limit_or_disclose(self):
        self.prepare_spatial()
        focus = self.complete_conversation("Shared mathematical ideas")
        related = self.complete_conversation("Shared mathematical ideas")
        foreign = [self.foreign_conversation()[1] for _ in range(65)]
        access = SpatialCandidateAccess(home=self.home, provider=self.provider)
        snapshot = access.read(focus_session_id=focus.conversation_id, focus_turn_id=None)
        self.assertEqual(
            {r.session_id for r in snapshot.candidate_records}, {related.conversation_id}
        )
        code, output, error = self.spatial_command(foreign[0])
        self.assertEqual(code, 1, output + error)
        self.assertEqual(output, "")
        self.assertIn("focus session was not found", error)
        self.assertNotIn("foreign private content", error)

    def test_focus_pages_keep_native_keyset_order_and_private_scope(self):
        self.prepare_spatial()
        turns = self.completed_turns(10, "Next turn", first="First focus page")
        access = SpatialCandidateAccess(home=self.home, provider=self.provider)
        revision = access.revision(app_home=self.home)
        options = dict(
            app_home=self.home,
            focus_session_id=turns[0].conversation_id,
            focus_turn_id=None,
            corpus_revision=revision,
        )
        first = access.read_focus_page(**options)
        second = access.read_focus_page(**options, cursor=first.next_cursor)
        self.assertEqual([len(first.records), len(second.records)], [8, 2])
        self.assertIsNone(second.next_cursor)
        self.assertEqual(
            [r.turn_id for r in (*first.records, *second.records)],
            [t.turn_id for t in reversed(turns)],
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            identity = session.local_identity.read()
            principal = PrincipalScope(identity.principal_id, identity.private_space_id)
            exact = session.spatial_candidates.read_private_focus_records(
                principal_scope=principal,
                focus_session_id=turns[0].conversation_id,
                turn_ids=(turns[0].turn_id, turns[-1].turn_id),
                corpus_revision=revision,
            )
            self.assertEqual(
                {r.turn_id for r in exact.records}, {turns[0].turn_id, turns[-1].turn_id}
            )
        foreign = self.foreign_conversation()[1]
        self.assertIsNone(access.read_focus_page(**{**options, "focus_session_id": foreign}))
        with self.assertRaises(ValueError):
            access.read_focus_page(
                **{**options, "corpus_revision": revision + 1}, cursor=first.next_cursor
            )
        with self.provider.session() as session, session.transaction():
            session._connection.execute("DELETE FROM resource_ownerships")
        self.assertIsNone(access.read_focus_page(**options, cursor=first.next_cursor))

    def test_ownership_loss_during_ranking_discloses_no_cached_nodes(self):
        self.ranking_owner_loss()

    def test_provider_failure_after_ownership_loss_discloses_no_cached_nodes(self):
        self.ranking_owner_loss(fail=True)

    def ranking_owner_loss(self, *, fail=False):
        self.prepare_spatial()
        focus = self.complete_conversation("Private mathematics")
        self.complete_conversation("Private mathematics")
        runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=self.source_roots, storage_provider=self.provider
        )
        calls = []

        def rank_then_remove_owner(**options):
            calls.append(True)
            result = invoke_capability_provider(**options)
            with self.provider.session() as session, session.transaction():
                session._connection.execute("DELETE FROM resource_ownerships")
            if fail:
                raise OSError("Synthetic provider failure after authority loss.")
            return result

        service = SpatialSemanticNeighborhoodService(
            app_home=self.home,
            plugin_source_roots=self.source_roots,
            storage_provider=self.provider,
            runtime_loading_result=runtime,
            provider_invoker=rank_then_remove_owner,
        )
        result = service.query(
            SpatialSemanticNeighborhoodQuery(
                focus_session_id=focus.conversation_id, command_origin="local.cli"
            )
        )
        self.assertEqual(calls, [True])
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.edges, ())
        self.assertEqual(result.nodes, ())

    def test_selected_cli_reads_an_empty_owned_conversation(self):
        self.prepare_spatial()
        created = self.sessions.create_session(
            command_origin="local.cli", authority_scope="spatial-native", idempotency_key="empty"
        )
        code, output, error = self.spatial_command(created.session.session_id)
        self.assertEqual((code, error), (0, ""), output + error)
        self.assertIn("state: empty", output)
        self.assertIn("focus_has_no_completed_turns", output)
        self.assertIn("neighbors: 0", output)


class SQLiteSelectedSpatialCliTests(SelectedSpatialCliContract, native_cli.SQLiteProvenanceFixture):
    pass


class PostgreSQLSelectedSpatialCliTests(
    SelectedSpatialCliContract, native_cli.PostgreSQLProvenanceFixture
):
    pass
