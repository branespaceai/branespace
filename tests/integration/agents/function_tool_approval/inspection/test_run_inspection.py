"""Actual function-tool Run history through the additive inspection boundary."""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.governance.connections.network.policy import (
    RemoteNetworkPolicyUnavailable,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.runtime import MOVE_STATE_CHANGED_EVENT_TYPE
from tests.integration.agents.function_tool_approval.worker import test_terminalization as fixture
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.support.extensions.mcp_gateway import reply
from tests.support.substrate.home import sqlite_storage_provider


class FunctionToolRunInspectionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolTerminalizationTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def read(self, **values):
        h = self.f.f.h
        return inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(h.home), home=h.home, job_id=h.job.id, **values
        )

    def complete(self, provider_result):
        terminal = self.f.terminalizer().terminalize_success(
            **self.f.terminal_values(), provider_result=provider_result
        )
        self.assertEqual(terminal.state, "succeeded")
        return terminal

    def test_completed_tool_run_has_distinct_schema_and_causal_move_page(self):
        provider_result, _, seen = self.f.h.execute()
        self.assertEqual(len(seen), 1)
        values = self.f.terminal_values()
        terminal = self.f.terminalizer().terminalize_success(
            **values, provider_result=provider_result
        )
        self.assertEqual(terminal.state, "succeeded")
        from branespace.app.services.agents.runs.function_tools.inspection.runs import (
            _inspect_rows,
            _validate_move,
            inspect_function_tool_run,
        )
        from branespace.data_layer.sqlite.agents.delegations.function_tool_inspection import (
            SQLiteFunctionToolRunReader,
        )
        from branespace.data_layer.sqlite.database.manager import database_path
        from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
        from tests.support.agents.storage_inspection.runs import (
            SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
        )

        h = self.f.f.h
        reader = SQLiteFunctionToolRunReader(
            database_path=database_path(h.home), vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY
        )
        with sqlite_read_snapshot(h.connection):
            rows = reader._read(
                h.connection,
                job_id=h.job.id,
                after_sequence=1,
                page_limit=1,
                validate_move=_validate_move,
            )
            self.assertEqual(_inspect_rows(rows)["classification"], "completed")
        result = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(h.home),
            home=h.home,
            job_id=h.job.id,
            after_sequence=1,
            page_limit=1,
        )
        self.assertEqual(result["schema_id"], "agent.run.sequential.function_tool_inspection.v1")
        self.assertEqual(result["classification"], "completed")
        record = result["record"]
        self.assertEqual((record["job_state"], record["run_state"]), ("completed", "completed"))
        self.assertEqual(record["move_count"], 3)
        self.assertEqual(
            (record["known_attempt_count"], record["known_unsuccessful_count"]), (1, 0)
        )
        self.assertFalse(record["completed_with_tool_limitations"])
        self.assertIsNone(record["unresolved_tool_intent"])
        self.assertEqual(record["success_trace_event_id"], terminal.terminal_event_id)
        self.assertIsNone(record["terminal_closure_event_id"])
        (tool,) = record["moves"]["items"]
        self.assertEqual((tool["sequence"], tool["move_type"]), (2, "agent.run.tool_invocation.v1"))
        self.assertIsNotNone(tool["receipt_sequence"])
        self.assertEqual(record["moves"]["next_after_sequence"], 2)
        self.assertNotIn("private worker result", str(result))
        self.require_entire_history_checked_outside_page(terminal.terminal_event_id)

    def require_entire_history_checked_outside_page(self, terminal_event_id):
        h = self.f.f.h
        first_move = h.store.list_moves_for_run(h.run.id)[0]
        first_start = next(
            event
            for event in h.events.list_events_by_type(event_types=(MOVE_STATE_CHANGED_EVENT_TYPE,))
            if event.payload["move_id"] == first_move.id and event.payload["to_state"] == "running"
        )
        for kind in (
            "duplicate_prior_move_event",
            "duplicate_terminal_event",
            "foreign_prior_actor",
        ):
            with self.subTest(kind=kind), TemporaryDirectory() as directory:
                home = Path(directory)
                path = database_path(home)
                path.parent.mkdir(parents=True, exist_ok=True)
                with closing(sqlite3.connect(path)) as target:
                    target.row_factory = sqlite3.Row
                    h.connection.backup(target)
                    events = SQLiteEventStore(target)
                    if kind == "foreign_prior_actor":
                        target.execute("DROP TRIGGER events_no_update")
                        target.execute(
                            "UPDATE events SET actor_id = 'synthetic.foreign' WHERE id = ?",
                            (first_start.id,),
                        )
                    else:
                        event = (
                            events.get_event(terminal_event_id)
                            if kind == "duplicate_terminal_event"
                            else first_start
                        )
                        events.append(
                            event_type=event.event_type,
                            source=event.source,
                            actor_id=event.actor_id,
                            payload=event.payload,
                        )
                    target.commit()
                result = inspect_function_tool_run(
                    home=home,
                    job_id=h.job.id,
                    after_sequence=1,
                    page_limit=1,
                    # This is a disposable copied evidence database, not a
                    # newly admitted home. Pin the original identity explicitly.
                    storage_provider=replace(
                        select_core_storage(h.home).conversation_storage(), path=path
                    ),
                )
                self.assertEqual(result["classification"], "structural_invalid")
                self.assertIsNone(result["record"])
        self.assertEqual(self.read()["classification"], "completed")

    def test_known_tool_failure_completes_run_with_an_orthogonal_limitation(self):
        with patch.object(
            self.f.f.executor._network,
            "require_current",
            side_effect=RemoteNetworkPolicyUnavailable,
        ):
            result, _, seen = self.f.h.execute()
        self.assertEqual(seen, [])
        self.complete(result)
        inspected = self.read()
        self.assertEqual(inspected["classification"], "completed")
        value = inspected["record"]
        self.assertTrue(value["completed_with_tool_limitations"])
        self.assertEqual((value["known_attempt_count"], value["known_unsuccessful_count"]), (1, 1))
        self.assertTrue(all(move["state"] == "completed" for move in value["moves"]["items"]))
        self.assertIsNone(value["unresolved_tool_intent"])

    def test_unsettled_dispatch_without_a_terminal_turn_stays_running(self):
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.f.h.execute(behavior=lambda body, _: reply(body, {"isError": True, "content": []}))
        terminal = self.f.terminalizer().terminalize_failure(
            **self.f.terminal_values(clean=False), reason_code="worker_failed"
        )
        self.assertEqual(terminal.state, "outcome_unknown")
        inspected = self.read()
        self.assertEqual(inspected["classification"], "running")
        value = inspected["record"]
        self.assertEqual((value["job_state"], value["run_state"]), ("running", "running"))
        self.assertFalse(value["completed_with_tool_limitations"])
        self.assertEqual((value["known_attempt_count"], value["known_unsuccessful_count"]), (0, 0))
        self.assertIsNotNone(value["unresolved_tool_intent"]["dispatch_event_id"])
        self.assertIsNone(value["success_trace_event_id"])
        self.assertIsNone(value["terminal_closure_event_id"])
        self.assertEqual(list(value["receipts"]["items"]), [])

    def test_model_failure_keeps_its_fatal_run_closure(self):
        self.f.f.responses = [FINAL | {"unexpected": "private invalid result"}]
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.f.run_worker()
        terminal = self.f.terminalizer().terminalize_failure(
            **self.f.terminal_values(clean=False), reason_code="model_inference_failed"
        )
        self.assertEqual(terminal.state, "failed")
        result = self.read()
        self.assertEqual(
            (result["classification"], result["reason_code"]), ("failed", "model_inference_failed")
        )
        self.assertFalse(result["record"]["completed_with_tool_limitations"])
        self.assertEqual(result["record"]["terminal_closure_event_id"], terminal.terminal_event_id)
        self.assertNotIn("private invalid result", str(result))
