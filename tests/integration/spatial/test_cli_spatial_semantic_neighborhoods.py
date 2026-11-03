from __future__ import annotations

import tempfile
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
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
    SpatialSemanticNeighborhoodEdge,
    SpatialSemanticNeighborhoodNode,
    SpatialSemanticNeighborhoodProvider,
    SpatialSemanticNeighborhoodQuery,
    SpatialSemanticNeighborhoodResult,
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
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.ports.relevance.spatial_candidates import SpatialSemanticCandidateStoreError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.spatial import spatial_adversarial_fixtures as spatial_fixture
from tests.integration.substrate.persistence import test_direct_turn_storage as turns_fixture
from tests.support.conversations import selected as native_cli
from tests.support.substrate.cli import LocalCliTestCase

FOCUS_SESSION_ID = "bba74cb5-8104-4732-a9d0-63fd624b88b2"
FOCUS_TURN_ID = "52731a1b-fe77-4613-b109-6039d1f9f5f5"
FOCUS_MESSAGE_ID = "f72d8ad6-e754-4919-bbc4-c2191225345c"
TARGET_SESSION_ID = "97ea1dc4-0f90-4d84-a01f-962ca48debc4"
TARGET_TURN_ID = "0f179833-8685-481f-8520-3f44ed17af99"
TARGET_MESSAGE_ID = "72c8bf43-76c7-42fe-9455-ef75a52e3868"


class SelectedSpatialCliContract:
    graph = turns_fixture.DirectTurnContract.graph
    fact = turns_fixture.DirectTurnContract.fact
    claim = turns_fixture.DirectTurnContract.claim

    def prepare_spatial(self):
        self.provider = select_core_storage(self.home).conversation_storage()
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
            message = graph.create_brane_in_current_transaction(
                scope=scope, brane_type="core.message", actor_id=None
            )
            session.structured_content.publish(
                brane_id=message.id,
                schema_id="core.message.content.v1",
                content=prepared.content,
                scope=scope,
            )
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
            output = graph.create_brane_in_current_transaction(
                scope=scope, brane_type="core.message", actor_id=None
            )
            session.structured_content.publish(
                brane_id=output.id,
                schema_id="core.message.content.v1",
                content=prepared.content,
                scope=scope,
            )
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

    def test_selected_cli_ranks_native_candidates_and_reopens(self):
        self.prepare_spatial()
        focus = self.complete_conversation("Mathematician John von Neumann developed game theory.")
        related = self.complete_conversation(
            "John von Neumann was a mathematician who studied game theory."
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            before = session.events.head_sequence()
        for _ in range(2):
            code, output, error = self.spatial_command(focus.conversation_id)
            self.assertEqual((code, error), (0, ""), output + error)
            self.assertIn("state: ready", output)
            self.assertIn(related.conversation_id, output)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.head_sequence(), before)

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

    def test_native_turn_windows_keep_order_and_exclude_archived_candidates(self):
        self.prepare_spatial()
        focus = [self.complete_conversation("Bounded focus")]
        for _ in range(9):
            focus.append(
                self.complete_conversation("Bounded focus", conversation=focus[0].conversation_id)
            )
        candidates = [self.complete_conversation("Bounded candidates")]
        for _ in range(5):
            candidates.append(
                self.complete_conversation(
                    "Bounded candidates", conversation=candidates[0].conversation_id
                )
            )
        access = SpatialCandidateAccess(home=self.home, provider=self.provider)
        options = dict(focus_session_id=focus[0].conversation_id, focus_turn_id=None)
        snapshot = access.read(**options)
        self.assertEqual(
            [r.turn_id for r in snapshot.focus_records], [r.turn_id for r in reversed(focus[-8:])]
        )
        self.assertEqual(
            [r.turn_id for r in snapshot.candidate_records],
            [r.turn_id for r in reversed(candidates[-4:])],
        )
        exact = access.read(**{**options, "focus_turn_id": focus[0].turn_id})
        self.assertEqual([r.turn_id for r in exact.focus_records], [focus[0].turn_id])
        self.sessions.archive_session(
            session_id=candidates[0].conversation_id,
            command_origin="local.cli",
            authority_scope="spatial-native",
            idempotency_key="archive",
        )
        self.assertEqual(access.read(**options).candidate_records, ())

    def test_focus_pages_keep_native_keyset_order_and_private_scope(self):
        self.prepare_spatial()
        turns = [self.complete_conversation("First focus page")]
        for _ in range(9):
            turns.append(
                self.complete_conversation("Next turn", conversation=turns[0].conversation_id)
            )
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

    def test_history_and_participant_mismatch_deny_native_candidate_reads(self):
        self.prepare_spatial()
        focus = self.complete_conversation("Pinned source")
        access = SpatialCandidateAccess(home=self.home, provider=self.provider)
        options = dict(focus_session_id=focus.conversation_id, focus_turn_id=None)
        access.read(**options)
        access._history = replace(
            access._history, identity=replace(access._history.identity, store_id=str(uuid4()))
        )
        with self.assertRaises(SpatialSemanticCandidateStoreError):
            access.read(**options)
        with (
            self.provider.session(readonly=True) as owner,
            self.provider.session(readonly=True) as other,
        ):
            with (
                patch.object(owner, "spatial_candidates", other.spatial_candidates),
                self.assertRaises(TransactionScopeError),
                owner.read_snapshot(),
            ):
                pass
            with owner.read_snapshot():
                principal = owner.local_identity.read()
                with (
                    patch.object(owner.spatial_candidates, "_ownership", other.ownership),
                    self.assertRaises(TransactionScopeError),
                ):
                    owner.spatial_candidates.read_private_snapshot(
                        principal_scope=principal, **options
                    )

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

    def test_projected_message_reference_requires_its_canonical_parent_fact(self):
        self.prepare_spatial()
        focus = self.complete_conversation("Canonical private content")
        options = dict(focus_session_id=focus.conversation_id, focus_turn_id=None)
        expected = SpatialCandidateAccess(home=self.home, provider=self.provider).read(**options)
        changed = replace(expected.focus_records[0], submitted_content_object_id="c" * 64)
        forged = replace(expected, focus_records=(changed,))

        def corrupt_reader(session, _index, _readonly):
            session.spatial_candidates.read_private_snapshot = lambda **_: forged

        access = SpatialCandidateAccess(
            home=self.home, provider=native_cli.SessionIntercept(self.provider, corrupt_reader)
        )
        with self.assertRaises(SpatialSemanticCandidateStoreError):
            access.read(**options)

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


