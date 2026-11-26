from __future__ import annotations

import asyncio
import base64
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

from branespace.app.server.features.agents.agent_sessions import (
    AgentSessionWorker,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.agents.sessions import (
    AgentSessionConflict,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.context.selection import read_context_selection
from branespace.app.services.artifacts import import_artifact
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AgentSessionTurnAttachment,
    AgentSessionTurnState,
    new_worker_generation_id,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
)
from tests.support.agents.runs.session_facts import (
    begin_canonical_agent_run,
    finish_canonical_agent_run,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    CORE_PLUGIN_SOURCE_ROOT,
    _append_competing_history_relation,
    _completed_turn_and_claimed_successor,
    _FailedAgentRunCommand,
    _OutcomeUnknownAgentRunCommand,
    _SuccessfulAgentRunCommand,
    configured_service,
    create_and_submit,
)


class DurableAgentSessionWorkerTests(unittest.TestCase):
    def test_history_window_reuse_rejects_changed_participant_without_competing_row(self):
        from branespace.app.services.agents.conversations.contracts.identities import (
            CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            completed, claimed, generation_id = _completed_turn_and_claimed_successor(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="changed-participant",
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                connection.execute(
                    "UPDATE relation_participants SET role='unrelated' WHERE target_type='object' "
                    "AND relation_id IN (SELECT r.id FROM relations r JOIN relation_participants p "
                    "ON p.relation_id=r.id WHERE r.relation_type=? AND p.target_id=?)",
                    (CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE, completed.submitted_message_id),
                )
                connection.commit()
            with self.assertRaisesRegex(AgentSessionUnavailable, "history graph is incomplete"):
                service.read_bounded_conversation_history(
                    claimed=claimed,
                    generation_id=generation_id,
                    authority_revalidator=lambda _connection, _scope: None,
                )

    def test_worker_selects_prior_completed_pairs_and_records_exact_input_lineage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="history-create",
            )
            prior_attachment_content = b"historical attachment must stay excluded"
            imported = import_artifact(
                home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                content=prior_attachment_content,
                display_name="prior.png",
                media_type="image/png",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            first = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("First question",),
                attachments=(
                    AgentSessionTurnAttachment(
                        position=1,
                        artifact_id=imported.artifact_id,
                        artifact_version_id=imported.version_id,
                        content_object_id=imported.content_object_id,
                        display_name=imported.display_name,
                        media_type=imported.media_type,
                        size_bytes=imported.content_size_bytes,
                    ),
                ),
                attachment_egress_confirmed=True,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="history-first",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def wait_for_state(turn_id: str, expected: str) -> None:
                current = None
                for _ in range(200):
                    current = service.get_turn(
                        session_id=created.session.session_id,
                        turn_id=turn_id,
                    )
                    if current.state == expected:
                        return
                    await asyncio.sleep(0.01)
                self.fail(
                    f"turn {turn_id} did not reach {expected}; "
                    f"state={getattr(current, 'state', None)}, "
                    f"reason={getattr(current, 'reason_code', None)}"
                )

            async def exercise() -> str:
                await worker.start()
                try:
                    await wait_for_state(
                        first.turn.turn_id,
                        AgentSessionTurnState.COMPLETED.value,
                    )
                    second = await asyncio.to_thread(
                        service.submit_turn,
                        session_id=created.session.session_id,
                        preset_id=preset_id,
                        preset_revision=preset_revision,
                        model_id=None,
                        text_blocks=("Second question",),
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key="history-second",
                    )
                    worker.wake()
                    await wait_for_state(
                        second.turn.turn_id,
                        AgentSessionTurnState.COMPLETED.value,
                    )
                    return second.turn.turn_id
                finally:
                    await worker.stop()

            second_turn_id = asyncio.run(exercise())
            with closing(connect_database(database_path(service.app_home))) as connection:
                context_events = SQLiteEventStore(connection).list_events_by_type(
                    event_types=(AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,)
                )
                context_payloads = tuple(
                    read_context_selection(SQLiteEventStore(connection), event)
                    for event in context_events
                )
                provenance_relation_count = connection.execute(
                    "SELECT COUNT(*) AS count FROM relations WHERE relation_type = ?",
                    (CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                ).fetchone()["count"]

        self.assertEqual(command.invocation_count, 2)
        first_request = AgentRunContextualRequest.from_payload(command.calls[0]["request_payload"])
        self.assertEqual(first_request.text_goals, ("First question",))
        self.assertEqual(len(first_request.payload["attachments"]), 1)
        second_request = AgentRunRequest.from_payload(command.calls[1]["request_payload"])
        self.assertEqual(second_request.text_goals, ("Second question",))
        self.assertNotIn("attachments", second_request.payload)
        self.assertNotIn(imported.version_id, repr(second_request.payload))
        self.assertNotIn(
            base64.b64encode(prior_attachment_content).decode("ascii"),
            repr(second_request.payload),
        )
        self.assertEqual(command.history_sources[0].messages, ())
        second_history = command.history_sources[1]
        self.assertEqual(
            tuple((message.role, message.text_blocks) for message in second_history.messages),
            (
                ("user", ("First question",)),
                ("assistant", ("durable model output",)),
            ),
        )
        self.assertEqual(len(context_events), 2)
        self.assertEqual(context_payloads[0]["selected_turns"], [])
        self.assertEqual(
            context_payloads[1]["selected_turns"][0]["turn_id"],
            first.turn.turn_id,
        )
        self.assertEqual(context_events[1].payload["turn_id"], second_turn_id)
        self.assertEqual(provenance_relation_count, 4)

    def test_history_materialization_rejects_competing_pair_and_content_relations(
        self,
    ) -> None:
        corruptions = (
            "submitted_message",
            "generated_message",
            "submitted_content",
            "generated_content",
            "duplicate_submitted_message",
            "duplicate_generated_message",
            "duplicate_submitted_content",
            "duplicate_generated_content",
        )
        for corruption in corruptions:
            with self.subTest(corruption=corruption), tempfile.TemporaryDirectory() as tmpdir:
                service, preset_id, preset_revision = configured_service(Path(tmpdir))
                completed, claimed, generation_id = _completed_turn_and_claimed_successor(
                    service,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    suffix=corruption,
                )
                _append_competing_history_relation(
                    service.app_home,
                    completed=completed,
                    corruption=corruption,
                )

                with self.assertRaisesRegex(
                    AgentSessionUnavailable,
                    "conversation history graph has competing relations",
                ):
                    service.read_bounded_conversation_history(
                        claimed=claimed,
                        generation_id=generation_id,
                        authority_revalidator=lambda _connection, _scope: None,
                    )

                with closing(connect_database(database_path(service.app_home))) as connection:
                    context_events = SQLiteEventStore(connection).list_events_by_type(
                        event_types=(AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,)
                    )

                self.assertEqual(
                    tuple(event.payload["turn_id"] for event in context_events),
                    (completed.turn_id,),
                )

    def test_worker_retains_failed_and_cancelled_requests_across_restart_with_exact_lineage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="history-failed-create",
            )

            async def run_one(command, *, suffix: str, expected_state: str) -> None:
                submitted = await asyncio.to_thread(
                    service.submit_turn,
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=(f"{suffix} question",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"history-failed-{suffix}",
                )
                if command is None:
                    service.cancel_turn(
                        session_id=created.session.session_id,
                        turn_id=submitted.turn.turn_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key="cancel-history-request",
                    )
                    self.assertEqual(
                        service.get_turn(
                            session_id=created.session.session_id,
                            turn_id=submitted.turn.turn_id,
                        ).state,
                        AgentSessionTurnState.CANCELLED.value,
                    )
                    return
                worker = AgentSessionWorker(
                    service=service,
                    command=command,
                    authority_scope=AUTHORITY_SCOPE,
                    generation_id=new_worker_generation_id(),
                    poll_seconds=0.01,
                )
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=created.session.session_id,
                            turn_id=submitted.turn.turn_id,
                        )
                        if current.state == expected_state:
                            return
                        await asyncio.sleep(0.01)
                    self.fail(f"turn {suffix} did not reach {expected_state}")
                finally:
                    await worker.stop()

            first_command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            failed_command = _FailedAgentRunCommand(
                app_home=service.app_home,
                reason="provider failed",
            )
            current_command = _SuccessfulAgentRunCommand(app_home=service.app_home)

            async def exercise() -> None:
                nonlocal service
                await run_one(
                    first_command,
                    suffix="completed",
                    expected_state=AgentSessionTurnState.COMPLETED.value,
                )
                await run_one(
                    failed_command,
                    suffix="failed",
                    expected_state=AgentSessionTurnState.FAILED.value,
                )
                await run_one(None, suffix="cancelled", expected_state="cancelled")
                await run_one(
                    _OutcomeUnknownAgentRunCommand(app_home=service.app_home),
                    suffix="unknown",
                    expected_state="outcome_unknown",
                )
                service = type(service)(
                    app_home=service.app_home, plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,)
                )
                await run_one(
                    current_command,
                    suffix="current",
                    expected_state=AgentSessionTurnState.COMPLETED.value,
                )

            asyncio.run(exercise())
            with closing(connect_database(database_path(service.app_home))) as connection:
                selections = SQLiteEventStore(connection).list_events_by_type(
                    event_types=(AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,),
                )
                last = read_context_selection(SQLiteEventStore(connection), selections[-1])[
                    "selected_turns"
                ]
                self.assertEqual(
                    [turn["state"] for turn in last], ["completed", "failed", "cancelled"]
                )
                selected_ids = [
                    identity
                    for turn in last
                    for identity in (turn["submitted_message_id"], turn["output_message_id"])
                    if identity
                ]
                relations = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="event",
                    target_id=current_command.latest_result.model_terminal_event_id,
                    relation_types=(CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                    limit=21,
                )
                # Selection is intent; these exact invocation relations prove actual use.
                used_ids = {
                    participant.target_id
                    for relation in relations
                    for participant in relation.participants
                    if participant.role == "message"
                }
                self.assertTrue(set(selected_ids).issubset(used_ids))

        self.assertEqual(
            tuple(
                (message.role, message.text_blocks)
                for message in current_command.history_sources[0].messages
            ),
            (
                ("user", ("completed question",)),
                ("assistant", ("durable model output",)),
                ("user", ("failed question",)),
                ("user", ("cancelled question",)),
            ),
        )

    def test_full_newest_history_pair_reaches_context_preparation_without_legacy_text_cutoff(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="history-hard-limit-create",
            )
            first = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("u" * 6_000,),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="history-hard-limit-first",
            )
            first_generation_id = new_worker_generation_id()
            first_claimed = service.claim_next_turn(generation_id=first_generation_id)
            self.assertIsNotNone(first_claimed)
            assert first_claimed is not None
            first_fixture = begin_canonical_agent_run(
                app_home=service.app_home,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=f"agent-session-turn-{first_claimed.turn_id}",
                agent_provider_id=first_claimed.selection.agent_provider_id,
                model_provider_id=first_claimed.selection.model_provider_id,
                model_id=first_claimed.selection.model_id,
                execution_profile=first_claimed.execution_profile,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "u" * 6_000}],
                },
            )
            first_history = service.read_bounded_conversation_history(
                claimed=first_claimed,
                generation_id=first_generation_id,
                authority_revalidator=lambda _connection, _scope: None,
            )
            first_result = finish_canonical_agent_run(
                first_fixture,
                outcome="completed",
            )
            first_lifecycle = first_result.lifecycle
            service.complete_turn(
                claimed=first_claimed,
                generation_id=first_generation_id,
                response_payload={
                    "schema_version": 1,
                    "job_id": first_lifecycle.job_id,
                    "run_id": first_lifecycle.run_id,
                    "move_id": first_lifecycle.move_id,
                    "output": [{"type": "text", "text": "a" * 6_001}],
                },
                agent_run_invocation_id=first_result.invocation_id,
                model_invocation_terminal_event_id=(first_result.model_terminal_event_id),
                model_input_message_ids=tuple(
                    message.message_id for message in first_history.messages
                ),
                agent_run_authority_scope=AUTHORITY_SCOPE,
            )
            current = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("current question",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="history-hard-limit-current",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        reopened = service.get_turn(
                            session_id=current.turn.session_id,
                            turn_id=current.turn.turn_id,
                        )
                        if reopened.state == AgentSessionTurnState.COMPLETED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("complete history did not reach context preparation")
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = service.get_turn(
                session_id=current.turn.session_id,
                turn_id=current.turn.turn_id,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                events = SQLiteEventStore(connection)
                context_events = events.list_events_by_type(
                    event_types=(AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,)
                )
                model_intents = events.list_events_by_type(
                    event_types=(AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,)
                )
                lineage = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="brane",
                    target_id=current.turn.submitted_message_id,
                    relation_types=(CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                    limit=2,
                )

        self.assertEqual(reopened.state, AgentSessionTurnState.COMPLETED.value)
        self.assertEqual(command.invocation_count, 1)
        self.assertEqual(len(command.run_results), 1)
        self.assertEqual(
            tuple(message.text_blocks for message in command.history_sources[0].messages),
            (("u" * 6_000,), ("a" * 6_001,)),
        )
        self.assertEqual(
            tuple(event.payload["turn_id"] for event in context_events),
            (first.turn.turn_id, current.turn.turn_id),
        )
        self.assertEqual(len(model_intents), 2)
        self.assertEqual(len(lineage), 1)

    def test_worker_records_exact_lineage_when_finalization_is_outcome_unknown(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="worker-outcome-unknown-lineage",
            )
            command = _OutcomeUnknownAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.OUTCOME_UNKNOWN.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("durable session worker did not preserve the uncertain outcome")
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                lineage = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="brane",
                    target_id=reopened.submitted_message_id,
                    relation_types=(CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                    limit=2,
                )

        self.assertEqual(command.latest_result.idempotency_record.state.value, "in_progress")
        self.assertEqual(reopened.state, AgentSessionTurnState.OUTCOME_UNKNOWN.value)
        self.assertIsNone(reopened.output_message_id)
        self.assertEqual(reopened.agent_run_invocation_id, command.invocation_id)
        self.assertEqual(len(lineage), 1)
        self.assertEqual(
            tuple(
                participant.target_id
                for participant in lineage[0].participants
                if participant.role == "model_invocation_event"
            ),
            (command.latest_result.model_terminal_event_id,),
        )

    def test_lineage_rejects_unrelated_valid_agent_run_with_same_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="unrelated-agent-run",
            )
            generation_id = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation_id)
            self.assertIsNotNone(claimed)
            assert claimed is not None
            exact_fixture = begin_canonical_agent_run(
                app_home=service.app_home,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=f"agent-session-turn-{claimed.turn_id}",
                agent_provider_id=claimed.selection.agent_provider_id,
                model_provider_id=claimed.selection.model_provider_id,
                model_id=claimed.selection.model_id,
                execution_profile=claimed.execution_profile,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "goal-unrelated-agent-run"}],
                },
            )
            history = service.read_bounded_conversation_history(
                claimed=claimed,
                generation_id=generation_id,
                authority_revalidator=lambda _connection, _scope: None,
            )
            unrelated_fixture = begin_canonical_agent_run(
                app_home=service.app_home,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=f"agent-session-turn-{uuid.uuid4()}",
                agent_provider_id=claimed.selection.agent_provider_id,
                model_provider_id=claimed.selection.model_provider_id,
                model_id=claimed.selection.model_id,
                execution_profile=claimed.execution_profile,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "unrelated run"}],
                },
            )
            unrelated = finish_canonical_agent_run(
                unrelated_fixture,
                outcome="completed",
            )
            finish_canonical_agent_run(exact_fixture, outcome="completed")
            unrelated_lifecycle = unrelated.lifecycle

            with self.assertRaisesRegex(
                AgentSessionConflict,
                "Agent Run dispatch identity is invalid",
            ):
                service.complete_turn(
                    claimed=claimed,
                    generation_id=generation_id,
                    response_payload={
                        "schema_version": 1,
                        "job_id": unrelated_lifecycle.job_id,
                        "run_id": unrelated_lifecycle.run_id,
                        "move_id": unrelated_lifecycle.move_id,
                        "output": [{"type": "text", "text": "unrelated output"}],
                    },
                    agent_run_invocation_id=unrelated.invocation_id,
                    model_invocation_terminal_event_id=(unrelated.model_terminal_event_id),
                    model_input_message_ids=tuple(
                        message.message_id for message in history.messages
                    ),
                    agent_run_authority_scope=AUTHORITY_SCOPE,
                )

            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                lineage = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="brane",
                    target_id=reopened.submitted_message_id,
                    relation_types=(CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                    limit=2,
                )

        self.assertEqual(reopened.state, AgentSessionTurnState.RUNNING.value)
        self.assertIsNone(reopened.output_message_id)
        self.assertEqual(lineage, ())

    def test_lineage_rejects_cross_conversation_message_and_invalid_terminal(
        self,
    ) -> None:
        for corruption in (
            "cross_conversation_message",
            "missing_terminal",
            "malformed_terminal",
        ):
            with self.subTest(corruption=corruption), tempfile.TemporaryDirectory() as tmpdir:
                service, preset_id, preset_revision = configured_service(Path(tmpdir))
                submitted = create_and_submit(
                    service,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    suffix=f"lineage-{corruption}",
                )
                generation_id = new_worker_generation_id()
                claimed = service.claim_next_turn(generation_id=generation_id)
                self.assertIsNotNone(claimed)
                assert claimed is not None
                fixture = begin_canonical_agent_run(
                    app_home=service.app_home,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"agent-session-turn-{claimed.turn_id}",
                    agent_provider_id=claimed.selection.agent_provider_id,
                    model_provider_id=claimed.selection.model_provider_id,
                    model_id=claimed.selection.model_id,
                    execution_profile=claimed.execution_profile,
                    request_payload={
                        "schema_version": 1,
                        "goal": [{"type": "text", "text": f"goal-{corruption}"}],
                    },
                )
                history = service.read_bounded_conversation_history(
                    claimed=claimed,
                    generation_id=generation_id,
                    authority_revalidator=lambda _connection, _scope: None,
                )
                result = finish_canonical_agent_run(fixture, outcome="completed")
                terminal_event_id = result.model_terminal_event_id
                model_input_message_ids = tuple(message.message_id for message in history.messages)
                if corruption == "cross_conversation_message":
                    foreign = create_and_submit(
                        service,
                        preset_id=preset_id,
                        preset_revision=preset_revision,
                        suffix="foreign-conversation",
                    )
                    model_input_message_ids = (foreign.submitted_message_id,)
                    expected_error = "does not match durable selection"
                elif corruption == "malformed_terminal":
                    with closing(connect_database(database_path(service.app_home))) as connection:
                        malformed = SQLiteEventStore(connection).append(
                            event_type=MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                            actor_id=claimed.selection.agent_provider_plugin_id,
                            source=MODEL_INVOCATION_EVENT_SOURCE,
                            payload={"schema_version": 1},
                        )
                    terminal_event_id = malformed.id
                    expected_error = "terminal fact is malformed"
                else:
                    terminal_event_id = str(uuid.uuid4())
                    expected_error = "terminal fact does not exist"
                lifecycle = result.lifecycle

                with self.assertRaisesRegex(AgentSessionConflict, expected_error):
                    service.complete_turn(
                        claimed=claimed,
                        generation_id=generation_id,
                        response_payload={
                            "schema_version": 1,
                            "job_id": lifecycle.job_id,
                            "run_id": lifecycle.run_id,
                            "move_id": lifecycle.move_id,
                            "output": [{"type": "text", "text": "must not commit"}],
                        },
                        agent_run_invocation_id=result.invocation_id,
                        model_invocation_terminal_event_id=terminal_event_id,
                        model_input_message_ids=model_input_message_ids,
                        agent_run_authority_scope=AUTHORITY_SCOPE,
                    )

                reopened = service.get_turn(
                    session_id=submitted.session_id,
                    turn_id=submitted.turn_id,
                )
                with closing(connect_database(database_path(service.app_home))) as connection:
                    lineage = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                        target_type="brane",
                        target_id=reopened.submitted_message_id,
                        relation_types=(CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                        limit=2,
                    )

                self.assertEqual(reopened.state, AgentSessionTurnState.RUNNING.value)
                self.assertIsNone(reopened.output_message_id)
                self.assertEqual(lineage, ())


if __name__ == "__main__":
    unittest.main()
