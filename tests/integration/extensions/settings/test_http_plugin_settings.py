from __future__ import annotations

import unittest
from typing import Any

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
    PluginSettingsListProjection,
    PluginSettingsNotFound,
    PluginSettingsOutcomeUnknown,
    PluginSettingsProjection,
    PluginSettingsReleaseReviewRequired,
    PluginSettingsRevisionConflict,
    PluginSettingsUnavailable,
    PluginSettingsValidationRejected,
)
from branespace.surfaces.http.features.extensions.plugin_management.settings_schemas import (
    PluginSettingsReplaceRequest,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

PLUGIN_ID = "ai.branespace.fixture.memory_settings"
COLLECTION = "/api/v1/plugin-settings"
PATH = f"{COLLECTION}/{PLUGIN_ID}"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}
SETTINGS = {
    "retention_target": {
        "provider_id": "ai.branespace.provider.openai.default",
        "model_id": "gpt-5.5",
    },
    "embedding_target": {
        "provider_id": "ai.branespace.provider.ollama.embedding",
        "model_id": "qwen3-embedding:0.6b",
    },
}


class HttpPluginSettingsSchemaTests(unittest.TestCase):
    def test_request_is_exact_strict_and_requires_explicit_expected_revision(self) -> None:
        accepted = PluginSettingsReplaceRequest.model_validate(
            {"expected_revision": None, "settings": SETTINGS}
        )

        self.assertIsNone(accepted.expected_revision)
        self.assertEqual(accepted.settings, SETTINGS)
        for rejected in (
            {"settings": SETTINGS},
            {"expected_revision": 1, "settings": SETTINGS},
            {"expected_revision": None, "settings": SETTINGS, "plugin_id": PLUGIN_ID},
            {"expected_revision": None, "settings": SETTINGS, "secret": "private"},
            {"expected_revision": None, "settings": SETTINGS, "expected_manifest_digest": ""},
            {"expected_revision": None, "settings": []},
        ):
            with self.subTest(rejected=rejected), self.assertRaises(ValidationError):
                PluginSettingsReplaceRequest.model_validate(rejected)


