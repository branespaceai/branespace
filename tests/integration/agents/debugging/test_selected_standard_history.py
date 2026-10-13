"""Standard Agent lineage and actual passive captures on both native stores."""

import os
import unittest

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_runs.debugger import AppAgentDebuggerEndpoint
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.agents.sequential.selected_runtime import (
    SHELL_ORIGIN,
    SelectedStandardAgentFixture,
)
from tests.support.http.fakes import StaticStatusService


class SelectedStandardDebuggerContract(SelectedStandardAgentFixture):
    def test_http_history_before_and_after_turn_settlement_joins_actual_capture(self):
        result, model, capture = self.execute_standard()
        self.assertEqual(result.state, "succeeded", result)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
            turn = storage.turns.get(self.claimed.turn_id)
            self.assertIsNone(turn.job_id)
            self.assertIsNone(turn.run_id)
        # Prepared request capture is optional for execution, but must actually
        # be recorded when enabled and canonically attributable to this Profile.
        self.assertEqual(len(capture.snapshots(self.standard.preset_id)), 1)
        endpoint = AppAgentDebuggerEndpoint(
            app_home=self.home,
            capture_store=capture,
            presenter_registry=self.registry,
            shell_origin=SHELL_ORIGIN,
            mounted_runtime=self.mounted,
            storage_provider=self.reopen(),
            expected_history=history,
        )
        services = HttpServices(
            status_service=StaticStatusService(None),
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="disposable-standard-debugger", authority_scope=self.authority
            ),
            agent_debugger_endpoint=endpoint,
        )
        route = "/api/v1/agent-debugger/profiles/" + self.standard.preset_id
        params = {"expected_revision": self.standard.revision}
        headers = {
            "Authorization": "Bearer disposable-standard-debugger",
            "Origin": SHELL_ORIGIN,
            "Branespace-Presenter-Session-Id": self.presenter.presenter_session_id,
        }
        with TestClient(create_asgi_app(services=services), headers=headers) as client:
            before = client.get(route, params=params)
            self.assertEqual(before.status_code, 200, before.text)
            (run,) = before.json()["runs"]
            self.assertEqual((run["job_id"], run["run_id"]), (result.job_id, result.run_id))
            (model_round,) = run["rounds"]
            self.assertEqual(model_round["capture_state"], "captured")
            detail_route = route + "/requests/" + model_round["move_id"]
            detail = client.get(detail_route, params=params)
            self.assertEqual(detail.status_code, 200, detail.text)
            self.assertEqual(detail.json()["capture_state"], "captured")
            self.assertNotIn("Hello from the selected store.", detail.text)
            self.service.complete_sequential_turn(
                claimed=self.claimed,
                generation_id=self.generation,
                response_payload=result.response_payload,
                agent_run_invocation_id=result.agent_run_invocation_id,
            )
            with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                events = storage.events.list_events()
            after = client.get(route, params=params)
            self.assertEqual(after.status_code, 200, after.text)
            self.assertEqual(after.json()["runs"], before.json()["runs"])
            self.assertEqual(after.headers["cache-control"], "no-store")
            self.assertEqual(client.get(detail_route, params=params).json(), detail.json())
            with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                self.assertEqual(storage.events.list_events(), events)
        self.assertEqual(model.server.retention_calls, 1)


class SQLiteStandardDebuggerTests(SelectedStandardDebuggerContract, unittest.TestCase):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLStandardDebuggerTests(SelectedStandardDebuggerContract, unittest.TestCase):
    setUp = native.PostgreSQLConversationStorageTests.setUp
    reopen = native.PostgreSQLConversationStorageTests.reopen
