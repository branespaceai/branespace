from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.services.governance.permissions.commands import revoke_permission
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.integration.governance.permissions.http_fixture import PermissionHttpTestCase
from tests.support.capabilities.admission import (
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PLUGIN_SOURCE_ROOT,
    grant_and_revoke_permission_gate,
    grant_permission_gate,
    initialized_permission_gate_home,
    permission_grant_rows,
    remove_canonical_grant_projection,
)
from tests.support.capabilities.local_http import (
    assert_no_permission_prompt_events,
    event_types,
)
from tests.support.capabilities.local_http_surface import (
    capability_invocation_trace_events,
    command_idempotency_rows,
    permission_gate_request_body,
)
from tests.support.http.local_server import (
    create_permission_recovery_app,
    create_server_app_with_local_secret,
)

RECOVERY_PATH = "/api/v1/permission-recovery/system-gate"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}
IDEMPOTENCY = {"Idempotency-Key": "request-1"}


class HttpPermissionRecoverySurfaceTests(PermissionHttpTestCase):
    def _mounted_client(self, home: Path) -> TestClient:
        return self.client(
            create_server_app_with_local_secret(
                app_home=home, plugin_source_roots=(PLUGIN_SOURCE_ROOT,)
            )
        )

    def _recovery_client(self, home: Path) -> TestClient:
        return self.client(
            create_permission_recovery_app(app_home=home, plugin_source_roots=(PLUGIN_SOURCE_ROOT,))
        )

    def test_recovery_requires_authority_before_storage_or_request_echo(self) -> None:
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            with self.subTest(headers=headers):
                app_home = self.new_root() / ".branespace"

                response = self._recovery_client(app_home).post(
                    RECOVERY_PATH,
                    headers=headers,
                    params={
                        "caller_plugin_id": "spoofed.caller",
                        "capability_name": "spoofed.capability",
                    },
                    json={"payload": {"secret": "must-not-echo"}},
                )

                self.assertEqual(response.status_code, 401)
                self.assertFalse(app_home.exists())
                self.assertFalse(database_path(app_home).exists())
                self.assertNotIn("spoofed.caller", response.text)
                self.assertNotIn("spoofed.capability", response.text)
                self.assertNotIn("must-not-echo", response.text)

    def test_recovery_endpoint_recovers_before_grant_without_idempotency_or_trace(
        self,
    ) -> None:
        app_home = initialized_permission_gate_home(self.new_root())
        before_event_types = event_types(app_home)

        response = self._mounted_client(app_home).post(
            RECOVERY_PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json={
                "caller_plugin_id": "spoofed.caller",
                "payload": {"secret": "must-not-echo"},
            },
        )
        body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["recovery_state"], "recovered")
        self.assertEqual(body["promptability"], "promptable")
        self.assertEqual(body["effective_grant_state_before"], "absent")
        self.assertEqual(body["caller_plugin_id"], PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(body["capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(body["selected_provider_id"], PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(body["selected_risk_class"], "high")
        self.assertEqual(body["grant_status"], "active")
        self.assertIsNone(body["granted_by"])
        self.assertFalse(body["already_granted"])
        self.assertFalse(body["reactivated"])
        self.assertNotIn("app_home", body)
        self.assertNotIn("command_name", body)
        self.assertNotIn("command_origin", body)
        self.assertNotIn("must-not-echo", response.text)
        self.assertNotIn("request-1", response.text)
        self.assertEqual(len(permission_grant_rows(app_home)), 1)
        self.assertEqual(command_idempotency_rows(app_home), ())
        self.assertEqual(capability_invocation_trace_events(app_home), ())
        after_event_types = event_types(app_home)
        self.assertEqual(
            after_event_types[len(before_event_types) :],
            ("kernel.permission.granted",),
        )
        assert_no_permission_prompt_events(self, after_event_types)

    def test_recovery_endpoint_reports_not_recovered_after_active_grant(self) -> None:
        app_home = initialized_permission_gate_home(self.new_root())
        grant_permission_gate(app_home)
        before_event_types = event_types(app_home)
        before_grants = permission_grant_rows(app_home)

        response = self._mounted_client(app_home).post(RECOVERY_PATH, headers=AUTHORIZATION)
        body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["recovery_state"], "not_recovered")
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["promptability_reason"], "permission already admitted")
        self.assertEqual(body["effective_grant_state_before"], "active")
        self.assertIsNone(body["grant_status"])
        self.assertEqual(event_types(app_home), before_event_types)
        self.assertEqual(permission_grant_rows(app_home), before_grants)
        self.assertEqual(command_idempotency_rows(app_home), ())
        self.assertEqual(capability_invocation_trace_events(app_home), ())

    def test_recovery_endpoint_reactivates_revoked_grant(self) -> None:
        app_home = initialized_permission_gate_home(self.new_root())
        grant_and_revoke_permission_gate(app_home)
        before_event_types = event_types(app_home)

        response = self._mounted_client(app_home).post(RECOVERY_PATH, headers=AUTHORIZATION)
        body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["recovery_state"], "recovered")
        self.assertEqual(body["effective_grant_state_before"], "revoked")
        self.assertTrue(body["reactivated"])
        self.assertFalse(body["already_granted"])
        grant_rows = permission_grant_rows(app_home)
        self.assertEqual(len(grant_rows), 1)
        self.assertEqual(grant_rows[0]["status"], "active")
        self.assertIsNone(grant_rows[0]["revoked_by"])
        self.assertIsNone(grant_rows[0]["revoked_at"])
        self.assertEqual(
            event_types(app_home)[len(before_event_types) :],
            ("kernel.permission.granted",),
        )

    def test_recovery_endpoint_reports_missing_database_without_initializing_storage(
        self,
    ) -> None:
        app_home = self.new_root() / ".branespace"

        response = self._recovery_client(app_home).post(RECOVERY_PATH, headers=AUTHORIZATION)
        body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertFalse(app_home.exists())
        self.assertFalse(database_path(app_home).exists())
        self.assertEqual(body["recovery_state"], "not_recovered")
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["effective_grant_state_before"], "unavailable")
        self.assertIsNone(body["grant_status"])

    def test_recovery_endpoint_reports_grant_read_error_without_mutation(self) -> None:
        app_home = initialized_permission_gate_home(self.new_root())
        remove_canonical_grant_projection(app_home)
        before_event_types = event_types(app_home)

        response = self._mounted_client(app_home).post(RECOVERY_PATH, headers=AUTHORIZATION)
        body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["recovery_state"], "not_recovered")
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["promptability_reason"], "diagnostic unavailable")
        self.assertEqual(body["effective_grant_state_before"], "unavailable")
        self.assertEqual(event_types(app_home), before_event_types)
        self.assertEqual(command_idempotency_rows(app_home), ())
        self.assertEqual(capability_invocation_trace_events(app_home), ())

    def test_mounted_inspections_follow_recovery_and_cli_revocation(self) -> None:
        home = initialized_permission_gate_home(self.new_root())
        client = self._mounted_client(home)
        subject = {
            "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
            "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
        }

        def inspect(state: str, allowed: bool) -> None:
            before = event_types(home)
            decision = client.get("/api/v1/permission-decisions/inspect", params=subject)
            prompt = client.get(
                "/api/v1/permission-promptability/system-gate", headers=AUTHORIZATION
            )
            self.assertEqual(decision.status_code, 200)
            self.assertEqual(prompt.status_code, 200)
            self.assertIs(decision.json()["allowed"], allowed)
            body = prompt.json()
            self.assertEqual(body["effective_grant_state"], state)
            self.assertIs(body["permission_allowed"], allowed)
            self.assertEqual(body["promptability"], "not_promptable" if allowed else "promptable")
            self.assertEqual(event_types(home), before)

        inspect("absent", False)
        recovered = client.post(RECOVERY_PATH, headers=AUTHORIZATION)
        self.assertEqual(recovered.status_code, 200)
        self.assertEqual(recovered.json()["recovery_state"], "recovered")
        inspect("active", True)
        revoke_permission(
            home=home, **subject, risk_class="high", command_origin=LOCAL_CLI_COMMAND_ORIGIN
        )
        inspect("revoked", False)
        self.assertEqual(capability_invocation_trace_events(home), ())
        self.assertEqual(command_idempotency_rows(home), ())

    def test_recovery_endpoint_enables_resubmitted_permission_gate_invocation(
        self,
    ) -> None:
        app_home = initialized_permission_gate_home(self.new_root())
        client = self._mounted_client(app_home)

        denied = client.post(
            "/api/v1/capability-invocations",
            headers={**AUTHORIZATION, "Idempotency-Key": "denied-attempt"},
            json=permission_gate_request_body(payload={}),
        )
        recovered = client.post(RECOVERY_PATH, headers=AUTHORIZATION)
        admitted = client.post(
            "/api/v1/capability-invocations",
            headers={**AUTHORIZATION, "Idempotency-Key": "admitted-attempt"},
            json=permission_gate_request_body(payload={}),
        )

        self.assertEqual(denied.status_code, 200)
        self.assertEqual(denied.json()["result_state"], "admission_denied")
        self.assertEqual(recovered.status_code, 200)
        self.assertEqual(recovered.json()["recovery_state"], "recovered")
        self.assertEqual(admitted.status_code, 200)
        self.assertEqual(admitted.json()["result_state"], "completed")
        self.assertEqual(
            admitted.json()["response_envelope"]["data"]["permission_gate"],
            "granted",
        )


if __name__ == "__main__":
    unittest.main()