class HttpPluginSettingsRouteTests(unittest.TestCase):
    def _client(self, service, *, verifier=...):
        app = create_plugin_settings_route_app(service=service, verifier=verifier)
        client = TestClient(app)
        self.addCleanup(client.close)
        return client

    def _assert_rejected(self, response, status: int) -> None:
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.headers["cache-control"], "no-store")
        for marker in ("private-sentinel", "raw-secret-sentinel", '"raw"', "padded-revision"):
            self.assertNotIn(marker, response.text)

    def test_bearer_authority_precedes_malformed_body_path_and_service_work(self) -> None:
        service = FakePluginSettingsService()
        client = self._client(service, verifier=FakeAuthorityVerifier(allowed=False))
        padded = f"{COLLECTION}/%20private-sentinel%20"
        for response in (
            client.put(padded, headers=AUTHORIZATION, content="raw-secret-sentinel-not-json"),
            client.get(padded, headers=AUTHORIZATION),
            client.get(f"{COLLECTION}?limit=7", headers=AUTHORIZATION),
            client.get(f"{COLLECTION}?limit=private-sentinel&limit=2", headers=AUTHORIZATION),
        ):
            self._assert_rejected(response, 401)
        self.assertEqual(service.calls, [])

    def test_authenticated_body_path_and_limit_validation_precedes_service_work(self) -> None:
        service = FakePluginSettingsService()
        client = self._client(service)
        malformed = "private-sentinel-not-json"
        invalid_path = f"{COLLECTION}/invalid%24plugin"
        for body in (
            {"settings": SETTINGS},
            {"expected_revision": None, "settings": SETTINGS, "private-sentinel": "raw"},
            {"expected_revision": None, "settings": []},
            {"expected_revision": " padded-revision", "settings": SETTINGS},
        ):
            with self.subTest(body=body):
                self._assert_rejected(client.put(PATH, headers=AUTHORIZATION, json=body), 422)

        self._assert_rejected(client.put(PATH, headers=AUTHORIZATION, content=malformed), 400)
        for method, kwargs in (("get", {}), ("put", {"content": malformed})):
            with self.subTest(method=method):
                response = client.request(method, invalid_path, headers=AUTHORIZATION, **kwargs)
                self._assert_rejected(response, 422)

        for query in ("limit=0", "limit=101", "limit=1.5", "limit=1&limit=2"):
            with self.subTest(query=query):
                response = client.get(f"{COLLECTION}?{query}", headers=AUTHORIZATION)
                self._assert_rejected(response, 422)
        self.assertEqual(service.calls, [])

        accepted = client.get(f"{COLLECTION}?limit=100", headers=AUTHORIZATION)
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(service.calls, [("list", {"limit": 100})])

    def test_typed_rejections_map_to_bounded_statuses_without_exception_echo(self) -> None:
        cases = (
            ("get", PluginSettingsNotFound("private-sentinel"), 404),
            ("replace", PluginSettingsRevisionConflict("private-sentinel"), 409),
            ("replace", PluginSettingsReleaseReviewRequired("private-sentinel"), 412),
            ("replace", PluginSettingsOutcomeUnknown("private-sentinel"), 503),
            ("replace", PluginSettingsValidationRejected("private-sentinel"), 422),
            ("replace", PluginSettingsUnavailable("private-sentinel"), 503),
            ("list", PluginSettingsUnavailable("private-sentinel"), 503),
        )
        service = FakePluginSettingsService()
        client = self._client(service)
        for operation, error, expected_status in cases:
            with self.subTest(operation=operation, error=type(error).__name__):
                service.calls.clear()
                service.errors = {operation: error}
                if operation == "get":
                    response = client.get(PATH, headers=AUTHORIZATION)
                elif operation == "list":
                    response = client.get("/api/v1/plugin-settings", headers=AUTHORIZATION)
                else:
                    response = client.put(
                        PATH,
                        headers=AUTHORIZATION,
                        json={"expected_revision": None, "settings": SETTINGS},
                    )
                self._assert_rejected(response, expected_status)
                self.assertEqual([name for name, _ in service.calls], [operation])


def plugin_settings_projection() -> PluginSettingsProjection:
    return PluginSettingsProjection(
        plugin_id=PLUGIN_ID,
        plugin_version="0.1.0",
        manifest_digest="sha256:" + "a" * 64,
        revision="revision-1",
        settings=SETTINGS,
        created_at="2026-07-18T00:00:00.000Z",
        updated_at="2026-07-18T00:00:00.000Z",
    )


def create_plugin_settings_route_app(
    *,
    service: object | None,
    verifier: object | None = ...,
) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=(
                FakeAuthorityVerifier() if verifier is ... else verifier
            ),
            plugin_settings_service=service,
        )
    )


class FakePluginSettingsService:
    def __init__(
        self,
        *,
        snapshot: PluginSettingsProjection | None = None,
    ) -> None:
        self.snapshot = snapshot or plugin_settings_projection()
        self.errors: dict[str, Exception] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def list_plugin_settings(self, *, limit: int) -> PluginSettingsListProjection:
        self.calls.append(("list", {"limit": limit}))
        self._raise_if_configured("list")
        return PluginSettingsListProjection(
            limit=limit,
            returned_count=1,
            snapshots=(self.snapshot,),
        )

    def get_plugin_settings(self, *, plugin_id: str) -> PluginSettingsProjection:
        self.calls.append(("get", {"plugin_id": plugin_id}))
        self._raise_if_configured("get")
        return self.snapshot

    def replace_plugin_settings(self, **kwargs: Any) -> PluginSettingsProjection:
        self.calls.append(("replace", dict(kwargs)))
        self._raise_if_configured("replace")
        return self.snapshot

    def _raise_if_configured(self, operation: str) -> None:
        error = self.errors.get(operation)
        if error is not None:
            raise error


if __name__ == "__main__":
    unittest.main()