def _ready_result() -> SpatialSemanticNeighborhoodResult:
    return SpatialSemanticNeighborhoodResult(
        schema_id="spatial.semantic_neighborhood.v1",
        schema_version=1,
        state="ready",
        reason_code=None,
        reason=None,
        focus_session_id=FOCUS_SESSION_ID,
        focus_turn_id=FOCUS_TURN_ID,
        source_watermark=37,
        provider=SpatialSemanticNeighborhoodProvider(
            provider_id="ai.branespace.spatial.semantic_neighborhood_rank.default",
            provider_plugin_id="ai.branespace.spatial.semantic_neighborhood_rank",
            capability_name="spatial.semantic_neighborhood.rank",
        ),
        truncated=False,
        nodes=(
            SpatialSemanticNeighborhoodNode(
                brane_id=FOCUS_MESSAGE_ID,
                session_id=FOCUS_SESSION_ID,
                turn_id=FOCUS_TURN_ID,
                role="user",
                title="Focus session",
                summary="Who was John von Neumann?",
                created_at="2026-08-24T08:00:00Z",
                source_event_sequence=35,
                is_focus=True,
            ),
            SpatialSemanticNeighborhoodNode(
                brane_id=TARGET_MESSAGE_ID,
                session_id=TARGET_SESSION_ID,
                turn_id=TARGET_TURN_ID,
                role="assistant",
                title="Related mathematicians",
                summary="Von Neumann made foundational contributions.",
                created_at="2026-08-24T08:01:00Z",
                source_event_sequence=37,
                is_focus=False,
            ),
        ),
        edges=(
            SpatialSemanticNeighborhoodEdge(
                source_brane_id=FOCUS_MESSAGE_ID,
                target_brane_id=TARGET_MESSAGE_ID,
                kind="semantic_similarity",
                score=0.875,
                rank=1,
            ),
        ),
    )


def _non_ready_result(
    *,
    state: str,
    reason_code: str,
    provider_plugin_id: str | None,
) -> SpatialSemanticNeighborhoodResult:
    ready = _ready_result()
    return SpatialSemanticNeighborhoodResult(
        schema_id=ready.schema_id,
        schema_version=ready.schema_version,
        state=state,
        reason_code=reason_code,
        reason="Bounded transport-neutral spatial result.",
        focus_session_id=ready.focus_session_id,
        focus_turn_id=None,
        source_watermark=ready.source_watermark,
        provider=SpatialSemanticNeighborhoodProvider(
            provider_id="ai.branespace.spatial.local_lexical.default",
            provider_plugin_id=provider_plugin_id,
            capability_name="spatial.semantic_neighborhood.rank",
        ),
        truncated=False,
        nodes=ready.nodes[:1],
        edges=(),
    )


