from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.capability_invocations import AppCapabilityInvocationCommand
from branespace.app.server.main import create_server_app
from branespace.app.services.capability_invocation_preflights import (
    LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
)
from branespace.app.services.permissions.commands import grant_permission
from branespace.app.services.plugin_runtime import PluginRuntimeLoadingResult
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.command_idempotency import MAX_IDEMPOTENCY_KEY_LENGTH
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.contracts.services import HttpServices
from tests.test_capability_admission_inspection import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_PLUGIN_ID,
    grant_and_revoke_permission_gate,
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
from tests.test_model_inference_invocation import (
    MODEL_CALLER_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    model_request,
    write_model_caller_fixture,
    write_model_provider_fixture,
)
from tests.test_model_inference_scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)

AUTHORIZATION = {"Authorization": "Bearer local-secret"}
IDEMPOTENCY = {"Idempotency-Key": "request-1"}


class HttpCapabilityInvocationTests(unittest.TestCase):
    def test_server_command_forwards_its_startup_runtime_generation(self) -> None:
        runtime_generation = PluginRuntimeLoadingResult.empty()
        command = AppCapabilityInvocationCommand(
            app_home=Path("/tmp/brane-home"),
            plugin_source_roots=(Path("/tmp/plugins"),),
            runtime_loading_result=runtime_generation,
        )
        projection = object()

        with (
            patch(
                "branespace.app.server.capability_invocations.invoke_capability_from_local_http",
                return_value=object(),
            ) as invoke,
            patch(
                "branespace.app.server.capability_invocations."
                "capability_invocation_command_projection_from_result",
                return_value=projection,
            ),
        ):
            result = command.invoke(
                authority_scope="local",
                idempotency_key="request-1",
                caller_plugin_id="fixture.caller",
                capability_name="fixture.capability",
                provider_id=None,
                payload={},
            )

        self.assertIs(result, projection)
        self.assertIs(invoke.call_args.kwargs["runtime_loading_result"], runtime_generation)

    def test_post_requires_authority_before_body_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).post("/api/v1/capability-invocations", content="not-json")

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
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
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
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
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

    def test_post_permission_gate_before_grant_denies_without_idempotency_or_trace(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            before_event_types = event_types(app_home)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=permission_gate_request_body(
                    payload={"client_secret": "deny-secret-456"},
                ),
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["result_state"], "admission_denied")
            self.assertEqual(
                body["result_reason"],
                "risk class high requires an explicit grant.",
            )
            self.assertIsNone(body["idempotency_state"])
            self.assertIsNone(body["request_envelope"])
            self.assertIsNone(body["response_envelope"])
            self.assertNotIn("deny-secret-456", response.text)
            self.assertEqual(len(command_idempotency_rows(app_home)), 0)
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)
            self.assertEqual(event_types(app_home), before_event_types)

    def test_post_permission_gate_after_revoke_denies_without_idempotency_or_trace(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            grant_and_revoke_permission_gate(app_home)
            before_event_types = event_types(app_home)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=permission_gate_request_body(
                    payload={"client_secret": "revoked-secret-456"},
                ),
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["result_state"], "admission_denied")
            self.assertEqual(
                body["result_reason"],
                "risk class high requires an explicit grant.",
            )
            self.assertIsNone(body["idempotency_state"])
            self.assertIsNone(body["request_envelope"])
            self.assertIsNone(body["response_envelope"])
            self.assertNotIn("revoked-secret-456", response.text)
            self.assertEqual(len(command_idempotency_rows(app_home)), 0)
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)
            self.assertEqual(event_types(app_home), before_event_types)

    def test_post_permission_gate_after_cli_grant_completes_and_traces(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            grant_permission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=permission_gate_request_body(payload={}),
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["command_origin"], "local.http")
            self.assertEqual(body["result_state"], "completed")
            self.assertEqual(
                body["response_envelope"]["data"]["probe"],
                "system.permission_gate_probe",
            )
            self.assertEqual(
                body["response_envelope"]["data"]["permission_gate"],
                "granted",
            )
            self.assertEqual(body["request_envelope"]["selected_risk_class"], "high")

            rows = command_idempotency_rows(app_home)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["state"], "completed")

            trace_events = capability_invocation_trace_events(app_home)
            self.assertEqual(len(trace_events), 1)
            self.assertEqual(trace_events[0].payload["command_origin"], "local.http")
            self.assertEqual(trace_events[0].payload["selected_risk_class"], "high")

    def test_post_model_infer_denies_generic_grant_before_idempotency(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_permission(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json={
                    "caller_plugin_id": SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "capability_name": MODEL_INFER_CAPABILITY_NAME,
                    "provider_id": SCOPED_MODEL_PROVIDER_ID,
                    "payload": model_request("blocked http"),
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["result_state"], "command_denied")
            self.assertEqual(
                body["result_reason"],
                LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
            )
            self.assertIsNone(body["idempotency_state"])
            self.assertIsNone(body["request_envelope"])
            self.assertIsNone(body["response_envelope"])
            self.assertFalse(call_log_path.exists())
            self.assertEqual(len(command_idempotency_rows(app_home)), 0)
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)

    def test_post_model_infer_denies_before_provider_invocation_or_trace(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                invalid_response=True,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                MODEL_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            grant_permission(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json={
                    "caller_plugin_id": MODEL_CALLER_PLUGIN_ID,
                    "capability_name": MODEL_INFER_CAPABILITY_NAME,
                    "provider_id": MODEL_PROVIDER_ID,
                    "payload": model_request("invalid response"),
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["result_state"], "command_denied")
            self.assertEqual(
                body["result_reason"],
                LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
            )
            self.assertIsNone(body["idempotency_state"])
            self.assertIsNone(body["invocation_state"])
            self.assertIsNone(body["response_envelope"])
            self.assertNotIn("secret-token-123", response.text)
            self.assertFalse(call_log_path.exists())
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())

    def test_post_model_infer_denies_even_with_scoped_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(
                root,
                invalid_response=True,
            )
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json={
                    "caller_plugin_id": SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "capability_name": MODEL_INFER_CAPABILITY_NAME,
                    "provider_id": SCOPED_MODEL_PROVIDER_ID,
                    "payload": model_request("invalid scoped response"),
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["result_state"], "command_denied")
            self.assertEqual(
                body["result_reason"],
                LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
            )
            self.assertIsNone(body["idempotency_state"])
            self.assertIsNone(body["invocation_state"])
            self.assertIsNone(body["response_envelope"])
            self.assertNotIn("secret-token-123", response.text)
            self.assertFalse(call_log_path.exists())
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())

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
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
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
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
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
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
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
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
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
                    create_server_app_with_local_secret(
                        app_home=app_home,
                        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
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
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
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
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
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
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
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


def permission_gate_request_body(*, payload: dict[str, object]) -> dict[str, object]:
    return {
        "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
        "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
        "provider_id": PERMISSION_GATE_PROVIDER_ID,
        "payload": payload,
    }


def create_server_app_with_local_secret(**kwargs: Any) -> Any:
    with patch(
        "branespace.app.server.main.generate_local_http_command_authority_token",
        return_value="local-secret",
    ):
        return create_server_app(**kwargs)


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


def event_types(app_home: Path) -> tuple[str, ...]:
    if not database_path(app_home).is_file():
        return ()
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


if __name__ == "__main__":
    unittest.main()
