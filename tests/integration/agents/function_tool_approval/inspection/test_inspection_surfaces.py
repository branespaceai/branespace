"""Authenticated HTTP and CLI projections of bounded durable tool inspection."""

from __future__ import annotations

import io
import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.cli.main import main
from branespace.app.cli.sequential.function_tool_inspection import (
    run_function_tool_inspect,
    run_tool_receipts,
)
from branespace.app.server.features.agents.agent_runs.function_tool_inspection import (
    AppFunctionToolInspectionEndpoint,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.domain.tools.agent.authority.scopes import FUNCTION_TOOLS_PROFILE
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.substrate.home import sqlite_storage_provider

IDENTITY = "00000000-0000-4000-8000-000000000001"
RUN_PATH = f"/api/v1/agent-runs/{IDENTITY}/function-tool-inspection"
TURN_PATH = f"/api/v1/agent-sessions/{IDENTITY}/turns/{IDENTITY}/tool-receipts"
AUTHORIZATION = {"Authorization": "Bearer disposable-inspection-fixture"}


def inspection_client(home):
    return TestClient(
        create_asgi_app(
            services=services(
                AppFunctionToolInspectionEndpoint(
                    storage_provider=sqlite_storage_provider(home), app_home=home
                )
            )
        ),
        headers=AUTHORIZATION,
    )


def services(endpoint, *, verifier=None):
    return HttpServices(
        status_service=StaticStatusService(
            KernelStatus(
                checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
            )
        ),
        local_http_command_authority_verifier=verifier or FakeAuthorityVerifier(),
        function_tool_inspection_endpoint=endpoint,
    )


def empty_page():
    return {
        "schema_id": "conversation.turn.tool_receipt_page.v1",
        "schema_version": 1,
        "session_id": IDENTITY,
        "turn_id": IDENTITY,
        "state": "queued",
        "revision": 1,
        "execution_profile": FUNCTION_TOOLS_PROFILE,
        "job_id": None,
        "run_id": None,
        "invocation_id": None,
        "run_classification": None,
        "known_attempt_count": 0,
        "known_unsuccessful_count": 0,
        "completed_with_tool_limitations": False,
        "native_tool_activity": [],
        "items": [],
        "next_after_sequence": None,
    }


class FunctionToolHttpInspectionTests(unittest.TestCase):
    def _setup_mock_endpoint(self):
        self.endpoint = Mock()
        self.endpoint.turn_receipts.return_value = empty_page()
        self.endpoint.inspect_run.return_value = None
        self.services = services(self.endpoint)
        self.client = TestClient(create_asgi_app(services=self.services), headers=AUTHORIZATION)
        self.addCleanup(self.client.close)

    def test_empty_missing_and_unavailable_have_distinct_no_store_results(self):
        self._setup_mock_endpoint()
        response = self.client.get(TURN_PATH + "?after_sequence=9&page_limit=1")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), empty_page())
        self.endpoint.turn_receipts.assert_called_once_with(
            session_id=IDENTITY, turn_id=IDENTITY, after_sequence=9, page_limit=1
        )
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.client.get(RUN_PATH).status_code, 404)
        self.endpoint.turn_receipts.return_value = None
        self.assertEqual(self.client.get(TURN_PATH).status_code, 404)
        self.endpoint.inspect_run.return_value = {
            "schema_id": "agent.run.sequential.function_tool_inspection.v1",
            "schema_version": 1,
            "classification": "structural_invalid",
            "reason_code": "function_tool_inspection_structural_invalid",
            "record": None,
        }
        response = self.client.get(RUN_PATH)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), self.endpoint.inspect_run.return_value)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_authority_and_closed_queries_precede_reader(self):
        self._setup_mock_endpoint()
        for path in (RUN_PATH, TURN_PATH):
            for query in (
                "page_limit=0",
                "page_limit=257",
                "page_limit=true",
                "after_sequence=-1",
                "after_sequence=9223372036854775808",
                "page_limit=1&page_limit=1",
                "unexpected=private",
                "after_sequence=+1",
                "after_sequence=１",
            ):
                with self.subTest(path=path, query=query):
                    response = self.client.get(path + "?" + query)
                    self.assertEqual(response.status_code, 422)
                    self.assertEqual(response.headers["cache-control"], "no-store")
            response = self.client.get(path.replace(IDENTITY, "private-invalid-identity"))
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("private-invalid-identity", response.text)
        self.endpoint.turn_receipts.assert_not_called()
        self.endpoint.inspect_run.assert_not_called()
        denied = replace(
            self.services,
            local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=False),
        )
        with TestClient(create_asgi_app(services=denied)) as client:
            for headers in ({}, AUTHORIZATION, [("Authorization", "a"), ("Authorization", "b")]):
                response = client.get(
                    TURN_PATH.replace(IDENTITY, "invalid") + "?unknown=1", headers=headers
                )
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers["cache-control"], "no-store")
        self.endpoint.turn_receipts.assert_not_called()

    def test_native_activity_is_a_closed_bounded_read_only_summary(self):
        self._setup_mock_endpoint()
        activity = {"kind": "web_search", "succeeded": 1, "unsuccessful": 0, "unresolved": 0}
        page = empty_page() | {
            "state": "completed",
            "run_classification": "completed",
            "job_id": IDENTITY,
            "run_id": IDENTITY,
            "invocation_id": IDENTITY,
            "native_tool_activity": [activity],
        }
        self.endpoint.turn_receipts.return_value = page
        response = self.client.get(TURN_PATH)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["native_tool_activity"], [activity])
        self.assertEqual(response.json()["known_attempt_count"], 0)
        pending = activity | {"succeeded": 0, "unresolved": 1}
        self.endpoint.turn_receipts.return_value = page | {
            "state": "outcome_unknown",
            "run_classification": "outcome_unknown",
            "native_tool_activity": [pending],
        }
        response = self.client.get(TURN_PATH)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["native_tool_activity"], [pending])
        for activities in (
            [activity, activity],
            [activity] * 5,
            [activity | {"result": "private"}],
            [activity | {"kind": "model_inference"}],
            [activity | {"succeeded": -1}],
            [activity | {"succeeded": 0}],
            [activity | {"succeeded": True}],
            [activity | {"unsuccessful": 1}],
            [pending],
        ):
            with self.subTest(activities=activities):
                self.endpoint.turn_receipts.return_value = page | {
                    "native_tool_activity": activities
                }
                response = self.client.get(TURN_PATH)
                self.assertEqual(response.status_code, 503)
                self.assertNotIn("private", response.text)

    def test_malformed_mismatched_and_failing_results_do_not_publish_partial_metadata(self):
        self._setup_mock_endpoint()
        for value in (
            empty_page() | {"turn_id": str(uuid4())},
            empty_page() | {"raw_result": "private fixture"},
            empty_page() | {"known_unsuccessful_count": 1},
            empty_page() | {"schema_id": "legacy"},
        ):
            self.endpoint.turn_receipts.return_value = value
            response = self.client.get(TURN_PATH)
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private fixture", response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
        self.endpoint.turn_receipts.side_effect = RuntimeError(
            "private token and provider diagnostic"
        )
        response = self.client.get(TURN_PATH)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private", response.text)
        self.endpoint.inspect_run.return_value = {
            "schema_id": "agent.run.sequential.function_tool_inspection.v1",
            "schema_version": 1,
            "classification": "outcome_unknown",
            "reason_code": None,
            "record": None,
        }
        self.assertEqual(self.client.get(RUN_PATH).status_code, 503)

    def test_real_readers_do_not_create_a_missing_home_or_expose_new_schema_on_legacy_path(self):
        with TemporaryDirectory() as directory:
            home = Path(directory) / "absent-home"
            with inspection_client(home) as client:
                self.assertEqual(client.get(RUN_PATH).status_code, 503)
                response = client.get(TURN_PATH)
                self.assertEqual(response.status_code, 503)
                legacy = client.get(f"/api/v1/agent-runs/{IDENTITY}")
                self.assertNotIn("function_tool_inspection", legacy.text)
            self.assertFalse(home.exists())

    def test_current_legacy_turn_uses_an_empty_receipt_page(self):
        from tests.support.agents.runs.session_service import managed_session_service

        with managed_session_service() as (service, preset_id, preset_revision):
            created = service.create_session(
                command_origin="local.cli",
                authority_scope="fixture:inspection",
                idempotency_key="receipt-session",
            )
            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Private original goal.",),
                command_origin="local.cli",
                authority_scope="fixture:inspection",
                idempotency_key="receipt-turn",
            )
            path = f"/api/v1/agent-sessions/{created.session.session_id}/turns/{submitted.turn.turn_id}/tool-receipts"
            with inspection_client(service.app_home) as client:
                response = client.get(path)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual((response.json()["state"], response.json()["items"]), ("queued", []))
            self.assertNotIn("Private original goal.", response.text)