class SpatialSemanticNeighborhoodCliTests(LocalCliTestCase):
    def test_neighborhood_delegates_to_transport_neutral_service(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            app_home = Path(temp_dir) / "home"
            first_source = Path(temp_dir) / "plugins"
            second_source = Path(temp_dir) / "external-plugins"
            with patch(
                "branespace.app.cli.commands.common.spatial."
                "query_spatial_semantic_neighborhood_from_local_operator",
                return_value=_ready_result(),
            ) as query_neighborhood:
                code, stdout, stderr = self.run_cli(
                    [
                        "spatial",
                        "neighborhood",
                        FOCUS_SESSION_ID,
                        "--focus-turn-id",
                        FOCUS_TURN_ID,
                        "--max-neighbors",
                        "7",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(first_source),
                        "--plugin-source-root",
                        str(second_source),
                    ]
                )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        query_neighborhood.assert_called_once_with(
            home=app_home,
            selected_storage=None,
            plugin_source_roots=(first_source, second_source),
            query=SpatialSemanticNeighborhoodQuery(
                focus_session_id=FOCUS_SESSION_ID,
                focus_turn_id=FOCUS_TURN_ID,
                max_neighbors=7,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            ),
        )
        self.assertIn("state: ready", stdout)
        self.assertIn("neighbors: 1", stdout)
        self.assertIn("score: 0.875", stdout)
        self.assertIn(f'target_session_id: "{TARGET_SESSION_ID}"', stdout)
        self.assertIn('target_title: "Related mathematicians"', stdout)
        self.assertIn(
            'target_summary: "Von Neumann made foundational contributions."',
            stdout,
        )

    def test_neighborhood_rejects_neighbor_limit_before_service_composition(self) -> None:
        with patch(
            "branespace.app.cli.commands.common.spatial.query_spatial_semantic_neighborhood_from_local_operator"
        ) as query_neighborhood:
            code, stdout, stderr = self.run_cli(
                [
                    "spatial",
                    "neighborhood",
                    FOCUS_SESSION_ID,
                    "--max-neighbors",
                    "25",
                ]
            )

        self.assertEqual(code, 1, stdout + stderr)
        self.assertEqual(stdout, "")
        self.assertIn("max-neighbors must not exceed 24", stderr)
        query_neighborhood.assert_not_called()

    def test_neighborhood_help_exposes_no_provider_selection(self) -> None:
        code, stdout, stderr = self.run_cli(["spatial", "neighborhood", "--help"])

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("--focus-turn-id", stdout)
        self.assertIn("--max-neighbors", stdout)
        self.assertNotIn("--provider", stdout)

    def test_unavailable_projection_is_printed_as_a_typed_result(self) -> None:
        unavailable = _ready_result()
        unavailable = SpatialSemanticNeighborhoodResult(
            schema_id=unavailable.schema_id,
            schema_version=unavailable.schema_version,
            state="unavailable",
            reason_code="provider_invocation_unavailable",
            reason="The local semantic-neighborhood provider could not be invoked.",
            focus_session_id=unavailable.focus_session_id,
            focus_turn_id=None,
            source_watermark=unavailable.source_watermark,
            provider=unavailable.provider,
            truncated=True,
            nodes=unavailable.nodes[:1],
            edges=(),
        )
        with patch(
            "branespace.app.cli.commands.common.spatial.query_spatial_semantic_neighborhood_from_local_operator",
            return_value=unavailable,
        ):
            code, stdout, stderr = self.run_cli(["spatial", "neighborhood", FOCUS_SESSION_ID])

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("state: unavailable", stdout)
        self.assertIn('reason_code: "provider_invocation_unavailable"', stdout)
        self.assertIn("truncated: yes", stdout)
        self.assertIn("neighbors: 0", stdout)

    def test_cli_preserves_early_empty_and_deadline_as_typed_results(self) -> None:
        cases = (
            (
                _non_ready_result(
                    state="empty",
                    reason_code="no_cross_session_candidates",
                    provider_plugin_id="ai.branespace.spatial.local_lexical",
                ),
                'provider_plugin_id: "ai.branespace.spatial.local_lexical"',
            ),
            (
                _non_ready_result(
                    state="unavailable",
                    reason_code="provider_deadline_exceeded",
                    provider_plugin_id=None,
                ),
                'reason_code: "provider_deadline_exceeded"',
            ),
        )
        for result, expected in cases:
            with (
                self.subTest(state=result.state),
                patch(
                    "branespace.app.cli.commands.common.spatial."
                    "query_spatial_semantic_neighborhood_from_local_operator",
                    return_value=result,
                ),
            ):
                code, stdout, stderr = self.run_cli(["spatial", "neighborhood", FOCUS_SESSION_ID])

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn(f"state: {result.state}", stdout)
            self.assertIn(expected, stdout)
            self.assertIn("neighbors: 0", stdout)
