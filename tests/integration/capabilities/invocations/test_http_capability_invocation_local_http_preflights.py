from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.governance.capabilities.composition import (
    AppLocalHttpCapabilityInvocationPreflightReader,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    LOW_RISK_REASON,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
)
from tests.support.capabilities.local_http_surface import command_idempotency_rows
from tests.support.http.fakes import StaticStatusService
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import (
    initialized_home,
    pinned_sqlite_provider,
)

LOCAL_HTTP_PREFLIGHT_PATH = "/api/v1/capability-invocations/local-http-preflight"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}


class HttpCapabilityInvocationLocalHttpPreflightSurfaceTests(unittest.TestCase):
    def _preflight_app(self, *, app_home: Path, plugin_source_roots=(), storage_provider=None):
        return create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(KernelStatus(checks=())),
                local_http_capability_invocation_preflight_reader=(
                    AppLocalHttpCapabilityInvocationPreflightReader(
                        app_home=app_home,
                        plugin_source_roots=plugin_source_roots,
                        storage_provider=storage_provider,
                    )
                ),
                local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                    expected_token="local-secret",
                    authority_scope=f"app_home:{app_home}",
                ),
            )
        )

    def test_model_infer_preflight_is_denied_before_runtime_or_storage_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            with patch(
                "branespace.app.services.governance.capabilities.invocation_preflights.queries."
                "inspect_capability_admission"
            ) as inspect_admission:
                response = TestClient(
                    self._preflight_app(
                        app_home=app_home,
                        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    )
                ).get(
                    LOCAL_HTTP_PREFLIGHT_PATH,
                    headers=AUTHORIZATION,
                    params={
                        "caller_plugin_id": "fixture.model.caller",
                        "capability_name": MODEL_INFER_CAPABILITY_NAME,
                        "provider_id": "fixture.model.provider",
                    },
                )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertFalse(body["command_allowed"])
            self.assertEqual(body["preflight_state"], "command_denied")
            self.assertEqual(
                body["preflight_reason"],
                LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
            )
            self.assertIsNone(body["admission_state"])
            self.assertEqual(body["provider_count"], 0)
            inspect_admission.assert_not_called()
            self.assertFalse(app_home.exists())

    def test_local_http_preflight_requires_authority_before_query_validation_and_storage(
        self,
    ) -> None:
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            with self.subTest(headers=headers), tempfile.TemporaryDirectory() as tmpdir:
                app_home = Path(tmpdir) / ".branespace"

                response = TestClient(
                    self._preflight_app(
                        app_home=app_home,
                        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    )
                ).get(
                    LOCAL_HTTP_PREFLIGHT_PATH,
                    headers=headers,
                    params={
                        "caller_plugin_id": "",
                        "capability_name": " padded.capability ",
                    },
                )

                self.assertEqual(response.status_code, 401)
                self.assertFalse(app_home.exists())
                self.assertFalse(database_path(app_home).exists())
                self.assertNotIn("padded.capability", response.text)

    def test_local_http_preflight_endpoint_returns_ready_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            response = TestClient(
                self._preflight_app(
                    storage_provider=pinned_sqlite_provider(app_home),
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                LOCAL_HTTP_PREFLIGHT_PATH,
                headers=AUTHORIZATION,
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["command_origin"], LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertEqual(body["preflight_state"], "ready")
        self.assertEqual(body["preflight_reason"], LOW_RISK_REASON)
        self.assertEqual(body["selected_provider_id"], PROVIDER_ID)
        self.assertTrue(body["handler_ready"])
        self.assertNotIn("local-secret", response.text)
        self.assertNotIn("Authorization", response.text)

    def test_local_http_preflight_rejects_invalid_query_after_authority(self) -> None:
        cases = (
            {"caller_plugin_id": "", "capability_name": CAPABILITY_NAME},
            {"caller_plugin_id": " padded ", "capability_name": CAPABILITY_NAME},
            {"caller_plugin_id": CALLER_PLUGIN_ID, "capability_name": ""},
            {"caller_plugin_id": CALLER_PLUGIN_ID, "capability_name": " padded "},
            {
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "capability_name": CAPABILITY_NAME,
                "provider_id": "",
            },
            {
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "capability_name": CAPABILITY_NAME,
                "provider_id": " padded ",
            },
        )
        for params in cases:
            with self.subTest(params=params), tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(Path(tmpdir))

                response = TestClient(
                    self._preflight_app(
                        storage_provider=pinned_sqlite_provider(app_home),
                        app_home=app_home,
                        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    )
                ).get(
                    LOCAL_HTTP_PREFLIGHT_PATH,
                    headers=AUTHORIZATION,
                    params=params,
                )

                self.assertEqual(response.status_code, 422)

    def test_local_http_preflight_ignores_spoofed_query_command_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            response = TestClient(
                self._preflight_app(
                    storage_provider=pinned_sqlite_provider(app_home),
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                LOCAL_HTTP_PREFLIGHT_PATH,
                headers=AUTHORIZATION,
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                    "command_origin": "local.cli",
                    "payload_json": '{"secret": "payload-secret-123"}',
                    "idempotency_key": "query-key",
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["command_origin"], LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertEqual(body["preflight_state"], "ready")
        self.assertNotIn("local.cli", response.text)
        self.assertNotIn("payload_json", response.text)
        self.assertNotIn("payload-secret-123", response.text)
        self.assertNotIn("query-key", response.text)

    def test_local_http_preflight_missing_database_does_not_create_storage_or_idempotency(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                self._preflight_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                LOCAL_HTTP_PREFLIGHT_PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "request-1"},
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["app_home"], str(app_home.resolve()))
            self.assertEqual(body["command_origin"], LOCAL_HTTP_COMMAND_ORIGIN)
            self.assertEqual(body["preflight_state"], "unavailable")
            self.assertEqual(body["admission_state"], "unavailable")
            self.assertEqual(body["database_error"], "Permission persistence is unavailable.")
            self.assertFalse(app_home.exists())
            self.assertFalse(database_path(app_home).exists())
            self.assertEqual(command_idempotency_rows(app_home), ())

    def test_local_http_preflight_service_missing_returns_503(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        app = create_asgi_app(services=HttpServices(status_service=StaticStatusService(status)))

        response = TestClient(app).get(
            LOCAL_HTTP_PREFLIGHT_PATH,
            headers=AUTHORIZATION,
            params={
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "capability_name": CAPABILITY_NAME,
            },
        )

        self.assertEqual(response.status_code, 503)

    def test_local_http_preflight_rejects_invalid_authority_before_missing_reader(
        self,
    ) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                    expected_token="local-secret",
                    authority_scope="app_home:/tmp/branespace",
                ),
            )
        )

        response = TestClient(app).get(
            LOCAL_HTTP_PREFLIGHT_PATH,
            headers={"Authorization": "Bearer invalid"},
            params={
                "caller_plugin_id": "",
                "capability_name": CAPABILITY_NAME,
            },
        )

        self.assertEqual(response.status_code, 401)
        self.assertNotIn("caller_plugin_id", response.text)


if __name__ == "__main__":
    unittest.main()
