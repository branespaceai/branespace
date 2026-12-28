from __future__ import annotations

import unittest

from branespace.app.server.features.governance.capabilities.composition import (
    AppCapabilityInvocationCommand,
)
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.governance.capabilities.invocation_preflights import (
    LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    PLUGIN_SOURCE_ROOT,
    grant_and_revoke_permission_gate,
    initialized_permission_gate_home,
)
from tests.support.capabilities.local_http_surface import (
    capability_invocation_trace_events,
    command_idempotency_rows,
    event_types,
    permission_gate_request_body,
)
from tests.support.http.fakes import StaticStatusService
from tests.support.http.local_server import LocalHttpTestCase, create_server_app_with_local_secret
from tests.support.models.inference_provider import (
    model_request,
)
from tests.support.substrate.home import sqlite_storage_provider

INVOCATIONS = "/api/v1/capability-invocations"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}
IDEMPOTENCY = {"Idempotency-Key": "request-1"}


def unavailable_storage_surface(app_home):
    """Inspect inbound behavior independently of normal startup admission."""
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(KernelStatus(checks=())),
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="local-secret", authority_scope="test"
            ),
            capability_invocation_command=AppCapabilityInvocationCommand(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                runtime_loading_result=PluginRuntimeLoadingResult.empty(),
                storage_provider=sqlite_storage_provider(app_home),
            ),
        )
    )


def post_invocation(client, body):
    return client.post(INVOCATIONS, headers={**AUTHORIZATION, **IDEMPOTENCY}, json=body)


class HttpCapabilityInvocationTests(LocalHttpTestCase):
    def _mounted_client(
        self, app_home, source_root=PLUGIN_SOURCE_ROOT, *, raise_server_exceptions=True
    ):
        app = create_server_app_with_local_secret(
            app_home=app_home, plugin_source_roots=(source_root,)
        )
        return self.client(app, raise_server_exceptions=raise_server_exceptions)

    def test_post_permission_gate_denies_before_grant_and_after_revoke(self) -> None:
        app_home = initialized_permission_gate_home(self.new_root())
        self._assert_gate_denied(app_home, "deny-secret-456")
        grant_and_revoke_permission_gate(app_home)
        self.assertEqual(
            event_types(app_home)[-2:], ("kernel.permission.granted", "kernel.permission.revoked")
        )
        self._assert_gate_denied(app_home, "revoked-secret-456")

    def _assert_gate_denied(self, app_home, secret):
        before_event_types = event_types(app_home)

        response = post_invocation(
            self._mounted_client(app_home),
            permission_gate_request_body(payload={"client_secret": secret}),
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
        self.assertNotIn(secret, response.text)
        self.assertEqual(len(command_idempotency_rows(app_home)), 0)
        self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)
        self.assertEqual(event_types(app_home), before_event_types)

    def _assert_model_denied(self, home, source, calls, *, caller, provider, prompt):
        response = post_invocation(
            self._mounted_client(home, source),
            {
                "caller_plugin_id": caller,
                "capability_name": MODEL_INFER_CAPABILITY_NAME,
                "provider_id": provider,
                "payload": model_request(prompt),
            },
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["result_state"], "command_denied")
        self.assertEqual(body["result_reason"], LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON)
        self.assertIsNone(body["idempotency_state"])
        self.assertIsNone(body["invocation_state"])
        self.assertIsNone(body["request_envelope"])
        self.assertIsNone(body["response_envelope"])
        self.assertNotIn("secret-token-123", response.text)
        self.assertFalse(calls.exists())
        self.assertEqual(command_idempotency_rows(home), ())
        self.assertEqual(capability_invocation_trace_events(home), ())


def valid_request_body(*, payload: dict[str, object]) -> dict[str, object]:
    return {
        "caller_plugin_id": CALLER_PLUGIN_ID,
        "capability_name": CAPABILITY_NAME,
        "payload": payload,
    }


if __name__ == "__main__":
    unittest.main()
