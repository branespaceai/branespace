from __future__ import annotations

import asyncio
import unittest
from contextlib import closing

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.agents.sessions import (
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.context.selection import read_context_selection
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AgentSessionTurnState,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from tests.integration.agents.session_workers.worker_fixtures import (
    _running,
    _worker,
    model_input_relations,
    run_until,
)
from tests.support.agents.runs.session_facts import (
    begin_canonical_agent_run,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    _append_competing_history_relation,
    _completed_turn_and_claimed_successor,
    _FailedAgentRunCommand,
    _OutcomeUnknownAgentRunCommand,
    _SuccessfulAgentRunCommand,
    create_and_submit,
    managed_session_service,
    restartable_session_service,
)


def _begin_run(service, claimed, *, key: str, text: str):
    return begin_canonical_agent_run(
        app_home=service.app_home,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=key,
        agent_provider_id=claimed.selection.agent_provider_id,
        model_provider_id=claimed.selection.model_provider_id,
        model_id=claimed.selection.model_id,
        execution_profile=claimed.execution_profile,
        request_payload={"schema_version": 1, "goal": [{"type": "text", "text": text}]},
    )


def _read_history(service, claimed, generation_id):
    return service.read_bounded_conversation_history(
        claimed=claimed,
        generation_id=generation_id,
        authority_revalidator=lambda _connection, _scope: None,
    )


def _response_payload(lifecycle, text: str):
    return {
        "schema_version": 1,
        "job_id": lifecycle.job_id,
        "run_id": lifecycle.run_id,
        "move_id": lifecycle.move_id,
        "output": [{"type": "text", "text": text}],
    }


class DurableAgentSessionWorkerTests(unittest.TestCase):
    def test_history_window_reuse_rejects_changed_participant_without_competing_row(self):
        from branespace.app.services.agents.conversations.contracts.identities import (
            CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
        )

        with managed_session_service() as (service, preset_id, preset_revision):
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
                _read_history(service, claimed, generation_id)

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
            with (
                self.subTest(corruption=corruption),
                managed_session_service() as (service, preset_id, preset_revision),
            ):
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
                    _read_history(service, claimed, generation_id)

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
        with restartable_session_service() as (service, preset_id, preset_revision, reopen):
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
                worker = _worker(service, command)
                async with _running(worker):
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=created.session.session_id,
                            turn_id=submitted.turn.turn_id,
                        )
                        if current.state == expected_state:
                            return
                        await asyncio.sleep(0.01)
                    self.fail(f"turn {suffix} did not reach {expected_state}")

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
                service = reopen()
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

    def test_worker_records_exact_lineage_when_finalization_is_outcome_unknown(
        self,
    ) -> None:
        with managed_session_service() as (service, preset_id, preset_revision):
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="worker-outcome-unknown-lineage",
            )
            command = _OutcomeUnknownAgentRunCommand(app_home=service.app_home)
            run_until(
                self,
                service,
                command,
                submitted,
                AgentSessionTurnState.OUTCOME_UNKNOWN,
                "durable session worker did not preserve the uncertain outcome",
            )
            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                lineage = model_input_relations(connection, reopened.submitted_message_id)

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


if __name__ == "__main__":
    unittest.main()
