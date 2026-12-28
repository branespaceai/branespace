from __future__ import annotations

import unittest
from contextlib import closing
from dataclasses import replace

from fastapi import HTTPException
from fastapi.testclient import TestClient
from httpx import Response

from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.agents.memory_aware.http_contract import (
    AUTHORIZATION,
    IDEMPOTENCY,
    OBSERVE_SELECTIONS,
    PATH,
    PRIVATE_GOAL,
    RECALL_SELECTIONS,
    TRACE_EVENT_ID,
    _BlockingCommand,
    _Command,
    _pre_lifecycle_failure_projection,
    _projection,
    _request_body,
    _Verifier,
)
from tests.support.http.fakes import StaticStatusService


def _post_json(client: TestClient, body: dict[str, object]) -> Response:
    return client.post(PATH, headers={**AUTHORIZATION, **IDEMPOTENCY}, json=body)


class HttpMemoryAwareAgentRunTests(unittest.TestCase):
    def test_update_pause_refuses_before_memory_or_agent_invocation(self):
        from pathlib import Path
        from unittest.mock import patch

        from branespace.app.server.features.agents.agent_runs.composition import (
            AppMemoryAwareAgentRunCommand,
        )
        from branespace.app.services.extensions.management.lifecycle.admission import (
            PluginLifecycleAdmission,
        )

        gate = PluginLifecycleAdmission()
        command = AppMemoryAwareAgentRunCommand(
            app_home=Path("/tmp/unused-update-memory-fixture"),
            storage_provider=object(),
            plugin_source_roots=(),
            mounted_runtime=object(),
            lifecycle_admission=gate,
        )
        owner = "branespace.app.server.features.agents.agent_runs.composition"
        with (
            patch(owner + ".invoke_memory_aware_agent_run_from_local_http") as invoke,
            patch(
                owner + ".memory_aware_agent_run_projection_from_result",
                return_value=_projection(
                    memory_recall=RECALL_SELECTIONS,
                    memory_observe=OBSERVE_SELECTIONS,
                ),
            ),
        ):
            hold = gate.try_pause_for_update()
            rejected = self._invoke(command)
            self.assertEqual(rejected.status_code, 503)
            self.assertEqual(
                rejected.json()["detail"],
                "Branespace is preparing an update. This run was not started.",
            )
            self.assert_no_store(rejected)
            self.assertNotIn(PRIVATE_GOAL, rejected.text)
            invoke.assert_not_called()
            gate.resume_after_update(hold)
            accepted = self._invoke(command)
            self.assertEqual(accepted.status_code, 200)
            self.assertEqual(invoke.call_count, 1)

    def _rejection_client(self):
        command = _Command(_projection(), failure=AssertionError("must not invoke"))

        def check(case: str, response: Response, status: int = 422) -> None:
            with self.subTest(case=case):
                self.assertEqual(response.status_code, status, response.text)
                self.assert_no_store(response)
                for marker in ("PRIVATE_NOT_JSON", "PRIVATE_SPOOFED_CALLER", PRIVATE_GOAL):
                    self.assertNotIn(marker, response.text)
                self.assertEqual(command.calls, [])

        return self._client(command), check

    def test_transport_rejections_never_dispatch_or_cache(self) -> None:
        client, check = self._rejection_client()
        duplicate_authority = [
            ("Authorization", "Bearer test"),
            ("Authorization", "Bearer second"),
            ("Idempotency-Key", IDEMPOTENCY["Idempotency-Key"]),
        ]
        duplicate_key = [
            ("Authorization", AUTHORIZATION["Authorization"]),
            ("Idempotency-Key", "memory-aware-request-1"),
            ("Idempotency-Key", "memory-aware-request-2"),
        ]
        for case, duplicate_headers, status in (
            ("duplicate authority", duplicate_authority, 401),
            ("duplicate idempotency key", duplicate_key, 422),
        ):
            check(case, client.post(PATH, headers=duplicate_headers, json=_request_body()), status)

        client, check = self._rejection_client()
        headers = {**AUTHORIZATION, **IDEMPOTENCY}
        redirect = client.post(
            f"{PATH}/", headers=headers, json=_request_body(), follow_redirects=False
        )
        check("trailing slash", redirect, 307)
        check("wrong method", client.get(PATH, headers=headers), 405)

    def test_status_mapping_is_closed_and_every_result_is_no_store(self) -> None:
        expected_statuses = {
            "completed": 200,
            "failed": 200,
            "duplicate_in_progress": 202,
            "duplicate_completed": 200,
            "duplicate_failed": 200,
            "idempotency_conflict": 409,
            "payload_invalid": 422,
            "unavailable": 503,
            "outcome_unknown": 503,
        }

        post = self._projection_sender()
        for result_state, expected_status in expected_statuses.items():
            with self.subTest(result_state=result_state):
                response = post(_projection(result_state=result_state))

                self.assertEqual(response.status_code, expected_status, response.text)
                self.assert_no_store(response)
                self.assertEqual(response.json()["result_state"], result_state)

    def test_reasons_are_allowlisted_and_private_provider_reasons_are_not_echoed(self) -> None:
        post = self._projection_sender()

        def failed(reason: str) -> Response:
            projection = _projection(result_state="failed")
            return post(replace(projection, result_reason=reason, invocation_reason=reason))

        safe = failed("memory_recall_failed")
        private = failed("PRIVATE_PROVIDER_RESULT_REASON")
        unavailable = post(
            replace(
                _projection(result_state="unavailable"),
                result_reason="PRIVATE_IDEMPOTENCY_REASON",
            )
        )
        confused = failed("agent run completed.")

        self.assertEqual(safe.json()["result_reason"], "memory_recall_failed")
        self.assertEqual(safe.json()["invocation_reason"], "memory_recall_failed")
        self.assertEqual(private.json()["result_reason"], "agent run failed.")
        self.assertEqual(private.json()["invocation_reason"], "agent run failed.")
        self.assertEqual(
            unavailable.json()["result_reason"],
            "Memory-aware agent run idempotency is unavailable.",
        )
        self.assertEqual(confused.json()["result_reason"], "agent run failed.")
        self.assertEqual(confused.json()["invocation_reason"], "agent run failed.")
        for response in (safe, private, unavailable, confused):
            self.assert_no_store(response)
            self.assertNotIn("PRIVATE", response.text)

    def test_closed_pre_lifecycle_failure_shape_remains_available(self) -> None:
        response = self._invoke(_Command(_pre_lifecycle_failure_projection()))

        self.assertEqual(response.status_code, 200, response.text)
        self.assert_no_store(response)
        body = response.json()
        self.assertEqual(body["result_state"], "failed")
        self.assertEqual(body["invocation_state"], "admission_denied")
        self.assertIsNone(body["job_id"])
        self.assertIsNone(body["execution_profile"])
        self.assertIsNone(body["memory_recall_lanes"])

    def test_terminal_duplicate_trace_survives_without_lifecycle_replay(self) -> None:
        post = self._projection_sender()
        for result_state in ("duplicate_completed", "duplicate_failed"):
            with self.subTest(result_state=result_state):
                projection = replace(
                    _projection(result_state=result_state),
                    trace_event_id=TRACE_EVENT_ID,
                    trace_event_sequence=7,
                )
                response = post(projection)

                self.assertEqual(response.status_code, 200, response.text)
                self.assert_no_store(response)
                body = response.json()
                self.assertEqual(body["result_state"], result_state)
                self.assertEqual(body["trace_event_id"], TRACE_EVENT_ID)
                self.assertEqual(body["trace_event_sequence"], 7)
                self.assertIsNone(body["job_id"])

    def test_command_exceptions_are_sanitized_and_no_store(self) -> None:
        for failure in (
            RuntimeError("PRIVATE_COMMAND_RUNTIME"),
            HTTPException(status_code=418, detail="PRIVATE_COMMAND_HTTP"),
        ):
            with self.subTest(failure=type(failure).__name__):
                command = _Command(_projection(), failure=failure)
                self._assert_sanitized_failure(self._invoke(command))
                self.assertEqual(len(command.calls), 1)

    def _assert_sanitized_failure(self, response: Response) -> None:
        self.assertEqual(response.status_code, 503, response.text)
        self.assert_no_store(response)
        self.assertEqual(
            response.json()["detail"],
            "Memory-aware agent run endpoint is unavailable.",
        )
        self.assertNotIn("PRIVATE", response.text)

    def assert_no_store(self, response: Response) -> None:
        self.assertEqual(response.headers["cache-control"], "no-store")

    def _projection_sender(self):
        command = _Command(None)
        verifier = _Verifier()
        client = self._client(command, verifier=verifier)

        def post(projection: object) -> Response:
            command.projection = projection
            command.calls.clear()
            verifier.calls.clear()
            response = _post_json(client, _request_body())
            self.assertEqual(len(command.calls), 1)
            return response

        return post

    def _invoke(self, command) -> Response:
        with closing(TestClient(self._app(command))) as client:
            return _post_json(client, _request_body())

    def _client(
        self,
        command: _Command | _BlockingCommand | None,
        *,
        verifier: _Verifier | None = None,
    ) -> TestClient:
        return self.enterContext(closing(TestClient(self._app(command, verifier=verifier))))

    def _app(
        self,
        command: _Command | _BlockingCommand | None,
        *,
        verifier: _Verifier | None = None,
    ) -> object:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        return create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                local_http_command_authority_verifier=verifier or _Verifier(),
                memory_aware_agent_run_command=command,
            )
        )


if __name__ == "__main__":
    unittest.main()
