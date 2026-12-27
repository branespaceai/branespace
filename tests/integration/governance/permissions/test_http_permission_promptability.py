from __future__ import annotations

import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.features.governance.permissions.composition import (
    AppPermissionPromptabilityReader,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.capabilities.admission import (
    HIGH_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    grant_and_revoke_permission_gate,
    grant_permission_gate,
    initialized_permission_gate_home,
    permission_grant_rows,
    plugin_lifecycle_rows,
    remove_canonical_grant_projection,
)
from tests.support.capabilities.local_http import assert_no_permission_prompt_events
from tests.support.capabilities.local_http_surface import (
    capability_invocation_trace_events,
    command_idempotency_rows,
    event_types,
)
from tests.support.http.fakes import StaticStatusService
from tests.support.http.local_server import (
    LocalHttpTestCase,
    create_permission_inspection_app,
)
from tests.support.substrate.home import initialized_home

PROMPTABILITY_PATH = "/api/v1/permission-promptability/system-gate"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}


class HttpPermissionPromptabilitySurfaceTests(LocalHttpTestCase):
    def _client(self, home: Path) -> TestClient:
        return self.client(
            create_permission_inspection_app(
                app_home=home, plugin_source_roots=(PLUGIN_SOURCE_ROOT,)
            )
        )

    def test_app_server_permission_promptability_reader_projects_query_result(self) -> None:
        app_home = initialized_permission_gate_home(self.new_root())

        result = AppPermissionPromptabilityReader(
            app_home=app_home,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        ).inspect_system_gate()

        self.assertEqual(result.app_home, str(app_home))
        self.assertEqual(result.source_surface, "local_http")
        self.assertEqual(result.diagnostic_source, "local_http_capability_invocation_preflight")
        self.assertEqual(result.caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(result.capability_name, PERMISSION_GATE_CAPABILITY_NAME)
        self.assertIsNone(result.requested_provider_id)
        self.assertEqual(result.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(result.selected_provider_plugin_id, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        self.assertEqual(result.selected_capability_name, PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(result.selected_risk_class, "high")
        self.assertEqual(result.preflight_state, "admission_denied")
        self.assertEqual(result.preflight_reason, HIGH_RISK_REASON)
        self.assertEqual(result.admission_state, "denied")
        self.assertEqual(result.admission_reason, HIGH_RISK_REASON)
        self.assertFalse(result.permission_allowed)
        self.assertEqual(result.permission_reason, HIGH_RISK_REASON)
        self.assertTrue(result.caller_active)
        self.assertTrue(result.caller_declares_capability)
        self.assertFalse(result.handler_ready)
        self.assertEqual(result.effective_grant_state, "absent")
        self.assertEqual(result.promptability, "promptable")
        self.assertEqual(
            result.promptability_reason,
            "permission grant required for selected high-risk provider",
        )
        self.assertEqual(result.missing_subject_facts, ())
        self.assertIsNone(result.database_error)
        self.assertIsNone(result.grant_read_error)

    def test_promptability_endpoint_requires_authority_before_storage_or_query_echo(
        self,
    ) -> None:
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            with self.subTest(headers=headers):
                app_home = self.new_root() / ".branespace"

                response = self._client(app_home).get(
                    PROMPTABILITY_PATH,
                    headers=headers,
                    params={
                        "caller_plugin_id": "spoofed.caller",
                        "capability_name": "spoofed.capability",
                        "payload_json": '{"secret":"must-not-echo"}',
                    },
                )

                self.assertEqual(response.status_code, 401)
                self.assertFalse(app_home.exists())
                self.assertFalse(database_path(app_home).exists())
                self.assertNotIn("spoofed.caller", response.text)
                self.assertNotIn("spoofed.capability", response.text)
                self.assertNotIn("must-not-echo", response.text)

    def _assert_promptable_before_grant(self, app_home: Path, body: dict) -> None:
        self.assertEqual(body["app_home"], str(app_home))
        self.assertEqual(body["source_surface"], "local_http")
        self.assertEqual(body["diagnostic_source"], "local_http_capability_invocation_preflight")
        self.assertIsNone(body["runtime_lifecycle_error"])
        self.assertIsNone(body["runtime_activation_error"])
        self.assertEqual(body["runtime_failed_import_count"], 0)
        self.assertEqual(body["runtime_failed_entrypoint_count"], 0)
        self.assertEqual(body["runtime_failed_provider_validation_count"], 0)
        self.assertEqual(body["source_error_count"], 0)
        self.assertEqual(body["source_conflict_count"], 0)
        self.assertEqual(body["caller_plugin_id"], PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(body["capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
        self.assertIsNone(body["requested_provider_id"])
        self.assertEqual(body["selected_provider_id"], PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(body["selected_provider_plugin_id"], PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        self.assertEqual(body["selected_capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(body["selected_risk_class"], "high")
        self.assertEqual(body["preflight_state"], "admission_denied")
        self.assertEqual(body["admission_state"], "denied")
        self.assertFalse(body["permission_allowed"])
        self.assertFalse(body["handler_ready"])
        self.assertEqual(body["effective_grant_state"], "absent")
        self.assertEqual(body["promptability"], "promptable")
        self.assertEqual(
            body["promptability_reason"],
            "permission grant required for selected high-risk provider",
        )
        self.assertEqual(body["missing_subject_facts"], [])
        self.assertIsNone(body["database_error"])
        self.assertIsNone(body["grant_read_error"])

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

    def test_promptability_endpoint_reports_missing_database_without_creating_storage(
        self,
    ) -> None:
        app_home = self.new_root() / ".branespace"

        response = self._client(app_home).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)
        body = response.json()

        self.assertFalse(app_home.exists())
        self.assertFalse(database_path(app_home).exists())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["app_home"], str(app_home.resolve()))
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["promptability_reason"], "diagnostic unavailable")
        self.assertEqual(body["effective_grant_state"], "unavailable")
        self.assertEqual(body["database_error"], "Permission persistence is unavailable.")

    def test_promptability_endpoint_reports_grant_read_error_as_not_promptable(
        self,
    ) -> None:
        app_home = initialized_permission_gate_home(self.new_root())
        remove_canonical_grant_projection(app_home)
        before_event_types = event_types(app_home)

        response = self._client(app_home).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)

        body = response.json()
        self.assertEqual(event_types(app_home), before_event_types)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["promptability_reason"], "diagnostic unavailable")
        self.assertEqual(body["effective_grant_state"], "unavailable")
        self.assertIsNotNone(body["grant_read_error"])
        self.assertEqual(
            body["grant_read_error"],
            "Permission grants contradict canonical authority or are unavailable.",
        )

    def test_promptability_endpoint_reports_source_only_plugins_as_not_promptable(
        self,
    ) -> None:
        app_home = initialized_home(self.new_root())

        response = self._client(app_home).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["promptability_reason"], "selected provider metadata unavailable")
        self.assertEqual(body["effective_grant_state"], "unknown")
        self.assertIn("selected_provider_id", body["missing_subject_facts"])
        self.assertIn("selected_risk_class", body["missing_subject_facts"])
        self.assertFalse(body["caller_active"])
        self.assertFalse(body["caller_declares_capability"])

    def test_promptability_endpoint_reports_missing_services(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        app = create_asgi_app(services=HttpServices(status_service=StaticStatusService(status)))

        no_verifier = self.client(app).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)

        app_home = initialized_home(self.new_root())
        app_with_reader_removed = create_permission_inspection_app(
            app_home=app_home,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )
        app_with_reader_removed.state.services = replace(
            app_with_reader_removed.state.services,
            permission_promptability_reader=None,
        )
        no_reader = self.client(app_with_reader_removed).get(
            PROMPTABILITY_PATH,
            headers=AUTHORIZATION,
        )

        self.assertEqual(no_verifier.status_code, 503)
        self.assertEqual(
            no_verifier.json(),
            {"detail": "Permission promptability service was not configured."},
        )
        self.assertEqual(no_reader.status_code, 503)
        self.assertEqual(
            no_reader.json(),
            {"detail": "Permission promptability service was not configured."},
        )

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

    def test_promptability_endpoint_does_not_mutate_or_invoke_provider(self) -> None:
        def snapshot(home: Path):
            return (
                event_types(home),
                event_ids(home),
                command_idempotency_rows(home),
                capability_invocation_trace_events(home),
                permission_grant_rows(home),
                plugin_lifecycle_rows(home),
            )

        for grant_active in (False, True):
            with self.subTest(grant_active=grant_active):
                app_home = initialized_permission_gate_home(self.new_root())
                if grant_active:
                    grant_permission_gate(app_home)
                before = snapshot(app_home)
                client = self._client(app_home)
                response = client.get(PROMPTABILITY_PATH, headers=AUTHORIZATION)

                self.assertEqual(response.status_code, 200)
                body = response.json()
                self.assertEqual(snapshot(app_home), before)
                assert_no_permission_prompt_events(self, event_types(app_home))
                self.assertNotIn('"permission_gate": "granted"', repr(body))
                self.assertNotIn('"permission_gate":"granted"', repr(body))
                self.assertNotIn("'permission_gate': 'granted'", repr(body))
                if grant_active:
                    self._assert_not_promptable_after_grant(body)
                else:
                    with self.subTest(query="before grant"):
                        self._assert_promptable_before_grant(app_home, body)
                    with self.subTest(query="spoofed subject and source"):
                        self._assert_ignores_spoofed_query(client, body)
                        self.assertEqual(snapshot(app_home), before)


def event_ids(app_home: Path) -> tuple[str, ...]:
    if not database_path(app_home).is_file():
        return ()
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.id for event in SQLiteEventStore(connection).list_events())


if __name__ == "__main__":
    unittest.main()
