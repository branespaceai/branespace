from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.main import create_server_app
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.command_idempotency import MAX_IDEMPOTENCY_KEY_LENGTH
from branespace.kernel.domain.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.contracts.services import HttpServices
from tests.test_capability_admission_inspection import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_PLUGIN_ID,
    initialized_home,
    install_enable_activate_plugin,
)
from tests.test_capability_invocations import (
    CAPTURING_CALLER_PLUGIN_ID,
    CAPTURING_CAPABILITY_NAME,
    CAPTURING_PROVIDER_PLUGIN_ID,
    FAILING_CALLER_PLUGIN_ID,
    FAILING_CAPABILITY_NAME,
    FAILING_PROVIDER_PLUGIN_ID,
    write_capturing_caller_fixture,
    write_capturing_provider_fixture,
    write_failing_caller_fixture,
    write_failing_provider_fixture,
)
from tests.test_http_status import StaticStatusService

AUTHORIZATION = {"Authorization": "Bearer local-secret"}
IDEMPOTENCY = {"Idempotency-Key": "request-1"}


class HttpCapabilityInvocationTests(unittest.TestCase):
    def test_post_requires_authority_before_body_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    local_http_command_authority_token_factory=lambda: "local-secret",
                )
            ).post("/api/v1/capability-invocations", data="not-json")

            self.assertEqual(response.status_code, 401)
            self.assertFalse(app_home.exists())
            self.assertFalse(database_path(app_home).exists())
            self.assertNotIn("not-json", response.text)

    def test_post_rejects_body_spoofed_command_origin_and_idempotency_fields(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    local_http_command_authority_token_factory=lambda: "local-secret",
                )
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                    "payload": {},
                    "command_origin": "local.cli",
                    "idempotency_key": "request-1",
                    "secret_token_123": "must-not-echo",
                },
            )

            self.assertEqual(response.status_code, 422)
            self.assertNotIn("system.provider_probe", response.text)
            self.assertNotIn("secret_token_123", response.text)
            self.assertNotIn("must-not-echo", response.text)
            self.assertEqual(len(command_idempotency_rows(app_home)), 0)

    def test_post_ready_first_attempt_invokes_and_returns_response_envelope(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    local_http_command_authority_token_factory=lambda: "local-secret",
                )
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=valid_request_body(payload={"client_secret": "payload-secret-456"}),
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["command_origin"], "local.http")
            self.assertEqual(body["result_state"], "completed")
            self.assertEqual(body["response_envelope"]["data"]["probe"], "system.provider_probe")
            self.assertNotIn("payload-secret-456", response.text)

    def test_post_nested_provider_response_data_serializes_as_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_capturing_provider_fixture(plugin_source_root)
            write_capturing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CAPTURING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CAPTURING_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                    local_http_command_authority_token_factory=lambda: "local-secret",
                ),
                raise_server_exceptions=False,
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json={
                    "caller_plugin_id": CAPTURING_CALLER_PLUGIN_ID,
                    "capability_name": CAPTURING_CAPABILITY_NAME,
                    "payload": {"nested": {"items": [1]}},
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["result_state"], "completed")
            self.assertEqual(body["response_envelope"]["data"]["nested_items"], [1])

    def test_post_duplicate_completed_returns_metadata_without_response_envelope(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            client = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    local_http_command_authority_token_factory=lambda: "local-secret",
                )
            )
            request_body = valid_request_body(payload={"client": "http"})

            first = client.post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=request_body,
            )
            second = client.post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=request_body,
            )

            self.assertEqual(first.status_code, 200)
            self.assertEqual(first.json()["result_state"], "completed")
            self.assertEqual(second.status_code, 200)
            body = second.json()
            self.assertEqual(body["result_state"], "duplicate_completed")
            self.assertIsNone(body["response_envelope"])
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 1)

    def test_post_same_key_different_payload_returns_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            client = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    local_http_command_authority_token_factory=lambda: "local-secret",
                )
            )

            first = client.post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=valid_request_body(payload={"value": 1}),
            )
            second = client.post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=valid_request_body(payload={"value": 2}),
            )

            self.assertEqual(first.status_code, 200)
            self.assertEqual(first.json()["result_state"], "completed")
            self.assertEqual(second.status_code, 409)
            self.assertEqual(second.json()["result_state"], "idempotency_conflict")
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 1)

    def test_post_missing_database_does_not_create_home_or_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    local_http_command_authority_token_factory=lambda: "local-secret",
                )
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=valid_request_body(payload={}),
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["result_state"], "unavailable")
            self.assertEqual(body["result_reason"], "capability admission unavailable.")
            self.assertIsNone(body["invocation_state"])
            self.assertFalse(app_home.exists())
            self.assertFalse(database_path(app_home).exists())

    def test_post_invalid_caller_and_capability_strings_reject_before_side_effects(
        self,
    ) -> None:
        cases = (
            ("caller_plugin_id", ""),
            ("caller_plugin_id", " padded.caller "),
            ("capability_name", ""),
            ("capability_name", " padded.capability "),
        )
        for field_name, value in cases:
            with (
                self.subTest(field_name=field_name, value=value),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                app_home = initialized_home(Path(tmpdir))
                install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
                install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
                body = valid_request_body(payload={})
                body[field_name] = value

                response = TestClient(
                    create_server_app(
                        app_home=app_home,
                        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                        local_http_command_authority_token_factory=lambda: "local-secret",
                    ),
                    raise_server_exceptions=False,
                ).post(
                    "/api/v1/capability-invocations",
                    headers={**AUTHORIZATION, **IDEMPOTENCY},
                    json=body,
                )

                self.assertEqual(response.status_code, 422)
                self.assertEqual(len(command_idempotency_rows(app_home)), 0)
                self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)

    def test_post_missing_payload_rejects_before_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    local_http_command_authority_token_factory=lambda: "local-secret",
                ),
                raise_server_exceptions=False,
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                },
            )

            self.assertEqual(response.status_code, 422)
            self.assertEqual(len(command_idempotency_rows(app_home)), 0)
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)

    def test_post_too_long_idempotency_key_rejects_before_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            headers = {
                **AUTHORIZATION,
                "Idempotency-Key": "x" * (MAX_IDEMPOTENCY_KEY_LENGTH + 1),
            }

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    local_http_command_authority_token_factory=lambda: "local-secret",
                ),
                raise_server_exceptions=False,
            ).post(
                "/api/v1/capability-invocations",
                headers=headers,
                json=valid_request_body(payload={}),
            )

            self.assertEqual(response.status_code, 422)
            self.assertEqual(len(command_idempotency_rows(app_home)), 0)
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)

    def test_post_provider_failure_returns_bounded_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_failing_provider_fixture(plugin_source_root)
            write_failing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, FAILING_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, FAILING_CALLER_PLUGIN_ID, plugin_source_root)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                    local_http_command_authority_token_factory=lambda: "local-secret",
                )
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json={
                    "caller_plugin_id": FAILING_CALLER_PLUGIN_ID,
                    "capability_name": FAILING_CAPABILITY_NAME,
                    "payload": {},
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["result_state"], "failed")
            self.assertEqual(body["invocation_state"], "provider_failed")
            self.assertIsNone(body["response_envelope"])
            self.assertNotIn("secret-token-123", response.text)

    def test_post_service_missing_returns_503(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        app = create_asgi_app(services=HttpServices(status_service=StaticStatusService(status)))

        response = TestClient(app).post(
            "/api/v1/capability-invocations",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=valid_request_body(payload={}),
        )

        self.assertEqual(response.status_code, 503)


def valid_request_body(*, payload: dict[str, object]) -> dict[str, object]:
    return {
        "caller_plugin_id": CALLER_PLUGIN_ID,
        "capability_name": CAPABILITY_NAME,
        "payload": payload,
    }


def command_idempotency_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    if not database_path(app_home).is_file():
        return ()
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT state, failure_category, failure_reason, created_at, expires_at
            FROM command_idempotency
            ORDER BY created_at, idempotency_key
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


def capability_invocation_trace_events(app_home: Path):
    if not database_path(app_home).is_file():
        return ()
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events_by_type(
            event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,)
        )


if __name__ == "__main__":
    unittest.main()
