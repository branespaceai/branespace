"""Authenticated live Run inspection on explicitly composed native stores."""

import os
import threading
import unittest
from unittest.mock import patch

from branespace.app.services.agents.runs.core.profile_inspection import inspect_agent_run_by_profile
from branespace.app.services.agents.runs.sequential.callbacks.model import facts as model_facts
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_JOB_TYPE
from tests.integration.agents.runs.response_construction.http.test_commands import (
    SelectedResponseConstructionContract,
)
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.agents.sequential.selected_runtime import SelectedStandardAgentFixture


class SelectedLiveInspectionContract(SelectedStandardAgentFixture):
    approve_response = SelectedResponseConstructionContract.approve_response
    start_response = SelectedResponseConstructionContract.start_response

    def test_live_http_and_unowned_inspection_use_the_same_selected_facts(self):
        client, payload, model, headers, _ = self.approve_response()
        model.server.response_text = "PRIVATE-LIVE-INSPECTION-CANARY"
        entered, release, finished = (threading.Event() for _ in range(3))
        original = model_facts._invoke_typed_model_inference_provider
        responses, failures = [], []

        def blocked_model(*args, **kwargs):
            if not entered.is_set():
                entered.set()
                if not release.wait(30):
                    raise AssertionError("live inspection did not release the model barrier")
            return original(*args, **kwargs)

        def invoke():
            try:
                responses.append(self.start_response(client, payload, headers))
            except BaseException as error:
                failures.append(error)
            finally:
                finished.set()

        with patch.object(model_facts, "_invoke_typed_model_inference_provider", blocked_model):
            worker = threading.Thread(target=invoke, daemon=True)
            worker.start()
            try:
                self.assertTrue(entered.wait(30), "Run did not enter the model callback")
                with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                    jobs = [
                        job
                        for job in storage.runtime.list_jobs()
                        if job.job_type == AGENT_RUN_JOB_TYPE
                    ]
                    before = storage.events.list_events()
                self.assertEqual(len(jobs), 1)
                route = f"/api/v1/agent-runs/{jobs[0].id}"
                self.assertEqual(client.get(route).status_code, 401)
                inspected = client.get(route, headers=headers)
                self.assertEqual(inspected.status_code, 200, inspected.text)
                self.assertEqual(inspected.headers["cache-control"], "no-store")
                live = inspected.json()
                self.assertEqual(live["classification"], "running", live)
                self.assertEqual(live["record"]["worker_custody_state"], "active_current")
                self.assertEqual(live["record"]["move_count"], 2)
                self.assertNotIn("PRIVATE-LIVE-INSPECTION-CANARY", inspected.text)
                canonical = inspect_agent_run_by_profile(
                    self.home, jobs[0].id, storage_provider=self.reopen()
                ).sequential_inspection
                self.assertEqual(canonical.classification, "outcome_unknown")
                self.assertEqual(canonical.record["worker_custody_state"], "unproven")
                with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                    self.assertEqual(storage.events.list_events(), before)
            finally:
                release.set()
                self.assertTrue(finished.wait(60), "Run did not settle after inspection")
                worker.join(5)
                self.assertFalse(worker.is_alive())
        if failures:
            raise failures[0]
        self.assertEqual(len(responses), 1)
        self.assertEqual(responses[0].status_code, 200, responses[0].text)
        self.assertEqual(responses[0].json()["state"], "succeeded")
        terminal = client.get(route, headers=headers)
        self.assertEqual(terminal.status_code, 200)
        self.assertEqual(terminal.json()["classification"], "completed")
        self.assertEqual(terminal.json()["record"]["worker_custody_state"], "terminated_proven")
        self.assertNotIn("PRIVATE-LIVE-INSPECTION-CANARY", terminal.text)
        self.assertEqual(model.server.retention_calls, 1)


class SQLiteSelectedLiveInspectionTests(SelectedLiveInspectionContract, unittest.TestCase):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedLiveInspectionTests(SelectedLiveInspectionContract, unittest.TestCase):
    setUp = native.PostgreSQLConversationStorageTests.setUp
    reopen = native.PostgreSQLConversationStorageTests.reopen
