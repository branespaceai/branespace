"""Fresh inspection proves actual selected-worker closure without runtime custody."""

import json
import os
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.kernel.domain.extensions.runtime import MOVE_STATE_CHANGED_EVENT_TYPE
from tests.integration.agents.function_tool_approval.inspection.test_inspection_surfaces import (
    run_cli,
)
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_host import SelectedHostFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.storage.test_terminal import SelectedTerminalContract


def selected_cli(owner, *values):
    # The fixture owns the provider; this selected wrapper owns only its borrow.
    selected = SimpleNamespace(conversation_storage=owner.reopen, close=Mock())
    with patch("branespace.app.cli.main.select_core_storage", return_value=selected):
        result = run_cli([*values, "--home", str(owner.home)])
    selected.close.assert_called_once_with()
    return result


class SelectedInspectionContract(SelectedHostFixture):
    consume = SelectedLaunchContract.consume
    launch = SelectedLaunchContract.launch
    run_terminal = SelectedTerminalContract.run_terminal

    def read(self, job_id, **values):
        return inspect_function_tool_run(
            home=self.home, job_id=job_id, storage_provider=self.reopen(), **values
        )

    def test_cli_inspection_reads_selected_run_without_resuming_it(self):
        result = self.launch()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            before = storage.events.list_events()
        code, stdout, stderr = selected_cli(
            self, "agent-runs", "function-tool-inspect", result.job_id, "--page-limit", "1"
        )
        self.assertEqual((code, stderr), (0, ""), stdout)
        inspected = json.loads(stdout)
        self.assertEqual(inspected["classification"], "completed")
        self.assertEqual(inspected["record"]["run_id"], result.run_id)
        self.assertNotIn(FINAL["assistant_text"], stdout)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)
        self.assertEqual(len(self.source.requests()), 1)

    def test_public_selected_run_inspection_reads_actual_worker_closure(self):
        result = self.launch()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        inspected = self.read(result.job_id)
        self.assertEqual(inspected["classification"], "completed", inspected)
        self.assertEqual(inspected["record"]["run_id"], result.run_id)
        self.assertEqual(inspected["record"]["move_count"], result.response["move_count"])
        self.assertEqual(len(self.source.requests()), 1)

    def test_corruption_before_requested_page_blocks_the_whole_projection(self):
        result = self.launch()
        with self.reopen().session() as storage, storage.transaction():
            event = storage.events.list_events_by_type(
                event_types=(MOVE_STATE_CHANGED_EVENT_TYPE,),
                move_id=result.response["final_move_id"],
                limit=2,
            )[0]
            storage.events.append(
                event_type=event.event_type,
                source=event.source,
                actor_id=event.actor_id,
                payload=event.payload,
            )
        inspected = self.read(result.job_id, after_sequence=256, page_limit=1)
        self.assertEqual(inspected["classification"], "structural_invalid")
        self.assertIsNone(inspected["record"])
        self.assertEqual(len(self.source.requests()), 1)

    def test_foreign_history_cannot_supply_a_completion_proof(self):
        result = self.launch()
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        inspected = self.read(result.job_id, expected_history=foreign)
        self.assertEqual(inspected["classification"], "unavailable")
        self.assertIsNone(inspected["record"])

    def test_actual_tool_receipt_and_terminal_tail_are_proven_beyond_visible_page(self):
        self.arrange_host()
        with patch.object(self, "execute_host", self.run_terminal):
            result = self.execute_responses([self.tool_proposal(), FINAL])
        self.assertEqual(result.state, "succeeded", result.reason_code)
        inspected = self.read(self.claim.job.id, after_sequence=1, page_limit=1)
        self.assertEqual(inspected["classification"], "completed", inspected)
        record = inspected["record"]
        self.assertEqual(record["known_attempt_count"], 1)
        self.assertEqual(record["move_count"], 3)
        self.assertEqual(record["moves"]["next_after_sequence"], 2)
        (tool,) = record["moves"]["items"]
        self.assertEqual(tool["move_type"], "agent.run.tool_invocation.v1")
        self.assertIsNotNone(tool["receipt_sequence"])
        self.assertEqual(len(self.source.requests()), 2)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            for cursor in (0, 1, 2, 3):
                moves = storage.runtime.read_moves_for_run(
                    run_id=self.claim.run.id, after_sequence=cursor, limit=1
                )
                self.assertEqual(
                    [move.sequence for move in moves], [cursor + 1] if cursor < 3 else []
                )
            for cursor in (True, -1, 2**63, "1"):
                with self.subTest(cursor=cursor), self.assertRaises(ValueError):
                    storage.runtime.read_moves_for_run(
                        run_id=self.claim.run.id, after_sequence=cursor, limit=1
                    )

    def test_absent_job_returns_no_projection(self):
        self.assertIsNone(self.read(str(uuid4())))
        self.assertEqual(self.source.requests(), [])

    def test_known_model_failure_is_inspected_as_failed(self):
        self.source.control.write_text(
            json.dumps(FINAL | {"unexpected": "synthetic invalid result"})
        )
        result = self.launch()
        self.assertEqual(result.state, "failed", result.reason_code)
        inspected = self.read(result.job_id)
        self.assertEqual(inspected["classification"], "failed", inspected)
        self.assertIsNotNone(inspected["record"]["terminal_closure_event_id"])
        self.assertEqual(len(self.source.requests()), 1)


class SQLiteInspectionTests(SelectedInspectionContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLInspectionTests(SelectedInspectionContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_unclaimed_recall_fact_invalidates_fresh_terminal_proof(self):
        from branespace.kernel.domain.memory.memory_operation_invocations import (
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
        )
        from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME

        result = self.launch()
        with self.reopen().session() as storage, storage.transaction():
            job = storage.runtime.get_job(result.job_id)
            storage.events.append(
                event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                source="fixture.unclaimed",
                actor_id=None,
                payload={
                    "parent_operation_id": job.payload["invocation_id"],
                    "capability_name": MEMORY_RECALL_CAPABILITY_NAME,
                },
            )
        inspected = self.read(result.job_id)
        self.assertEqual(inspected["classification"], "structural_invalid")
        self.assertIsNone(inspected["record"])
