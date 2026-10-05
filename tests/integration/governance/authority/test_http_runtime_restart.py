from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from unittest.mock import Mock
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.application.runtime_restart import AppRuntimeRestartCommand
from branespace.app.server.application.web_shell_core_child import SupervisedRuntimeRolloverLatch
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.kernel.services.commands import CommandPolicyDenied
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.runtime_reconciliation import (
    RuntimeRolloverAfterResponseMiddleware,
    arm_runtime_restart_after_response,
)
from branespace.surfaces.http.application.services import HttpServices

PATH = "/api/v1/shell/runtime/restart"
TOKEN = "test-only-runtime-restart-authority"


class RuntimeRestartHttpTests(unittest.TestCase):
    def setUp(self):
        self.generation = str(uuid4())
        self.latch = SupervisedRuntimeRolloverLatch()
        self.command = AppRuntimeRestartCommand(
            self.generation, self.latch.request_operator_restart
        )
        self.services = HttpServices(
            status_service=Mock(),
            runtime_restart_command=self.command,
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token=TOKEN, authority_scope="test.runtime"
            ),
        )
        self.headers = {"Authorization": f"Bearer {TOKEN}"}
        self.body = {"expected_generation_id": self.generation, "confirmed": True}

    def test_confirmed_current_restart_is_no_store_and_duplicates_coalesce(self):
        with TestClient(create_asgi_app(services=self.services)) as client:
            for _ in range(3):
                response = client.post(PATH, json=self.body, headers=self.headers)
                self.assertEqual(response.status_code, 202, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(
                    response.json(), {"state": "restarting", "generation_id": self.generation}
                )
        self.assertTrue(self.latch.operator_restart)
        self.assertFalse(self.latch.request_operator_restart())

    def test_authority_precedes_payload_and_host_admission(self):
        command = Mock()
        services = replace(self.services, runtime_restart_command=command)
        with TestClient(create_asgi_app(services=services)) as client:
            for headers in (
                {},
                {"Authorization": "Bearer wrong"},
                [*self.headers.items(), *self.headers.items()],
            ):
                response = client.post(PATH, content=b"not JSON", headers=headers)
                self.assertEqual(response.status_code, 401)
        command.admit.assert_not_called()
        command.request_after_response.assert_not_called()

    def test_rejects_unconfirmed_stale_and_selector_requests_without_arming(self):
        with TestClient(create_asgi_app(services=self.services)) as client:
            for body in (
                {},
                {**self.body, "confirmed": False},
                {**self.body, "confirmed": 1},
                {**self.body, "confirmed": "true"},
                {**self.body, "pid": 1},
                {**self.body, "expected_generation_id": "invalid"},
                [],
                None,
            ):
                with self.subTest(body=body):
                    self.assertEqual(
                        client.post(PATH, json=body, headers=self.headers).status_code, 422
                    )
            self.assertEqual(
                client.post(
                    PATH,
                    json={**self.body, "expected_generation_id": str(uuid4())},
                    headers=self.headers,
                ).status_code,
                409,
            )
            self.assertEqual(
                client.post(PATH + "?force=true", json=self.body, headers=self.headers).status_code,
                422,
            )
            for raw in (b"{" + b" " * 513, b'{"confirmed":true,"confirmed":false}', b"\xff"):
                self.assertEqual(
                    client.post(
                        PATH,
                        content=raw,
                        headers={**self.headers, "Content-Type": "application/json"},
                    ).status_code,
                    422,
                )
        self.assertFalse(self.latch.armed)

    def test_unsupervised_runtime_and_non_http_origin_have_no_restart_authority(self):
        services = replace(
            self.services, runtime_restart_command=AppRuntimeRestartCommand(self.generation, None)
        )
        with TestClient(create_asgi_app(services=services)) as client:
            response = client.post(PATH, json=self.body, headers=self.headers)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json(), {"detail": "runtime.restart_unavailable"})
        with self.assertRaises(CommandPolicyDenied):
            self.command.admit(
                expected_generation_id=self.generation, command_origin="plugin.example"
            )
        self.assertFalse(self.latch.armed)

    def test_lost_response_after_admission_still_requests_once_and_preserves_failure(self):
        async def exercise():
            async def app(scope, receive, send):
                arm_runtime_restart_after_response(scope)
                self.assertFalse(self.latch.armed)
                raise ConnectionError("client disconnected")

            middleware = RuntimeRolloverAfterResponseMiddleware(
                app, requester=None, restart_requester=self.command.request_after_response
            )
            scope = {"type": "http"}
            with self.assertRaises(ConnectionError):
                await middleware(scope, Mock(), Mock())
            self.assertEqual(scope["state"], {})

        asyncio.run(exercise())
        self.assertTrue(self.latch.operator_restart)

    def test_operator_request_upgrades_plugin_rollover_and_cannot_be_downgraded(self):
        self.assertTrue(self.latch.request())
        self.assertTrue(self.latch.request_operator_restart())
        self.assertFalse(self.latch.request())
        self.assertTrue(self.latch.operator_restart)
