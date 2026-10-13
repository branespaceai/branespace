"""Selected receipt inspection through the public reader and actual HTTP surface."""

import json
import os
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.server.features.agents.agent_runs.function_tool_inspection import (
    AppFunctionToolInspectionEndpoint,
)
from branespace.app.services.agents.runs.function_tools.inspection.receipts import (
    FunctionToolReceiptsUnavailable,
    read_function_tool_receipts,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_receipts import (
    read_function_tool_turn_receipts,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    fail_unpublished_function_tool_turn,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tool_approval.inspection import (
    test_inspection_surfaces as surface,
)
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_host import SelectedHostFixture
from tests.integration.agents.function_tools.storage.test_inspection import selected_cli
from tests.integration.agents.function_tools.storage.test_terminal import SelectedTerminalContract


class SelectedReceiptPageContract(SelectedHostFixture):
    run_terminal = SelectedTerminalContract.run_terminal

    def completed_tool_run(self):
        self.arrange_host()
        with patch.object(self, "execute_host", self.run_terminal):
            result = self.execute_responses([self.tool_proposal(), FINAL])
        self.assertEqual(result.state, "succeeded", result.reason_code)
        return result

    def job_page(self, job_id, **values):
        return read_function_tool_receipts(
            home=self.home, job_id=job_id, storage_provider=self.reopen(), **values
        )

    def turn_page(self, **values):
        return read_function_tool_turn_receipts(
            **{
                "home": self.home,
                "session_id": self.turn.conversation_id,
                "turn_id": self.turn.turn_id,
                "storage_provider": self.reopen(),
                **values,
            }
        )

    def test_actual_receipt_and_turn_pages_read_the_selected_run(self):
        result = self.completed_tool_run()
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            before = storage.events.list_events()
        receipts = self.job_page(result.job_id)
        self.assertEqual(receipts.known_attempt_count, 1)
        self.assertEqual(receipts.known_unsuccessful_count, 0)
        turn = self.turn_page()
        self.assertEqual(turn["known_attempt_count"], 1)
        self.assertEqual(tuple(turn["items"]), receipts.items)
        self.assertEqual(turn["run_classification"], "completed")
        cursor = receipts.items[-1]["sequence"]
        self.assertEqual(
            self.job_page(result.job_id, after_sequence=cursor, page_limit=1).items, ()
        )
        page = self.turn_page(after_sequence=cursor, page_limit=1)
        self.assertEqual(page["items"], ())
        self.assertEqual(page["known_attempt_count"], 1)
        self.assertIsNone(self.turn_page(session_id=str(uuid4())))
        self.assertIsNone(self.turn_page(turn_id=str(uuid4())))
        self.assertIsNone(self.job_page(str(uuid4())))
        endpoint = AppFunctionToolInspectionEndpoint(
            app_home=self.home, storage_provider=self.reopen()
        )
        with TestClient(
            create_asgi_app(services=surface.services(endpoint)), headers=surface.AUTHORIZATION
        ) as client:
            route = f"/api/v1/agent-sessions/{self.turn.conversation_id}/turns/{self.turn.turn_id}/tool-receipts"
            response = client.get(route + "?page_limit=1")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["known_attempt_count"], 1)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("approved-document", response.text)
            self.assertNotIn(FINAL["assistant_text"], response.text)
            response = client.get(
                f"/api/v1/agent-runs/{result.job_id}/function-tool-inspection?page_limit=1"
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["record"]["move_count"], 3)
            self.assertEqual(
                client.get(route.replace(self.turn.conversation_id, str(uuid4()))).status_code, 404
            )
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)
        self.assertEqual(len(self.source.requests()), 2)

    def test_pending_initial_consent_has_a_known_empty_page_without_a_run(self):
        self.prepare_owner()
        page = self.turn_page()
        self.assertIsNone(page["job_id"])
        self.assertIsNone(page["run_classification"])
        self.assertEqual(page["items"], ())
        self.assertEqual(page["known_attempt_count"], 0)
        self.assertEqual(self.source.requests(), [])

    def test_cli_receipts_read_selected_turn_and_preserve_cursor_and_privacy(self):
        self.completed_tool_run()
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            before = storage.events.list_events()
        command = ("agent-sessions", "tool-receipts", self.turn.conversation_id, self.turn.turn_id)
        code, stdout, stderr = selected_cli(self, *command, "--page-limit", "1")
        self.assertEqual((code, stderr), (0, ""), stdout)
        page = json.loads(stdout)
        self.assertEqual(page["known_attempt_count"], 1)
        self.assertEqual(page["run_classification"], "completed")
        self.assertNotIn("approved-document", stdout)
        self.assertNotIn(FINAL["assistant_text"], stdout)
        cursor = page["items"][0]["sequence"]
        code, stdout, stderr = selected_cli(self, *command, "--after-sequence", str(cursor))
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(json.loads(stdout)["items"], [])
        self.assertEqual(json.loads(stdout)["known_attempt_count"], 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)
        self.assertEqual(len(self.source.requests()), 2)

    def test_foreign_history_withholds_both_pages(self):
        result = self.completed_tool_run()
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        for read in (
            lambda: self.job_page(result.job_id, expected_history=foreign),
            lambda: self.turn_page(expected_history=foreign),
        ):
            with self.assertRaises(FunctionToolReceiptsUnavailable):
                read()
        endpoint = AppFunctionToolInspectionEndpoint(
            app_home=self.home, storage_provider=self.reopen(), expected_history=foreign
        )
        with TestClient(
            create_asgi_app(services=surface.services(endpoint)), headers=surface.AUTHORIZATION
        ) as client:
            for route in (
                f"/api/v1/agent-runs/{result.job_id}/function-tool-inspection",
                f"/api/v1/agent-sessions/{self.turn.conversation_id}/turns/{self.turn.turn_id}/tool-receipts",
            ):
                response = client.get(route)
                self.assertEqual(response.status_code, 503, response.text)
                self.assertNotIn("approved-document", response.text)
                self.assertNotIn(FINAL["assistant_text"], response.text)
        self.assertEqual(len(self.source.requests()), 2)

    def test_corrupt_known_settlement_withholds_even_an_empty_requested_page(self):
        result = self.completed_tool_run()
        with self.reopen().session() as storage, storage.transaction():
            (invocation,) = storage.tool_invocations.list_for_run(result.run_id)
            event = storage.events.get_event(invocation.settlement_event_id)
            storage.events.append(
                event_type=event.event_type,
                source=event.source,
                actor_id=event.actor_id,
                payload=event.payload,
            )
        for read in (
            lambda: self.job_page(result.job_id, after_sequence=2**62, page_limit=1),
            lambda: self.turn_page(after_sequence=2**62, page_limit=1),
        ):
            with self.assertRaises(FunctionToolReceiptsUnavailable):
                read()
        self.assertEqual(len(self.source.requests()), 2)

    def test_unsettled_dispatch_has_no_receipt_and_inspection_never_resumes_it(self):
        self.arrange_host()
        get = self.journal._store.get

        def lose(invocation_id):
            record = get(invocation_id)
            if record is not None and record.dispatch_event_id is not None:
                raise RuntimeError("synthetic dispatch acknowledgement loss")
            return record

        with (
            patch.object(self.journal._store, "get", lose),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute_responses([self.tool_proposal(), FINAL])
        terminal = fail_unpublished_function_tool_turn(self.sessions, self.turn, unknown=True)
        self.assertEqual(terminal.state.value, "outcome_unknown")
        self.assertEqual(self.job_page(self.claim.job.id).known_attempt_count, 0)
        page = self.turn_page()
        self.assertEqual(page["run_classification"], "outcome_unknown")
        self.assertEqual(page["items"], ())
        self.assertEqual(page["known_unsuccessful_count"], 0)
        self.assertEqual(len(self.source.requests()), 1)


class SQLiteReceiptPageTests(SelectedReceiptPageContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLReceiptPageTests(SelectedReceiptPageContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen
