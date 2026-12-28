from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.sessions import (
    AgentSessionBusy,
    AgentSessionNotFound,
    AgentSessionService,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.statistics.repository import SQLiteNativeStatsRepository
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AgentSessionTurnState,
    new_worker_generation_id,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    OUTPUT_TOKENS,
    NativeStatsObservation,
)
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION, PATH, route_app
from tests.support.agents.runs.session_facts import (
    begin_canonical_agent_run,
    finish_canonical_agent_run,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    configured_service,
    create_and_submit,
    managed_session_service,
    restartable_session_service,
)


def _http_command(key: str) -> dict[str, str]:
    return dict(
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=key,
    )


class DurableAgentSessionServiceTests(unittest.TestCase):
    def test_turn_token_usage_survives_restart_and_http_projection_without_reexecution(self):
        with restartable_session_service() as (service, preset_id, revision, reopen):
            submitted = create_and_submit(
                service, preset_id=preset_id, preset_revision=revision, suffix="usage"
            )
            generation = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation)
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
                    "goal": [{"type": "text", "text": "Count usage"}],
                },
            )
            history = service.read_bounded_conversation_history(
                claimed=claimed,
                generation_id=generation,
                authority_revalidator=lambda _connection, _scope: None,
            )
            result = finish_canonical_agent_run(fixture, outcome="completed")
            repo = SQLiteNativeStatsRepository(database_path(service.app_home))
            repo.record(
                NativeStatsObservation(
                    result.child_model_invocation_id,
                    claimed.selection.agent_provider_plugin_id,
                    "model.infer",
                    claimed.selection.model_provider_id,
                    claimed.selection.model_provider_plugin_id,
                    {INPUT_TOKENS: 321, OUTPUT_TOKENS: 45},
                )
            )
            service.complete_turn(
                claimed=claimed,
                generation_id=generation,
                response_payload={
                    "schema_version": 1,
                    "job_id": result.lifecycle.job_id,
                    "run_id": result.lifecycle.run_id,
                    "move_id": result.lifecycle.move_id,
                    "output": [{"type": "text", "text": "Completed answer"}],
                },
                agent_run_invocation_id=result.invocation_id,
                model_invocation_terminal_event_id=result.model_terminal_event_id,
                model_input_message_ids=tuple(message.message_id for message in history.messages),
                agent_run_authority_scope=AUTHORITY_SCOPE,
            )
            restarted = reopen()
            restored = restarted.get_turn(
                session_id=submitted.session_id, turn_id=submitted.turn_id
            )
            self.assertEqual(restored.token_usage.total_tokens, 366)
            with patch.object(
                SQLiteNativeStatsRepository, "read_agent_runs", wraps=repo.read_agent_runs
            ) as read:
                page = restarted.get_session(session_id=submitted.session_id)
                self.assertEqual(page.turns[0].token_usage, restored.token_usage)
                read.assert_called_once()
            with TestClient(
                route_app(AppAgentSessionEndpoint(service=restarted, worker=None))
            ) as client:
                response = client.get(
                    f"{PATH}/{submitted.session_id}/turns/{submitted.turn_id}",
                    headers=AUTHORIZATION,
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(
                    response.json()["token_usage"],
                    {
                        "input_tokens": 321,
                        "output_tokens": 45,
                        "total_tokens": 366,
                        "model_calls": 1,
                        "reported_calls": 1,
                        "unreported_calls": 0,
                    },
                )
                with patch.object(
                    SQLiteNativeStatsRepository,
                    "read_agent_runs",
                    side_effect=sqlite3.OperationalError("private detail"),
                ):
                    unavailable = client.get(
                        f"{PATH}/{submitted.session_id}", headers=AUTHORIZATION
                    )
                self.assertEqual(unavailable.status_code, 200, unavailable.text)
                self.assertIsNone(unavailable.json()["turns"][0]["token_usage"])
                self.assertEqual(
                    unavailable.json()["turns"][0]["output_text_blocks"], ["Completed answer"]
                )
                self.assertNotIn("private detail", unavailable.text)

    def test_idle_claim_does_not_acquire_a_writer_lock(self) -> None:
        with (
            managed_session_service() as (service, _, _),
            closing(connect_existing_database(database_path(service.app_home))) as writer,
        ):
            writer.execute("BEGIN IMMEDIATE")
            self.assertIsNone(service.claim_next_turn(generation_id=new_worker_generation_id()))
            self.assertIsNone(service.poll_next_turn(generation_id=new_worker_generation_id()))

    def test_concurrent_queue_prechecks_still_claim_a_turn_only_once(self) -> None:
        with managed_session_service() as (service, preset_id, preset_revision):
            submitted = create_and_submit(
                service, preset_id=preset_id, preset_revision=preset_revision, suffix="claim-race"
            )
            barrier = threading.Barrier(2)
            original = SQLiteAgentSessionTurnStore.next_queued

            def next_queued(store):
                result = original(store)
                if not store._connection.in_transaction:
                    barrier.wait(timeout=2)
                return result

            with (
                patch.object(SQLiteAgentSessionTurnStore, "next_queued", next_queued),
                ThreadPoolExecutor(max_workers=2) as workers,
            ):
                results = list(
                    workers.map(
                        lambda _: service.claim_next_turn(generation_id=new_worker_generation_id()),
                        range(2),
                    )
                )
            claimed = [result for result in results if result is not None]
            self.assertEqual(len(claimed), 1)
            self.assertEqual(claimed[0].turn_id, submitted.turn_id)
            self.assertEqual(claimed[0].state, AgentSessionTurnState.RUNNING)

    def test_session_rename_archive_and_restore_survive_reopen(self) -> None:
        with restartable_session_service() as (service, _, _, reopen):
            created = service.create_session(**_http_command("metadata-create"))
            session_id = created.session.session_id
            renamed = service.rename_session(
                session_id=session_id,
                title="Production investigation",
                **_http_command("metadata-rename"),
            )
            archived = service.archive_session(
                session_id=session_id, **_http_command("metadata-archive")
            )

            reopened = reopen()
            visible = reopened.list_sessions()
            including_archived = reopened.list_sessions(include_archived=True)
            restored = reopened.restore_session(
                session_id=session_id, **_http_command("metadata-restore")
            )

        self.assertEqual(renamed.session.title, "Production investigation")
        self.assertEqual(renamed.session.revision, 2)
        self.assertTrue(archived.session.archived)
        self.assertNotIn(session_id, {session.session_id for session in visible})
        self.assertEqual(including_archived[0].title, "Production investigation")
        self.assertTrue(including_archived[0].archived)
        self.assertFalse(restored.session.archived)
        self.assertEqual(restored.session.revision, 4)

    def test_permanent_deletion_commits_and_retries_interrupted_content_cleanup(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            resources.callback(service.close)
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="delete-cleanup-retry",
            )
            service.cancel_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
                **_http_command("delete-cleanup-cancel"),
            )
            service.archive_session(
                session_id=submitted.session_id, **_http_command("delete-cleanup-archive")
            )
            objects = LocalObjectStore(root=service.app_home / "objects")
            body = message_content_bytes_from_text_blocks(submitted.submitted_text_blocks)
            content_id = objects.put(body).object_id

            with patch.object(LocalObjectStore, "delete", side_effect=OSError("busy")) as remove:
                deleted = service.delete_archived_session(
                    session_id=submitted.session_id, **_http_command("delete-cleanup-confirmed")
                )

            remove.assert_called_once_with(content_id)
            self.assertTrue(deleted.content_cleanup_pending)
            self.assertTrue(objects.exists(content_id))
            with self.assertRaises(AgentSessionNotFound):
                service.get_session(session_id=submitted.session_id)

            resources.close()
            with closing(
                AgentSessionService(app_home=service.app_home, plugin_source_roots=())
            ) as reopened:
                self.assertEqual(reopened.reconcile_pending_content_deletions(), 0)
            self.assertFalse(objects.exists(content_id))

    def test_restart_marks_cancellation_requested_turn_outcome_unknown(self) -> None:
        with managed_session_service() as (service, preset_id, preset_revision):
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="cancel-restart",
            )
            generation_id = new_worker_generation_id()
            self.assertIsNotNone(service.claim_next_turn(generation_id=generation_id))
            requested = service.cancel_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
                **_http_command("cancel-restart-command"),
            )
            recovered = service.reconcile_interrupted_turns()
            current = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(
            requested.turn.state,
            AgentSessionTurnState.CANCELLATION_REQUESTED.value,
        )
        self.assertEqual(recovered.outcome_unknown_turn_ids, (submitted.turn_id,))
        self.assertEqual(current.state, AgentSessionTurnState.OUTCOME_UNKNOWN.value)

    def test_acceptance_is_idempotent_busy_safe_and_restart_readable(self) -> None:
        with restartable_session_service() as (service, preset_id, preset_revision, reopen):
            create_request = _http_command("create-session-1")
            created = service.create_session(**create_request)
            duplicate_session = service.create_session(**create_request)
            turn = dict(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
            )
            submit_request = dict(
                **turn,
                text_blocks=("Keep working after I close the browser.",),
                **_http_command("submit-turn-1"),
            )
            submitted = service.submit_turn(**submit_request)
            duplicate_turn = service.submit_turn(**submit_request)
            with self.assertRaises(AgentSessionBusy):
                service.submit_turn(
                    **turn,
                    text_blocks=("A concurrent turn must not overtake it.",),
                    **_http_command("submit-turn-2"),
                )

            reopened_service = reopen()
            reopened = reopened_service.get_session(session_id=created.session.session_id)
            reopened_claim = reopened_service.claim_next_turn(
                generation_id=new_worker_generation_id()
            )

        self.assertFalse(created.duplicate)
        self.assertTrue(duplicate_session.duplicate)
        self.assertEqual(duplicate_session.session.session_id, created.session.session_id)
        self.assertFalse(submitted.duplicate)
        self.assertTrue(duplicate_turn.duplicate)
        self.assertEqual(duplicate_turn.turn.turn_id, submitted.turn.turn_id)
        self.assertEqual(reopened.summary.turn_count, 1)
        self.assertEqual(reopened.turns[0].state, AgentSessionTurnState.QUEUED.value)
        self.assertIsNotNone(reopened_claim)
        assert reopened_claim is not None
        self.assertEqual(
            reopened_claim.execution_profile,
            AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
        )
        self.assertEqual(
            reopened.turns[0].submitted_text_blocks,
            ("Keep working after I close the browser.",),
        )

    def test_restart_marks_dispatched_unknown_but_preserves_queued_work(self) -> None:
        with restartable_session_service() as (service, preset_id, preset_revision, reopen):
            first = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="first",
            )
            generation_id = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation_id)
            self.assertIsNotNone(claimed)

            restarted = reopen()
            recovered = restarted.reconcile_interrupted_turns()
            view = restarted.get_turn(
                session_id=first.session_id,
                turn_id=first.turn_id,
            )
            second = create_and_submit(
                restarted,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="second",
            )
            queued = restarted.get_turn(
                session_id=second.session_id,
                turn_id=second.turn_id,
            )

        self.assertEqual(recovered.outcome_unknown_turn_ids, (first.turn_id,))
        self.assertEqual(view.state, AgentSessionTurnState.OUTCOME_UNKNOWN.value)
        self.assertEqual(view.reason_code, "process_generation_lost")
        self.assertEqual(queued.state, AgentSessionTurnState.QUEUED.value)


if __name__ == "__main__":
    unittest.main()
