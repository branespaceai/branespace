from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.main import create_server_app
from branespace.app.server.features.extensions.plugin_registry_sources.composition import (
    AppPluginRegistrySourceEndpoint,
)
from branespace.app.services.extensions.registry import RegistryHttpResponse
from branespace.app.services.extensions.registry_sources import (
    PluginRegistrySourceQueryUnavailable,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_registry_sources.contracts import (
    PluginRegistrySourceEndpointNotFound,
    PluginRegistrySourceEndpointUnavailable,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

SOURCE_ID = "registry_source_00000000000000000000000000000001"
REVISION = "rev_00000000000000000000000000000001"
OFFICIAL_ORIGIN = "https://registry.branespace.ai"
OFFICIAL_REGISTRY_ID = "ai.branespace.registry.official"
DISCOVERY_URL = OFFICIAL_ORIGIN + "/.well-known/branespace-registry.json"
CATALOG_URL = OFFICIAL_ORIGIN + "/api/registry/v1/plugins?page=1&pageSize=12"
AUTHORIZATION = {"Authorization": "Bearer local-test-secret"}
ACTIVE_KEY = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii").rstrip("=")


class PluginRegistrySourceServerCompositionTests(unittest.TestCase):
    def test_production_server_composes_registry_source_endpoint_with_default_transport(
        self,
    ) -> None:
        captured: dict[str, object] = {}

        def capture_asgi_app(*, services: object) -> SimpleNamespace:
            captured["services"] = services
            return SimpleNamespace(state=SimpleNamespace())

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            with patch(
                "branespace.surfaces.http.application.asgi.create_asgi_app",
                side_effect=capture_asgi_app,
            ):
                create_server_app(app_home=app_home)

        services = captured["services"]
        endpoint = services.plugin_registry_source_endpoint
        self.assertIsInstance(endpoint, AppPluginRegistrySourceEndpoint)
        self.assertIsNone(endpoint._transport)

    def test_server_adapter_maps_missing_mutations_to_not_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            endpoint = AppPluginRegistrySourceEndpoint(app_home=app_home)
            operations = (
                lambda: endpoint.replace_source(
                    source_id=SOURCE_ID,
                    expected_revision=REVISION,
                    display_name="Missing",
                    enabled=True,
                    priority=10,
                ),
                lambda: endpoint.delete_source(
                    source_id=SOURCE_ID,
                    expected_revision=REVISION,
                ),
            )
            for operation in operations:
                with (
                    self.subTest(operation=operation),
                    self.assertRaises(PluginRegistrySourceEndpointNotFound),
                ):
                    operation()

    def test_server_adapter_maps_exact_source_read_failures_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            endpoint = AppPluginRegistrySourceEndpoint(app_home=app_home)
            with self.assertRaises(PluginRegistrySourceEndpointNotFound):
                endpoint.get_source(source_id=SOURCE_ID)

            with (
                patch(
                    "branespace.app.server.features.extensions.plugin_registry_sources.composition."
                    "get_plugin_registry_source",
                    side_effect=PluginRegistrySourceQueryUnavailable("private-read-sentinel"),
                ),
                self.assertRaises(PluginRegistrySourceEndpointUnavailable) as unavailable,
            ):
                endpoint.get_source(source_id=SOURCE_ID)
            self.assertNotIn("private-read-sentinel", str(unavailable.exception))

    def test_authenticated_routes_reach_sqlite_and_exact_injected_registry_reads(
        self,
    ) -> None:
        transport = _FakeRegistryTransport(
            [
                _json_response(_discovery()),
                _json_response(_discovery()),
                _json_response(_discovery()),
                _json_response(_catalog_page()),
            ]
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            endpoint = AppPluginRegistrySourceEndpoint(
                app_home=app_home,
                transport=transport,
            )
            status = KernelStatus(
                checks=(
                    StatusCheck(
                        name="database",
                        state=StatusState.PASS,
                        detail="ok",
                    ),
                )
            )
            app = create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(status),
                    local_http_command_authority_verifier=FakeAuthorityVerifier(),
                    plugin_registry_source_endpoint=endpoint,
                )
            )
            with TestClient(app) as client:
                probed = client.post(
                    "/api/v1/plugin-registries/probe",
                    headers=AUTHORIZATION,
                    json={
                        "base_url": OFFICIAL_ORIGIN,
                        "allow_insecure_http": False,
                    },
                )
                self.assertEqual(probed.status_code, 200, probed.text)
                probe = probed.json()["probe"]
                self.assertFalse(probe["acquisition_available"])

                created = client.post(
                    "/api/v1/plugin-registries",
                    headers=AUTHORIZATION,
                    json={
                        "kind": "official",
                        "base_url": OFFICIAL_ORIGIN,
                        "allow_insecure_http": False,
                        "display_name": "Official registry",
                        "enabled": True,
                        "priority": 10,
                        "expected_registry_id": probe["registry_id"],
                        "expected_identity_digest": probe["identity_digest"],
                    },
                )
                self.assertEqual(created.status_code, 200, created.text)
                created_source = created.json()["source"]
                source_id = created_source["source_id"]
                self.assertFalse(created_source["acquisition_available"])

                inspected = client.get(
                    f"/api/v1/plugin-registries/{source_id}",
                    headers=AUTHORIZATION,
                )

                listed = client.get(
                    "/api/v1/plugin-registries",
                    headers=AUTHORIZATION,
                )
                catalog = client.get(
                    f"/api/v1/plugin-registries/{source_id}/catalog",
                    headers=AUTHORIZATION,
                )
                deleted = client.request(
                    "DELETE",
                    f"/api/v1/plugin-registries/{source_id}",
                    headers=AUTHORIZATION,
                    json={"expected_revision": created_source["revision"]},
                )
                inspected_tombstone = client.get(
                    f"/api/v1/plugin-registries/{source_id}",
                    headers=AUTHORIZATION,
                )

        self.assertEqual(inspected.status_code, 200, inspected.text)
        self.assertFalse(inspected.json()["source"]["acquisition_available"])
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(
            [source["source_id"] for source in listed.json()["sources"]],
            [source_id],
        )
        self.assertFalse(listed.json()["sources"][0]["acquisition_available"])
        self.assertEqual(catalog.status_code, 200, catalog.text)
        self.assertEqual(catalog.json()["items"][0]["plugin_id"], "ai.branespace.memory")
        self.assertFalse(catalog.json()["acquisition_available"])
        self.assertEqual(deleted.status_code, 200, deleted.text)
        tombstone = deleted.json()["source"]
        self.assertEqual(tombstone["status"], "deleted")
        self.assertIsNotNone(tombstone["deleted_at"])
        self.assertEqual(tombstone["deleted_at"], tombstone["updated_at"])
        self.assertFalse(tombstone["acquisition_available"])
        self.assertEqual(inspected_tombstone.status_code, 200, inspected_tombstone.text)
        self.assertEqual(
            inspected_tombstone.json()["source"]["deleted_at"],
            tombstone["deleted_at"],
        )
        self.assertEqual(
            transport.calls,
            [DISCOVERY_URL, DISCOVERY_URL, DISCOVERY_URL, CATALOG_URL],
        )


class _FakeRegistryTransport:
    def __init__(self, responses: list[RegistryHttpResponse]) -> None:
        self._responses = responses
        self.calls: list[str] = []

    def get(
        self,
        url: str,
        *,
        max_bytes: int,
        timeout_seconds: float,
    ) -> RegistryHttpResponse:
        del max_bytes, timeout_seconds
        self.calls.append(url)
        response = self._responses.pop(0)
        return RegistryHttpResponse(
            requested_url=url,
            final_url=url,
            status=response.status,
            content_type=response.content_type,
            body=response.body,
            content_encoding=response.content_encoding,
        )


def _json_response(value: object) -> RegistryHttpResponse:
    return RegistryHttpResponse(
        requested_url="unused",
        final_url="unused",
        status=200,
        content_type="application/json",
        body=json.dumps(value).encode("utf-8"),
    )


def _discovery() -> dict[str, object]:
    return {
        "protocol": "ai.branespace.registry",
        "protocolVersion": "1.0",
        "id": OFFICIAL_REGISTRY_ID,
        "name": "Official registry",
        "origin": OFFICIAL_ORIGIN,
        "apiBaseUrl": OFFICIAL_ORIGIN + "/api/registry/v1",
        "catalogSnapshotUrl": OFFICIAL_ORIGIN + "/api/registry/v1/catalog/snapshot",
        "publicKeys": [
            {
                "id": "registry-2026-01",
                "algorithm": "ed25519",
                "publicKey": ACTIVE_KEY,
                "status": "active",
            }
        ],
        "capabilities": ["search", "packages"],
        "anonymousAccess": True,
        "generatedAt": "2026-08-20T12:00:00.000Z",
    }


def _catalog_page() -> dict[str, object]:
    return {
        "items": [
            {
                "id": "ai.branespace.memory",
                "slug": "memory",
                "displayName": "Memory",
                "summary": "Local-first memory plugin.",
                "publisher": {
                    "id": "ai.branespace",
                    "slug": "branespace",
                    "displayName": "Branespace",
                    "description": "The official project.",
                    "verification": "official",
                },
                "currentVersion": "1.0.0",
                "releaseChannel": "stable",
                "trustMode": "trusted-native",
                "verification": "official",
                "categories": ["memory"],
                "tags": ["local-first"],
                "iconUrl": "/icons/memory.svg",
                "licenseSpdx": "Apache-2.0",
                "compatibility": {
                    "kernel": ">=1.0.0",
                    "platforms": ["macOS", "Linux"],
                },
                "updatedAt": "2026-08-20T12:00:00.000Z",
                "featured": True,
                "official": True,
            }
        ],
        "page": 1,
        "pageSize": 12,
        "total": 1,
        "totalPages": 1,
    }


if __name__ == "__main__":
    unittest.main()