def run_cli(values):
    stdout, stderr = io.StringIO(), io.StringIO()
    with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
        try:
            code = main(values)
        except SystemExit as exc:
            code = int(exc.code)
    return code, stdout.getvalue(), stderr.getvalue()


class FunctionToolCliInspectionTests(unittest.TestCase):
    def test_new_read_commands_forward_exact_queries_and_keep_empty_page_successful(self):
        read = Mock(return_value=empty_page())
        with patch.dict("branespace.app.cli.main.inspection.COMMANDS", {run_tool_receipts: read}):
            code, stdout, stderr = run_cli(
                [
                    "agent-sessions",
                    "tool-receipts",
                    IDENTITY,
                    IDENTITY,
                    "--home",
                    "/private/tmp/unused-inspection-fixture",
                    "--after-sequence",
                    "9",
                    "--page-limit",
                    "1",
                ]
            )
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(json.loads(stdout), empty_page())
        self.assertEqual(read.call_args.kwargs["after_sequence"], 9)
        self.assertEqual(read.call_args.kwargs["page_limit"], 1)
        for state, expected in (("completed", 0), ("failed", 1), ("outcome_unknown", 1)):
            with patch.dict(
                "branespace.app.cli.main.inspection.COMMANDS",
                {run_function_tool_inspect: Mock(return_value={"classification": state})},
            ):
                code, stdout, stderr = run_cli(["agent-runs", "function-tool-inspect", IDENTITY])
            self.assertEqual((code, stderr), (expected, ""))
            self.assertEqual(json.loads(stdout)["classification"], state)

    def test_invalid_read_queries_are_sanitized_before_the_service_and_missing_home_stays_absent(
        self,
    ):
        with TemporaryDirectory() as directory:
            home = Path(directory) / "absent"
            for command in (
                ["agent-runs", "function-tool-inspect", IDENTITY],
                ["agent-sessions", "tool-receipts", IDENTITY, IDENTITY],
            ):
                for query in (
                    ["--after-sequence", "private-invalid-value"],
                    ["--page-limit", "257"],
                    ["--after-sequence", "9223372036854775808"],
                ):
                    code, stdout, stderr = run_cli([*command, "--home", str(home), *query])
                    self.assertEqual((code, stdout), (1, ""))
                    self.assertNotIn("private-invalid-value", stderr)
                code, _, _ = run_cli([*command, "--home", str(home)])
                self.assertEqual(code, 1)
            self.assertFalse(home.exists())
