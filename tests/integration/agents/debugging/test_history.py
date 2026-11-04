"""Real canonical Agent histories remain inspectable without request capture."""

from __future__ import annotations

import json
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.debugging import history
from branespace.app.services.agents.debugging.attribution import capture_profile_coordinates
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
    AgentSessionTurnState,
    turn_event_payload,
)
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
from tests.integration.agents.function_tool_approval.inspection import (
    test_turn_inspection as turn_fixture,
)
from tests.integration.agents.function_tool_approval.inspection.test_turn_inspection import (
    queued_and_running_turn,
    stamp,
)
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.runs.sequential.execution.test_currentness import _currentness_harness
from tests.integration.agents.runs.sequential.http.test_sqlite_metadata import (
    _http_running_lifecycle,
)
from tests.support.substrate.home import sqlite_storage_provider


class AgentDebugHistoryTests(unittest.TestCase):
    def capture_coordinates(self, home, **values):
        with sqlite_storage_provider(home).session(readonly=True) as storage:
            return capture_profile_coordinates(storage=storage, **values)

    def function_run(self, *, tools=False):
        fixture = turn_fixture.FunctionToolTurnInspectionTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        if tools:
            fixture.launch_turn()
        else:
            fixture.f.arrange_profile()
            fixture.f.source.set_response(FINAL)
            fixture.turn = execute_function_tool_cli_turn(fixture.f.consume())
        self.assertIs(fixture.turn.state, AgentSessionTurnState.COMPLETED)
        return fixture, fixture.f.home, fixture.turn.selection.preset_id

    def test_actual_model_round_survives_without_capture_and_is_profile_scoped(self):
        fixture, home, profile = self.function_run()
        with (
            patch(
                "branespace.bootstrap.adapters.object_store.local.store.LocalObjectStore.get",
                side_effect=AssertionError,
            ),
            patch(
                "branespace.bootstrap.adapters.object_store.local.store.LocalObjectStore.get_bounded",
                side_effect=AssertionError,
            ),
        ):
            (run,) = history.recent_profile_runs(
                home, profile, storage_provider=sqlite_storage_provider(home)
            )
            (model,) = run["rounds"]
            selected = history.profile_model_round(
                home, profile, model["move_id"], storage_provider=sqlite_storage_provider(home)
            )
            self.assertEqual(selected["round"], model)
            self.assertEqual(selected["profile_revision"], fixture.turn.selection.preset_revision)
            self.assertEqual(
                history.recent_profile_runs(
                    home, "preset_" + "f" * 32, storage_provider=sqlite_storage_provider(home)
                ),
                (),
            )
            self.assertIsNone(
                history.profile_model_round(
                    home,
                    "preset_" + "f" * 32,
                    model["move_id"],
                    storage_provider=sqlite_storage_provider(home),
                )
            )
            self.assertIsNone(
                history.profile_model_round(
                    home, profile, str(uuid4()), storage_provider=sqlite_storage_provider(home)
                )
            )
        self.assertFalse(run["rounds_limited"])
        self.assertEqual((model["ordinal"], model["sequence"], model["state"]), (1, 1, "completed"))
        self.assertEqual(model["selection"]["move_id"], model["move_id"])
        self.assertFalse(model["metadata"]["payload_persisted"])
        self.assertNotIn("private model response", json.dumps(run))
        self.assertNotIn("private collection result", json.dumps(run))

    def test_limit_marks_actual_omission_and_selected_move_cannot_escape_prefix(self):
        _, home, profile = self.function_run(tools=True)
        (complete,) = history.recent_profile_runs(
            home, profile, storage_provider=sqlite_storage_provider(home)
        )
        self.assertEqual(len(complete["rounds"]), 2)
        self.assertEqual(history.MAX_DEBUG_MOVES, 256)
        with (
            patch.object(history, "MAX_DEBUG_MOVES", 1),
        ):
            (limited,) = history.recent_profile_runs(
                home, profile, storage_provider=sqlite_storage_provider(home)
            )
            self.assertTrue(limited["rounds_limited"])
            self.assertEqual(len(limited["rounds"]), 1)
            self.assertIsNone(
                history.profile_model_round(
                    home,
                    profile,
                    complete["rounds"][-1]["move_id"],
                    storage_provider=sqlite_storage_provider(home),
                )
            )
        for limit in (True, 0, 21):
            with self.assertRaises(history.AgentDebugHistoryUnavailable):
                history.recent_profile_runs(
                    home, profile, limit=limit, storage_provider=sqlite_storage_provider(home)
                )

    def test_canonical_profile_tamper_cannot_relabel_another_profiles_history(self):
        fixture, home, profile = self.function_run()
        with closing(connect_existing_database(database_path(home))) as connection:
            connection.execute(
                "UPDATE conversation_agent_turns SET preset_id = ? WHERE turn_id = ?",
                ("preset_" + "f" * 32, fixture.turn.turn_id),
            )
        self.assertEqual(
            history.recent_profile_runs(
                home, profile, storage_provider=sqlite_storage_provider(home)
            ),
            (),
        )
        with self.assertRaisesRegex(
            history.AgentDebugHistoryUnavailable, "^agent_debug_history_unavailable$"
        ):
            history.recent_profile_runs(
                home, "preset_" + "f" * 32, storage_provider=sqlite_storage_provider(home)
            )

    def test_inspection_snapshot_defers_concurrent_commit_until_read_completion(self):
        _, home, profile = self.function_run()
        expected = history.recent_profile_runs(
            home, profile, storage_provider=sqlite_storage_provider(home)
        )
        original = history.inspect_function_tool_run_in_storage
        attempted, completed, errors, threads = Event(), Event(), [], []

        def write():
            try:
                with closing(connect_existing_database(database_path(home))) as writer:
                    attempted.set()
                    SQLiteEventStore(writer).append(
                        event_type="fixture.debug.concurrent",
                        actor_id="fixture",
                        source="fixture",
                        payload={},
                    )
            except Exception as error:
                errors.append(error)
            finally:
                completed.set()

        def inspect(storage, **values):
            storage.require_coherent_read()
            thread = Thread(target=write)
            threads.append(thread)
            thread.start()
            self.assertTrue(attempted.wait(1))
            self.assertFalse(completed.wait(0.03))
            return original(storage, **values)

        try:
            with patch.object(history, "inspect_function_tool_run_in_storage", side_effect=inspect):
                self.assertEqual(
                    history.recent_profile_runs(
                        home, profile, storage_provider=sqlite_storage_provider(home)
                    ),
                    expected,
                )
        finally:
            for thread in threads:
                thread.join(2)
        self.assertTrue(completed.is_set())
        self.assertEqual(errors, [])

    def test_ordinary_sequential_unknown_run_uses_existing_metadata_inspector(self):
        with _currentness_harness() as harness:
            turn = queued_and_running_turn(harness.app_home, harness.claim.binding.payload)
            with (
                closing(connect_existing_database(database_path(harness.app_home))) as connection,
                SQLiteUnitOfWork(connection).transaction(),
            ):
                event = SQLiteEventStore(connection).append(
                    event_type=AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
                    actor_id="local.node.operator",
                    source=AGENT_SESSION_TURN_EVENT_SOURCE,
                    payload=turn_event_payload(
                        {
                            "turn_id": turn.turn_id,
                            "conversation_id": turn.conversation_id,
                            "job_id": harness.claim.job.id,
                            "run_id": harness.claim.run.id,
                        }
                    ),
                )
                SQLiteAgentSessionTurnStore(connection).mark_terminal(
                    turn_id=turn.turn_id,
                    expected_revision=turn.revision,
                    state=AgentSessionTurnState.OUTCOME_UNKNOWN,
                    event_id=event.id,
                    event_sequence=event.sequence,
                    reason_code="execution_outcome_unknown",
                    reason="Fixture interrupted run.",
                    timestamp=stamp(),
                    agent_run_invocation_id=harness.claim.job.payload["invocation_id"],
                    job_id=harness.claim.job.id,
                    run_id=harness.claim.run.id,
                    move_id=None,
                )
            (run,) = history.recent_profile_runs(
                harness.app_home,
                turn.selection.preset_id,
                storage_provider=sqlite_storage_provider(harness.app_home),
            )
            self.assertEqual(
                (run["job_id"], run["run_id"]), (harness.claim.job.id, harness.claim.run.id)
            )
            self.assertEqual(run["rounds"], [])
            self.assertFalse(run["rounds_limited"])
            with closing(connect_existing_database(database_path(harness.app_home))) as connection:
                forged = SQLiteEventStore(connection).append(
                    event_type="fixture.claimed_turn",
                    actor_id="fixture",
                    source="fixture",
                    payload=event.payload,
                )
                connection.execute(
                    "UPDATE conversation_agent_turns SET latest_event_id = ?, latest_event_sequence = ? "
                    "WHERE turn_id = ?",
                    (forged.id, forged.sequence, turn.turn_id),
                )
            with self.assertRaises(history.AgentDebugHistoryUnavailable):
                history.recent_profile_runs(
                    harness.app_home,
                    turn.selection.preset_id,
                    storage_provider=sqlite_storage_provider(harness.app_home),
                )

    def test_unproven_capture_coordinates_are_absent_not_caller_authored(self):
        with _currentness_harness() as harness:
            self.assertIsNone(
                self.capture_coordinates(
                    harness.app_home,
                    job=harness.claim.job,
                    authority_scope="unrelated",
                    run_id=harness.claim.run.id,
                    turn_id=str(uuid4()),
                )
            )

    def test_active_ordinary_run_uses_exact_early_link_before_turn_settlement(self):
        with TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = _http_running_lifecycle(Path(temporary).resolve(), resources=resources)
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                job = SQLiteRuntimeStore(connection).get_job(arranged.job_id)
            # The existing primitive turn fixture defaults to CLI. Supply HTTP
            # origin at its creation boundary, matching this actual HTTP Run.
            presenter_id = str(uuid4())
            record_type = turn_fixture.AgentSessionTurnRecord
            event_payload = turn_fixture.turn_event_payload

            def record(**values):
                return record_type(
                    **(
                        values
                        | {"command_origin": "local.http", "web_presenter_session_id": presenter_id}
                    )
                )

            def payload(values):
                return event_payload(
                    values
                    | (
                        {"command_origin": "local.http", "web_presenter_session_id": presenter_id}
                        if "command_origin" in values
                        else {}
                    )
                )

            with (
                patch.object(turn_fixture, "AgentSessionTurnRecord", side_effect=record),
                patch.object(turn_fixture, "turn_event_payload", side_effect=payload),
            ):
                turn = queued_and_running_turn(arranged.app_home, job.payload["binding"])
            self.assertIsNone(turn.job_id)
            self.assertIsNone(turn.run_id)
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                SQLiteCommandIdempotencyRegistry(connection).reserve(
                    scope=CommandIdempotencyScope(
                        command_name="kernel.agent_runs.invoke",
                        command_origin="local.http",
                        authority_scope=arranged.authority_scope,
                        profile_namespace="agent.run.sequential.trusted_host.v1",
                    ),
                    idempotency_key=f"conversation-turn-{turn.turn_id}",
                    request_digest="sha256:" + "1" * 64,
                    selected_provider_id=None,
                    invocation_id=arranged.invocation_id,
                    now="2026-09-30T12:00:00Z",
                    expires_at="2026-10-01T12:00:00Z",
                )
                coordinates = self.capture_coordinates(
                    arranged.app_home,
                    job=job,
                    authority_scope=arranged.authority_scope,
                    run_id=arranged.run_id,
                    turn_id=turn.turn_id,
                )
                self.assertEqual(
                    coordinates,
                    {
                        "preset_id": turn.selection.preset_id,
                        "preset_revision": turn.selection.preset_revision,
                        "session_id": turn.conversation_id,
                        "turn_id": turn.turn_id,
                    },
                )
                self.assertIsNone(
                    self.capture_coordinates(
                        arranged.app_home,
                        job=job,
                        authority_scope="app_home:/unrelated",
                        run_id=arranged.run_id,
                        turn_id=turn.turn_id,
                    )
                )
            (run,) = history.recent_profile_runs(
                arranged.app_home,
                turn.selection.preset_id,
                storage_provider=sqlite_storage_provider(arranged.app_home),
            )
            self.assertEqual((run["job_id"], run["run_id"]), (arranged.job_id, arranged.run_id))
            self.assertEqual(run["rounds"], [])
