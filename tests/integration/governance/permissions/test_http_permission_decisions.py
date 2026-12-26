from __future__ import annotations

import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
from branespace.app.server.features.governance.permissions.composition import (
    AppPermissionDecisionReader,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    GRANT_MATCHED_REASON,
    HIGH_RISK_REASON,
    LOW_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RAISING_HANDLER_CALLER_PLUGIN_ID,
    RAISING_HANDLER_CAPABILITY_NAME,
    RAISING_HANDLER_PROVIDER_ID,
    RAISING_HANDLER_PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    activate_probe,
    event_ids,
    event_types,
    grant_permission_gate,
    write_raising_handler_caller_fixture,
    write_raising_handler_provider_fixture,
)
from tests.support.http.local_server import LocalHttpTestCase
from tests.support.plugins.lifecycle import (
    initialized_home,
    install_enable_activate_plugin,
)

DECISION_PATH = "/api/v1/permission-decisions/inspect"
PROBE_PARAMS = {"caller_plugin_id": CALLER_PLUGIN_ID, "capability_name": CAPABILITY_NAME}
GATE_PARAMS = {
    "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
    "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
}


class HttpPermissionDecisionSurfaceTests(LocalHttpTestCase):
    def _client(self, home: Path, source: Path = PLUGIN_SOURCE_ROOT) -> TestClient:
        return self.client(create_server_app(app_home=home, plugin_source_roots=(source,)))

    def test_app_server_permission_decision_reader_projects_query_result(self) -> None:
        app_home = activate_probe(initialized_home(self.new_root()))

        result = AppPermissionDecisionReader(
            app_home=app_home,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        ).inspect_decision(
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=CAPABILITY_NAME,
        )

        self.assertEqual(result.app_home, str(app_home))
        self.assertIsNone(result.database_error)
        self.assertIsNone(result.runtime_lifecycle_error)
        self.assertIsNone(result.runtime_activation_error)
        self.assertEqual(result.runtime_failed_import_count, 0)
        self.assertEqual(result.runtime_failed_entrypoint_count, 0)
        self.assertEqual(result.runtime_failed_provider_validation_count, 0)
        self.assertEqual(result.source_error_count, 0)
        self.assertEqual(result.source_conflict_count, 0)
        self.assertEqual(result.caller_plugin_id, CALLER_PLUGIN_ID)
        self.assertEqual(result.capability_name, CAPABILITY_NAME)
        self.assertTrue(result.decision_available)
        self.assertTrue(result.allowed)
        self.assertEqual(result.reason, LOW_RISK_REASON)
        self.assertEqual(result.provider_status, "unambiguous")
        self.assertEqual(result.provider_count, 1)
        self.assertEqual(result.provider_id, PROVIDER_ID)
        self.assertEqual(result.provider_plugin_id, PROVIDER_PLUGIN_ID)
        self.assertEqual(result.risk_class, "low")
        self.assertTrue(result.caller_active)
        self.assertTrue(result.caller_declares_capability)

    def test_permission_decision_endpoint_returns_allowed_low_risk_response(self) -> None:
        app_home = activate_probe(initialized_home(self.new_root()))

        response = self._client(app_home).get(DECISION_PATH, params=PROBE_PARAMS)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "app_home": str(app_home),
                "database_error": None,
                "runtime_lifecycle_error": None,
                "runtime_activation_error": None,
                "runtime_failed_import_count": 0,
                "runtime_failed_entrypoint_count": 0,
                "runtime_failed_provider_validation_count": 0,
                "source_error_count": 0,
                "source_conflict_count": 0,
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "capability_name": CAPABILITY_NAME,
                "decision_available": True,
                "allowed": True,
                "reason": LOW_RISK_REASON,
                "provider_status": "unambiguous",
                "provider_count": 1,
                "provider_id": PROVIDER_ID,
                "provider_plugin_id": PROVIDER_PLUGIN_ID,
                "risk_class": "low",
                "caller_active": True,
                "caller_declares_capability": True,
            },
        )

    def test_permission_decision_endpoint_denies_high_risk_before_grant_then_allows_after_grant(
        self,
    ) -> None:
        app_home = initialized_home(self.new_root())
        install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
        client = self._client(app_home)

        denied = client.get(DECISION_PATH, params=GATE_PARAMS)
        grant_permission_gate(app_home)
        allowed = client.get(DECISION_PATH, params=GATE_PARAMS)

        self.assertEqual(denied.status_code, 200)
        denied_body = denied.json()
        self.assertTrue(denied_body["decision_available"])
        self.assertFalse(denied_body["allowed"])
        self.assertEqual(denied_body["reason"], HIGH_RISK_REASON)
        self.assertEqual(denied_body["provider_id"], PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(denied_body["provider_plugin_id"], PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        self.assertEqual(denied_body["risk_class"], "high")

        self.assertEqual(allowed.status_code, 200)
        allowed_body = allowed.json()
        self.assertTrue(allowed_body["decision_available"])
        self.assertTrue(allowed_body["allowed"])
        self.assertEqual(allowed_body["reason"], GRANT_MATCHED_REASON)
        self.assertEqual(allowed_body["provider_id"], PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(allowed_body["risk_class"], "high")

    def test_permission_decision_endpoint_reports_missing_database_without_creating_it(
        self,
    ) -> None:
        from tests.support.http.local_server import create_permission_inspection_app

        app_home = self.new_root() / ".branespace"

        response = self.client(
            create_permission_inspection_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
        ).get(DECISION_PATH, params=PROBE_PARAMS)

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["app_home"], str(app_home.resolve()))
        self.assertFalse(body["decision_available"])
        self.assertIsNone(body["allowed"])
        self.assertIsNone(body["reason"])
        self.assertEqual(body["database_error"], "Permission persistence is unavailable.")
        self.assertEqual(body["provider_status"], "none")
        self.assertEqual(body["provider_count"], 0)
        self.assertIsNone(body["provider_id"])
        self.assertFalse(database_path(app_home).exists())
        self.assertFalse(app_home.exists())

    def test_permission_decision_endpoint_rejects_invalid_query_parameters(self) -> None:
        app_home = initialized_home(self.new_root())
        client = self._client(app_home)
        invalid_params = (
            {"capability_name": CAPABILITY_NAME},
            {"caller_plugin_id": CALLER_PLUGIN_ID},
            {"caller_plugin_id": "", "capability_name": CAPABILITY_NAME},
            {"caller_plugin_id": " " + CALLER_PLUGIN_ID, "capability_name": CAPABILITY_NAME},
            {"caller_plugin_id": CALLER_PLUGIN_ID, "capability_name": ""},
            {"caller_plugin_id": CALLER_PLUGIN_ID, "capability_name": CAPABILITY_NAME + " "},
        )

        for params in invalid_params:
            with self.subTest(params=params):
                self.assertEqual(
                    client.get(DECISION_PATH, params=params).status_code,
                    422,
                )

    def test_permission_decision_endpoint_reports_missing_reader_service(self) -> None:
        app_home = initialized_home(self.new_root())
        app = create_server_app(
            app_home=app_home,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )
        app.state.services = replace(app.state.services, permission_decision_reader=None)

        response = self.client(app, raise_server_exceptions=False).get(
            DECISION_PATH, params=PROBE_PARAMS
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {"detail": "Permission decision service was not configured."},
        )

    def test_permission_decision_endpoint_does_not_mutate_or_invoke_provider(self) -> None:
        app_home = initialized_home(self.new_root())
        install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
        before_event_types = event_types(app_home)
        before_event_ids = event_ids(app_home)
        before_idempotency_rows = command_idempotency_rows(app_home)

        response = self._client(app_home).get(DECISION_PATH, params=GATE_PARAMS)
        body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertFalse(body["allowed"])
        self.assertEqual(event_types(app_home), before_event_types)
        self.assertEqual(event_ids(app_home), before_event_ids)
        self.assertEqual(command_idempotency_rows(app_home), before_idempotency_rows)
        body_repr = repr(body)
        self.assertNotIn('"permission_gate": "granted"', body_repr)
        self.assertNotIn('"permission_gate":"granted"', body_repr)
        self.assertNotIn("'permission_gate': 'granted'", body_repr)

    def test_permission_decision_endpoint_does_not_invoke_allowed_provider_handler(
        self,
    ) -> None:
        root = self.new_root()
        app_home = initialized_home(root)
        plugin_source_root = root / "plugins"
        write_raising_handler_provider_fixture(plugin_source_root)
        write_raising_handler_caller_fixture(plugin_source_root)
        install_enable_activate_plugin(
            app_home,
            RAISING_HANDLER_PROVIDER_PLUGIN_ID,
            plugin_source_root,
        )
        install_enable_activate_plugin(
            app_home,
            RAISING_HANDLER_CALLER_PLUGIN_ID,
            plugin_source_root,
        )

        response = self._client(app_home, plugin_source_root).get(
            DECISION_PATH,
            params={
                "caller_plugin_id": RAISING_HANDLER_CALLER_PLUGIN_ID,
                "capability_name": RAISING_HANDLER_CAPABILITY_NAME,
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["decision_available"])
        self.assertTrue(body["allowed"])
        self.assertEqual(body["reason"], LOW_RISK_REASON)
        self.assertEqual(body["provider_status"], "unambiguous")
        self.assertEqual(body["provider_count"], 1)
        self.assertEqual(body["provider_id"], RAISING_HANDLER_PROVIDER_ID)
        self.assertEqual(body["provider_plugin_id"], RAISING_HANDLER_PROVIDER_PLUGIN_ID)
        self.assertEqual(body["risk_class"], "low")
        self.assertTrue(body["caller_active"])
        self.assertTrue(body["caller_declares_capability"])

    def test_permission_decision_endpoint_does_not_trigger_runtime_observations(self) -> None:
        app_home = initialized_home(self.new_root())
        install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)

        response = self._client(app_home).get(DECISION_PATH, params=PROBE_PARAMS)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, event_types(app_home))

    def test_permission_decision_endpoint_ignores_source_and_provider_query_parameters(
        self,
    ) -> None:
        app_home = activate_probe(initialized_home(self.new_root()))
        before_event_ids = event_ids(app_home)
        client = self._client(app_home)

        baseline_response = client.get(DECISION_PATH, params=PROBE_PARAMS)
        spoofed_response = client.get(
            DECISION_PATH,
            params={
                **PROBE_PARAMS,
                "provider_id": "ai.branespace.ignored.provider",
                "plugin_source_root": "ignored-plugin-source-root",
                "plugin_source_roots": "ignored-plugin-source-roots",
                "source_root": "ignored-source-root",
                "source_roots": "ignored-source-roots",
            },
        )
        baseline_body = baseline_response.json()
        body = spoofed_response.json()
        body_repr = repr(body)

        self.assertEqual(baseline_response.status_code, 200)
        self.assertEqual(spoofed_response.status_code, 200)
        self.assertEqual(body, baseline_body)
        self.assertTrue(body["allowed"])
        self.assertEqual(body["source_error_count"], 0)
        self.assertEqual(body["source_conflict_count"], 0)
        self.assertEqual(body["provider_id"], PROVIDER_ID)
        self.assertNotIn("ai.branespace.ignored.provider", body_repr)
        self.assertNotIn("ignored-plugin-source-root", body_repr)
        self.assertNotIn("ignored-plugin-source-roots", body_repr)
        self.assertNotIn("ignored-source-root", body_repr)
        self.assertNotIn("ignored-source-roots", body_repr)
        self.assertNotIn("requested_provider_id", body)
        self.assertNotIn("plugin_source_root", body)
        self.assertNotIn("plugin_source_roots", body)
        self.assertNotIn("source_root", body)
        self.assertNotIn("source_roots", body)
        self.assertEqual(event_ids(app_home), before_event_ids)


def command_idempotency_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT idempotency_key, state, selected_provider_id, invocation_id
            FROM command_idempotency
            ORDER BY created_at, idempotency_key
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


if __name__ == "__main__":
    unittest.main()
