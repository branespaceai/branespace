from __future__ import annotations

import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.support.capabilities.admission import (
    HIGH_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    grant_and_revoke_permission_gate,
    initialized_permission_gate_home,
)
from tests.support.http.local_server import (
    LocalHttpTestCase,
    create_permission_inspection_app,
)

PROMPTABILITY_PATH = "/api/v1/permission-promptability/system-gate"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}


class HttpPermissionPromptabilitySurfaceTests(LocalHttpTestCase):
    def _client(self, home: Path) -> TestClient:
        return self.client(
            create_permission_inspection_app(
                app_home=home, plugin_source_roots=(PLUGIN_SOURCE_ROOT,)
            )
        )

    def _promptable_before_grant(self, app_home: Path) -> dict:
        return {
            "app_home": str(app_home),
            "source_surface": "local_http",
            "diagnostic_source": "local_http_capability_invocation_preflight",
            "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
            "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
            "requested_provider_id": None,
            "selected_provider_id": PERMISSION_GATE_PROVIDER_ID,
            "selected_provider_plugin_id": PERMISSION_GATE_PROVIDER_PLUGIN_ID,
            "selected_capability_name": PERMISSION_GATE_CAPABILITY_NAME,
            "selected_risk_class": "high",
            "preflight_state": "admission_denied",
            "preflight_reason": HIGH_RISK_REASON,
            "admission_state": "denied",
            "admission_reason": HIGH_RISK_REASON,
            "permission_allowed": False,
            "permission_reason": HIGH_RISK_REASON,
            "caller_active": True,
            "caller_declares_capability": True,
            "handler_ready": False,
            "effective_grant_state": "absent",
            "promptability": "promptable",
            "promptability_reason": "permission grant required for selected high-risk provider",
            "missing_subject_facts": (),
            "database_error": None,
            "grant_read_error": None,
            "runtime_lifecycle_error": None,
            "runtime_activation_error": None,
            "runtime_failed_import_count": 0,
            "runtime_failed_entrypoint_count": 0,
            "runtime_failed_provider_validation_count": 0,
            "source_error_count": 0,
            "source_conflict_count": 0,
        }

    def _assert_not_promptable_after_grant(self, body: dict) -> None:
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["promptability_reason"], "permission already admitted")
        self.assertEqual(body["effective_grant_state"], "active")
        self.assertEqual(body["preflight_state"], "ready")
        self.assertEqual(body["admission_state"], "admitted")
        self.assertTrue(body["permission_allowed"])
        self.assertTrue(body["handler_ready"])

    def test_promptability_endpoint_reports_promptable_after_revoke(self) -> None:
        app_home = initialized_permission_gate_home(self.new_root())
        grant_and_revoke_permission_gate(app_home)

        response = self._client(app_home).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["promptability"], "promptable")
        self.assertEqual(body["effective_grant_state"], "revoked")
        self.assertEqual(body["preflight_state"], "admission_denied")
        self.assertEqual(body["admission_state"], "denied")
        self.assertFalse(body["permission_allowed"])

    def _assert_ignores_spoofed_query(self, client: TestClient, baseline: dict) -> None:
        spoofed = client.get(
            PROMPTABILITY_PATH,
            headers=AUTHORIZATION,
            params={
                "caller_plugin_id": "ai.branespace.spoofed.caller",
                "capability_name": "spoofed.capability.invoke",
                "provider_id": "ai.branespace.spoofed.provider",
                "payload_json": '{"secret":"payload-secret-123"}',
                "risk_class": "low",
                "actor_id": "spoofed-actor",
                "source_root": "ignored-source-root",
                "source_roots": "ignored-source-roots",
                "plugin_source_root": "ignored-plugin-source-root",
                "plugin_source_roots": "ignored-plugin-source-roots",
                "idempotency_key": "ignored-idempotency-key",
            },
        )

        self.assertEqual(spoofed.status_code, 200)
        self.assertEqual(spoofed.json(), baseline)
        response_text = spoofed.text
        self.assertNotIn("spoofed.caller", response_text)
        self.assertNotIn("spoofed.capability", response_text)
        self.assertNotIn("spoofed.provider", response_text)
        self.assertNotIn("payload-secret-123", response_text)
        self.assertNotIn("spoofed-actor", response_text)
        self.assertNotIn("ignored-source-root", response_text)
        self.assertNotIn("ignored-source-roots", response_text)
        self.assertNotIn("ignored-plugin-source-root", response_text)
        self.assertNotIn("ignored-plugin-source-roots", response_text)
        self.assertNotIn("ignored-idempotency-key", response_text)


def event_ids(app_home: Path) -> tuple[str, ...]:
    if not database_path(app_home).is_file():
        return ()
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.id for event in SQLiteEventStore(connection).list_events())


if __name__ == "__main__":
    unittest.main()
