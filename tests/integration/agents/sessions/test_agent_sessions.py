from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.sessions import (
    AgentSessionBusy,
    AgentSessionConflict,
    AgentSessionNotFound,
    AgentSessionService,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.statistics.repository import SQLiteNativeStatsRepository
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_EXECUTION_PROFILE,
    AgentSessionTurnState,
    new_worker_generation_id,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    OUTPUT_TOKENS,
    NativeStatsObservation,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION, PATH, route_app
from tests.support.agents.runs.session_facts import (
    begin_canonical_agent_run,
    finish_canonical_agent_run,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    CORE_PLUGIN_SOURCE_ROOT,
    configured_service,
    create_and_submit,
)
from tests.support.connections.sqlite_contention import held_read_snapshot


class DurableAgentSessionServiceTests(unittest.TestCase):
    def test_turn_token_usage_survives_restart_and_http_projection_without_reexecution(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, revision = configured_service(Path(tmpdir))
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
            restarted = AgentSessionService(
                app_home=service.app_home, plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,)
            )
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
        with tempfile.TemporaryDirectory() as tmpdir:
            service, _, _ = configured_service(Path(tmpdir))
            with (
                held_read_snapshot(service.app_home),
                patch("branespace.data_layer.sqlite.database.manager.DATABASE_BUSY_TIMEOUT_MS", 50),
            ):
                self.assertIsNone(service.claim_next_turn(generation_id=new_worker_generation_id()))

    def test_concurrent_queue_prechecks_still_claim_a_turn_only_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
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

    def test_ready_schema_is_verified_once_per_service_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            configured, _, _ = configured_service(Path(tmpdir))
            service = AgentSessionService(
                app_home=configured.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            with patch(
                "branespace.app.services.agents.sessions.personal.storage.select_core_storage",
                wraps=select_core_storage,
            ) as inspect:
                service.list_sessions()
                service.list_sessions()

        self.assertEqual(inspect.call_count, 1)

    def test_session_rename_archive_and_restore_survive_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, _, _ = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="metadata-create",
            )
            session_id = created.session.session_id
            renamed = service.rename_session(
                session_id=session_id,
                title="Production investigation",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="metadata-rename",
            )
            archived = service.archive_session(
                session_id=session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="metadata-archive",
            )

            reopened = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            visible = reopened.list_sessions()
            including_archived = reopened.list_sessions(include_archived=True)
            restored = reopened.restore_session(
                session_id=session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="metadata-restore",
            )

        self.assertEqual(renamed.session.title, "Production investigation")
        self.assertEqual(renamed.session.revision, 2)
        self.assertTrue(archived.session.archived)
        self.assertNotIn(session_id, {session.session_id for session in visible})
        self.assertEqual(including_archived[0].title, "Production investigation")
        self.assertTrue(including_archived[0].archived)
        self.assertFalse(restored.session.archived)
        self.assertEqual(restored.session.revision, 4)

    def test_permanent_deletion_requires_archive_and_removes_unshared_message_graph(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            shared_text = "The same local message content"
            session_ids: list[str] = []
            turn_ids: list[str] = []
            content_ids: list[str] = []
            for index in range(2):
                created = service.create_session(
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"delete-create-{index}",
                )
                session_id = created.session.session_id
                submitted = service.submit_turn(
                    session_id=session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=(shared_text,),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"delete-submit-{index}",
                ).turn
                if index == 0:
                    with self.assertRaisesRegex(
                        AgentSessionConflict,
                        "must be archived",
                    ):
                        service.delete_archived_session(
                            session_id=session_id,
                            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                            authority_scope=AUTHORITY_SCOPE,
                            idempotency_key="delete-active-rejected",
                        )
                    service.archive_session(
                        session_id=session_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key=f"delete-archive-{index}",
                    )
                    with self.assertRaisesRegex(
                        AgentSessionBusy,
                        "active turn",
                    ):
                        service.delete_archived_session(
                            session_id=session_id,
                            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                            authority_scope=AUTHORITY_SCOPE,
                            idempotency_key="delete-busy-rejected",
                        )
                    service.cancel_turn(
                        session_id=session_id,
                        turn_id=submitted.turn_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key=f"delete-cancel-{index}",
                    )
                else:
                    service.cancel_turn(
                        session_id=session_id,
                        turn_id=submitted.turn_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key=f"delete-cancel-{index}",
                    )
                    service.archive_session(
                        session_id=session_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key=f"delete-archive-{index}",
                    )
                session_ids.append(session_id)
                turn_ids.append(submitted.turn_id)

            with closing(connect_database(database_path(service.app_home))) as connection:
                content_ids = [
                    row["submitted_content_object_id"]
                    for row in connection.execute(
                        "SELECT submitted_content_object_id "
                        "FROM conversation_agent_turns WHERE turn_id IN (?, ?) "
                        "ORDER BY accepted_event_sequence",
                        tuple(turn_ids),
                    ).fetchall()
                ]

            self.assertEqual(content_ids[0], content_ids[1])
            objects = LocalObjectStore(root=service.app_home / "objects")
            content_id = ObjectId(content_ids[0])
            self.assertTrue(objects.exists(content_id))

            first = service.delete_archived_session(
                session_id=session_ids[0],
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="delete-first",
            )
            duplicate = service.delete_archived_session(
                session_id=session_ids[0],
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="delete-first",
            )
            self.assertTrue(objects.exists(content_id))
            with self.assertRaises(AgentSessionNotFound):
                service.get_session(session_id=session_ids[0])

            second = service.delete_archived_session(
                session_id=session_ids[1],
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="delete-second",
            )

            with closing(connect_database(database_path(service.app_home))) as connection:
                deleted_events = connection.execute(
                    "SELECT COUNT(*) FROM events WHERE event_type = ?",
                    (AGENT_SESSION_DELETED_EVENT_TYPE,),
                ).fetchone()[0]
                remaining_owned_branes = connection.execute(
                    "SELECT COUNT(*) FROM branes WHERE id IN (?, ?, ?, ?)",
                    (*session_ids, *turn_ids),
                ).fetchone()[0]
                pending_cleanup = connection.execute(
                    "SELECT COUNT(*) FROM conversation_agent_session_content_deletions"
                ).fetchone()[0]

            self.assertFalse(first.duplicate)
            self.assertFalse(first.content_cleanup_pending)
            self.assertTrue(duplicate.duplicate)
            self.assertFalse(second.content_cleanup_pending)
            self.assertFalse(objects.exists(content_id))
            self.assertEqual(service.list_sessions(include_archived=True), ())
            self.assertEqual(deleted_events, 2)
            self.assertEqual(remaining_owned_branes, 0)
            self.assertEqual(pending_cleanup, 0)

    def test_permanent_deletion_commits_and_retries_interrupted_content_cleanup(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="delete-cleanup-retry",
            )
            service.cancel_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="delete-cleanup-cancel",
            )
            service.archive_session(
                session_id=submitted.session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="delete-cleanup-archive",
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                content_id = ObjectId(
                    connection.execute(
                        "SELECT submitted_content_object_id "
                        "FROM conversation_agent_turns WHERE turn_id = ?",
                        (submitted.turn_id,),
                    ).fetchone()[0]
                )
            objects = LocalObjectStore(root=service.app_home / "objects")

            with patch.object(LocalObjectStore, "delete", side_effect=OSError("busy")):
                deleted = service.delete_archived_session(
                    session_id=submitted.session_id,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="delete-cleanup-confirmed",
                )

            self.assertTrue(deleted.content_cleanup_pending)
            self.assertTrue(objects.exists(content_id))
            with self.assertRaises(AgentSessionNotFound):
                service.get_session(session_id=submitted.session_id)

            reopened = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            self.assertEqual(reopened.reconcile_pending_content_deletions(), 0)
            self.assertFalse(objects.exists(content_id))

    def test_queued_cancellation_is_terminal_idempotent_and_never_dispatched(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="queued-cancel",
            )
            cancelled = service.cancel_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="queued-cancel-command",
            )
            duplicate = service.cancel_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="queued-cancel-command",
            )
            claimed = service.claim_next_turn(generation_id=new_worker_generation_id())

        self.assertEqual(cancelled.turn.state, AgentSessionTurnState.CANCELLED.value)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.turn_id, submitted.turn_id)
        self.assertIsNone(claimed)

    def test_restart_marks_cancellation_requested_turn_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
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
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="cancel-restart-command",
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
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="create-session-1",
            )
            duplicate_session = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="create-session-1",
            )
            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Keep working after I close the browser.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="submit-turn-1",
            )
            duplicate_turn = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Keep working after I close the browser.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="submit-turn-1",
            )
            with self.assertRaises(AgentSessionBusy):
                service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=("A concurrent turn must not overtake it.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="submit-turn-2",
                )

            reopened_service = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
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
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            first = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="first",
            )
            generation_id = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation_id)
            self.assertIsNotNone(claimed)

            restarted = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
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

    def test_completed_legacy_turn_is_eligible_for_new_history_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="legacy-history-create",
            )
            with (
                patch(
                    "branespace.app.services.agents.sessions.personal.submission.AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE",
                    AGENT_SESSION_EXECUTION_PROFILE,
                ),
                patch(
                    "branespace.app.services.agents.sessions.personal.submission.SELECTED_SINGLE_MOVE_PROFILES",
                    (AGENT_SESSION_EXECUTION_PROFILE,),
                ),
            ):
                legacy = service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=("Legacy question",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="legacy-history-first",
                )

            self.assertEqual(legacy.turn.state, AgentSessionTurnState.QUEUED.value)
            with closing(connect_database(database_path(service.app_home))) as connection:
                queued_profile = connection.execute(
                    "SELECT execution_profile FROM conversation_agent_turns "
                    "WHERE turn_id = ? AND state = 'queued'",
                    (legacy.turn.turn_id,),
                ).fetchone()["execution_profile"]
            self.assertEqual(queued_profile, AGENT_SESSION_EXECUTION_PROFILE)
            legacy_generation_id = new_worker_generation_id()
            legacy_claimed = service.claim_next_turn(
                generation_id=legacy_generation_id,
            )
            self.assertIsNotNone(legacy_claimed)
            assert legacy_claimed is not None
            self.assertEqual(
                legacy_claimed.execution_profile,
                AGENT_SESSION_EXECUTION_PROFILE,
            )
            with self.assertRaisesRegex(
                AgentSessionConflict,
                "conversation history is unavailable for this execution profile",
            ):
                service.read_bounded_conversation_history(
                    claimed=legacy_claimed,
                    generation_id=legacy_generation_id,
                    authority_revalidator=lambda _connection, _scope: None,
                )

            fixture = begin_canonical_agent_run(
                app_home=service.app_home,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=f"agent-session-turn-{legacy_claimed.turn_id}",
                agent_provider_id=legacy_claimed.selection.agent_provider_id,
                model_provider_id=legacy_claimed.selection.model_provider_id,
                model_id=legacy_claimed.selection.model_id,
                execution_profile=legacy_claimed.execution_profile,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "Legacy question"}],
                },
            )
            result = finish_canonical_agent_run(fixture, outcome="completed")
            lifecycle = result.lifecycle
            completed = service.complete_turn(
                claimed=legacy_claimed,
                generation_id=legacy_generation_id,
                response_payload={
                    "schema_version": 1,
                    "job_id": lifecycle.job_id,
                    "run_id": lifecycle.run_id,
                    "move_id": lifecycle.move_id,
                    "output": [{"type": "text", "text": "Legacy answer"}],
                },
                agent_run_invocation_id=result.invocation_id,
                model_invocation_terminal_event_id=result.model_terminal_event_id,
                agent_run_authority_scope=AUTHORITY_SCOPE,
            )
            restarted = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            restarted.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Current question",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="legacy-history-successor",
            )
            successor_generation_id = new_worker_generation_id()
            successor_claimed = restarted.claim_next_turn(
                generation_id=successor_generation_id,
            )
            self.assertIsNotNone(successor_claimed)
            assert successor_claimed is not None
            history = restarted.read_bounded_conversation_history(
                claimed=successor_claimed,
                generation_id=successor_generation_id,
                authority_revalidator=lambda _connection, _scope: None,
            )

        self.assertEqual(completed.execution_profile, AGENT_SESSION_EXECUTION_PROFILE)
        self.assertEqual(
            successor_claimed.execution_profile,
            AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
        )
        self.assertEqual(
            tuple((message.role, message.text_blocks) for message in history.messages),
            (
                ("user", ("Legacy question",)),
                ("assistant", ("Legacy answer",)),
            ),
        )


if __name__ == "__main__":
    unittest.main()
