"""Real local debugger HTTP reads over selected native persistence."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_runs.debugger import AppAgentDebuggerEndpoint
from branespace.app.services.agents.debugging import history
from branespace.app.services.agents.debugging.capture import AgentModelInputCaptureStore
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_host import SelectedHostFixture
from tests.integration.agents.function_tools.storage.test_receipt_pages import (
    SelectedReceiptPageContract,
)
from tests.integration.agents.function_tools.storage.test_terminal import SelectedTerminalContract
from tests.support.http.fakes import StaticStatusService


class SelectedDebuggerContract(SelectedHostFixture):
    run_terminal = SelectedTerminalContract.run_terminal
    completed_tool_run = SelectedReceiptPageContract.completed_tool_run

    def debugger_client(self, *, expected_history=None):
        self.capture = AgentModelInputCaptureStore()
        self.addCleanup(self.capture.close)
        self.origin = "http://127.0.0.1:18873"
        authority = f"app_home:{self.home.resolve()}"
        generation = str(uuid4())
        self.presenters = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=self.origin,
            actor_id="local.node.operator",
            authority_scope=authority,
        )
        self.addCleanup(self.presenters.close)
        presenter = self.presenters.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=self.presenters.handoff_code),
            shell_origin=self.origin,
            actor_id="local.node.operator",
            authority_scope=authority,
            host_generation_id=generation,
        )
        endpoint = AppAgentDebuggerEndpoint(
            app_home=self.home,
            storage_provider=self.reopen(),
            expected_history=self.history if expected_history is None else expected_history,
            capture_store=self.capture,
            presenter_registry=self.presenters,
            shell_origin=self.origin,
            mounted_runtime=SimpleNamespace(
                computer_resources=SimpleNamespace(host_generation_id=generation)
            ),
        )
        services = HttpServices(
            status_service=StaticStatusService(None),
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="disposable-debugger-proof", authority_scope=authority
            ),
            agent_debugger_endpoint=endpoint,
        )
        self.client = self.enterContext(TestClient(create_asgi_app(services=services)))
        self.headers = {
            "Authorization": "Bearer disposable-debugger-proof",
            "Origin": self.origin,
            "Branespace-Presenter-Session-Id": presenter.presenter_session_id,
        }
        self.route = "/api/v1/agent-debugger/profiles/" + self.preset.preset_id
        self.params = {"expected_revision": self.preset.revision}
        return endpoint

    def read(self, suffix="", **overrides):
        return self.client.get(
            self.route + suffix,
            **({"params": self.params, "headers": self.headers} | overrides),
        )

    def test_actual_http_history_and_request_keep_metadata_without_capture(self):
        result = self.completed_tool_run()
        self.debugger_client()
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            before = storage.events.list_events()
        response = self.read()
        self.assertEqual(response.status_code, 200, response.text)
        (run,) = response.json()["runs"]
        self.assertEqual((run["job_id"], run["run_id"]), (result.job_id, result.run_id))
        self.assertEqual(len(run["rounds"]), 2)
        self.assertFalse(run["rounds_limited"])
        for item in run["rounds"]:
            detail = self.read("/requests/" + item["move_id"])
            self.assertEqual(detail.status_code, 200, detail.text)
            self.assertEqual(detail.json()["capture_state"], "not_captured")
            self.assertEqual(detail.headers["cache-control"], "no-store")
            self.assertNotIn("approved-document", detail.text)
            self.assertNotIn(FINAL["assistant_text"], detail.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.read(headers={}).status_code, 401)
        self.assertEqual(self.read("/requests/" + str(uuid4())).status_code, 404)
        self.assertEqual(
            self.read(params={"expected_revision": "rev_" + uuid4().hex}).status_code, 409
        )
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)
        self.assertEqual(len(self.source.requests()), 2)

    def test_prefix_bound_and_other_profile_cannot_disclose_an_outside_model_move(self):
        self.completed_tool_run()
        self.debugger_client()
        (full,) = self.read().json()["runs"]
        outside = full["rounds"][-1]["move_id"]
        with patch.object(history, "MAX_DEBUG_MOVES", 1):
            response = self.read()
            self.assertEqual(response.status_code, 200, response.text)
            (limited,) = response.json()["runs"]
            self.assertTrue(limited["rounds_limited"])
            self.assertEqual(len(limited["rounds"]), 1)
            self.assertEqual(self.read("/requests/" + outside).status_code, 404)
        self.assertEqual(
            history.recent_profile_runs(
                self.home, "preset_" + uuid4().hex, storage_provider=self.reopen()
            ),
            (),
        )
        self.assertIsNone(
            history.profile_model_round(
                self.home, "preset_" + uuid4().hex, outside, storage_provider=self.reopen()
            )
        )
        for limit in (True, 0, 21):
            with self.assertRaises(history.AgentDebugHistoryUnavailable):
                history.recent_profile_runs(
                    self.home, self.preset.preset_id, limit, storage_provider=self.reopen()
                )
        self.assertEqual(len(self.source.requests()), 2)

    def test_foreign_history_withholds_metadata_and_cannot_enable_capture(self):
        self.completed_tool_run()
        foreign = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        self.debugger_client(expected_history=foreign)
        for suffix in ("", "/requests/" + str(uuid4())):
            response = self.read(suffix)
            self.assertEqual(response.status_code, 503, response.text)
            self.assertNotIn(self.turn.turn_id, response.text)
        response = self.client.put(
            self.route + "/capture",
            headers=self.headers,
            json={**self.params, "enabled": True},
        )
        self.assertEqual(response.status_code, 503, response.text)
        self.assertFalse(
            self.capture.describe(self.preset.preset_id, self.preset.revision)["enabled"]
        )
        self.assertEqual(len(self.source.requests()), 2)

    def test_foreign_session_participant_cannot_supply_history(self):
        self.completed_tool_run()
        provider = self.reopen()
        with provider.session(readonly=True) as foreign:

            @contextmanager
            def mixed(**options):
                with provider.session(**options) as storage:
                    storage.profile_history = foreign.profile_history
                    yield storage

            with self.assertRaises(history.AgentDebugHistoryUnavailable):
                history.recent_profile_runs(
                    self.home,
                    self.preset.preset_id,
                    storage_provider=SimpleNamespace(session=mixed),
                )
        self.assertEqual(len(self.source.requests()), 2)

    def test_missing_private_ownership_withholds_history_before_capture_access(self):
        self.completed_tool_run()
        self.debugger_client()
        (run,) = self.read().json()["runs"]
        move_id = run["rounds"][0]["move_id"]
        with self.reopen().session() as storage, storage.transaction():
            # Deliberately lose one projection while retaining its canonical
            # facts. The reader must not infer private access from the Profile.
            storage._connection.execute(
                "DELETE FROM resource_ownerships WHERE resource_id = " + self.parameter,
                (self.turn.conversation_id,),
            )
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            events = storage.events.list_events()
        with (
            patch.object(self.capture, "snapshots", side_effect=AssertionError) as snapshots,
            patch.object(self.capture, "snapshot", side_effect=AssertionError) as snapshot,
        ):
            for suffix in ("", "/requests/" + move_id):
                response = self.read(suffix)
                self.assertEqual(response.status_code, 503, response.text)
                self.assertNotIn(self.turn.turn_id, response.text)
                self.assertNotIn(move_id, response.text)
            snapshots.assert_not_called()
            snapshot.assert_not_called()
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), events)
        self.assertEqual(len(self.source.requests()), 2)


class SQLiteDebuggerTests(SelectedDebuggerContract, unittest.TestCase):
    parameter = "?"

    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLDebuggerTests(SelectedDebuggerContract, unittest.TestCase):
    parameter = "%s"

    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen
