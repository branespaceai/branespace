"""Real canonical Agent histories remain inspectable without request capture."""

from __future__ import annotations

import json
import unittest
from contextlib import ExitStack, closing
from threading import Event, Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.debugging import history
from branespace.app.services.agents.debugging.attribution import capture_profile_coordinates
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnState,
)
from tests.integration.agents.function_tool_approval.inspection import (
    test_turn_inspection as turn_fixture,
)
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.runs.sequential.execution.test_currentness import _currentness_harness
from tests.support.substrate.home import sqlite_storage_provider


def _sqlite_profile_runs(home, profile):
    return history.recent_profile_runs(
        home, profile, storage_provider=sqlite_storage_provider(home)
    )


def _sqlite_model_round(home, profile, move_id):
    return history.profile_model_round(
        home, profile, move_id, storage_provider=sqlite_storage_provider(home)
    )


class AgentDebugHistoryTests(unittest.TestCase):
    def capture_coordinates(self, home, **values):
        with sqlite_storage_provider(home).session(readonly=True) as storage:
            return capture_profile_coordinates(storage=storage, **values)

    def function_run(self, *, tools=False):
        fixture = turn_fixture.FunctionToolTurnInspectionTests()
        fixture.addCleanup = self.enterContext(ExitStack()).callback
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
        foreign = "preset_" + "f" * 32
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
            (run,) = _sqlite_profile_runs(home, profile)
            (model,) = run["rounds"]
            selected = _sqlite_model_round(home, profile, model["move_id"])
            self.assertEqual(selected["round"], model)
            self.assertEqual(selected["profile_revision"], fixture.turn.selection.preset_revision)
            self.assertEqual(_sqlite_profile_runs(home, foreign), ())
            self.assertIsNone(_sqlite_model_round(home, foreign, model["move_id"]))
            self.assertIsNone(_sqlite_model_round(home, profile, str(uuid4())))
        self.assertFalse(run["rounds_limited"])
        self.assertEqual((model["ordinal"], model["sequence"], model["state"]), (1, 1, "completed"))
        self.assertEqual(model["selection"]["move_id"], model["move_id"])
        self.assertFalse(model["metadata"]["payload_persisted"])
        self.assertNotIn("private model response", json.dumps(run))
        self.assertNotIn("private collection result", json.dumps(run))

        with self.subTest("tampered preset cannot relabel history"):
            with closing(connect_existing_database(database_path(home))) as connection:
                connection.execute(
                    "UPDATE conversation_agent_turns SET preset_id = ? WHERE turn_id = ?",
                    (foreign, fixture.turn.turn_id),
                )
            self.assertEqual(_sqlite_profile_runs(home, profile), ())
            with self.assertRaisesRegex(
                history.AgentDebugHistoryUnavailable, "^agent_debug_history_unavailable$"
            ):
                _sqlite_profile_runs(home, foreign)

    def test_limit_marks_actual_omission_and_selected_move_cannot_escape_prefix(self):
        _, home, profile = self.function_run(tools=True)
        (complete,) = _sqlite_profile_runs(home, profile)
        self.assertEqual(len(complete["rounds"]), 2)
        self.assertEqual(history.MAX_DEBUG_MOVES, 256)
        with (
            patch.object(history, "MAX_DEBUG_MOVES", 1),
        ):
            (limited,) = _sqlite_profile_runs(home, profile)
            self.assertTrue(limited["rounds_limited"])
            self.assertEqual(len(limited["rounds"]), 1)
            self.assertIsNone(_sqlite_model_round(home, profile, complete["rounds"][-1]["move_id"]))
        for limit in (True, 0, 21):
            with self.assertRaises(history.AgentDebugHistoryUnavailable):
                history.recent_profile_runs(
                    home, profile, limit=limit, storage_provider=sqlite_storage_provider(home)
                )

    def test_inspection_snapshot_defers_concurrent_commit_until_read_completion(self):
        _, home, profile = self.function_run()
        expected = _sqlite_profile_runs(home, profile)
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
                self.assertEqual(_sqlite_profile_runs(home, profile), expected)
        finally:
            for thread in threads:
                thread.join(2)
        self.assertTrue(completed.is_set())
        self.assertEqual(errors, [])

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
