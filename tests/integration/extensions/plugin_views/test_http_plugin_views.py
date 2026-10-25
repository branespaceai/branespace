from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_views.contracts import (
    PluginViewAssetProjection,
    PluginViewEndpointNotFound,
    PluginViewEndpointUnavailable,
    PluginViewTypeCatalogProjection,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

AUTHORIZATION = {"Authorization": "Bearer plugin-view-test"}
COORDINATE = {
    "declaring_plugin_id": "ai.example.board",
    "plugin_version": "0.1.0",
    "view_type_id": "example.board.v1",
    "declaration_digest": "sha256:" + "a" * 64,
    "manifest_digest": "sha256:" + "b" * 64,
    "activation_lifecycle_revision": 7,
    "runtime_artifact_revision": "sha256:" + "c" * 64,
}
ASSET = {
    "asset_role": "script",
    "path": "view.js",
    "size_bytes": 3,
    "content_digest": "sha256:" + "d" * 64,
}


class HttpPluginViewTests(unittest.TestCase):
    def test_catalog_is_authorized_bounded_and_no_store(self) -> None:
        response = TestClient(_route_app(_Endpoint())).get(
            "/api/v1/plugin-view-types",
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["schema_version"], 1)
        self.assertEqual(response.json()["view_types"][0]["view_type_id"], "example.board.v1")

    def test_authority_precedes_private_body_read_and_parse(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint, allowed=False)).post(
            "/api/v1/plugin-view-assets/read",
            headers=AUTHORIZATION,
            content='{"private-sentinel":',
        )

        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(endpoint.asset_calls, [])

    def test_asset_read_is_body_scoped_and_returns_exact_base64(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint)).post(
            "/api/v1/plugin-view-assets/read",
            headers=AUTHORIZATION,
            json=COORDINATE | ASSET,
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("example.board", str(response.request.url))
        self.assertEqual(response.json()["encoding"], "base64")
        self.assertEqual(response.json()["bytes_base64"], "YWJj")
        self.assertEqual(endpoint.asset_calls, [COORDINATE | ASSET])

    def test_zero_byte_coordinate_is_rejected_before_dispatch(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint)).post(
            "/api/v1/plugin-view-assets/read",
            headers=AUTHORIZATION,
            json=COORDINATE | ASSET | {"size_bytes": 0},
        )

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(endpoint.asset_calls, [])

    def test_named_resource_read_returns_identity_and_legacy_response_omits_it(self):
        endpoint = _Endpoint()
        client = TestClient(_route_app(endpoint))
        coordinate = COORDINATE | ASSET | {"asset_role": "data", "resource_id": "mesh"}
        response = client.post(
            "/api/v1/plugin-view-assets/read", headers=AUTHORIZATION, json=coordinate
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["resource_id"], "mesh")
        self.assertEqual(endpoint.asset_calls, [coordinate])
        response = client.post(
            "/api/v1/plugin-view-assets/read",
            headers=AUTHORIZATION,
            json=coordinate | {"size_bytes": 0},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["bytes_base64"], "")
        response = client.post(
            "/api/v1/plugin-view-assets/read", headers=AUTHORIZATION, json=COORDINATE | ASSET
        )
        self.assertNotIn("resource_id", response.json())

    def test_resource_identity_and_asset_size_are_validated_before_dispatch(self):
        endpoint = _Endpoint()
        client = TestClient(_route_app(endpoint))
        for change in (
            {"asset_role": "data"},
            {"asset_role": "worker", "resource_id": None},
            {"resource_id": "mesh"},
            {"resource_id": None},
            {"asset_role": "data", "resource_id": "../mesh"},
            {"size_bytes": 16_777_217},
            {"asset_role": "style", "size_bytes": 1_048_577},
        ):
            with self.subTest(change=change):
                response = client.post(
                    "/api/v1/plugin-view-assets/read",
                    headers=AUTHORIZATION,
                    json=COORDINATE | ASSET | change,
                )
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(endpoint.asset_calls, [])

    def test_asset_not_found_and_catalog_unavailable_are_bounded(self) -> None:
        for failure, expected_status in (("not_found", 404), ("unavailable", 503)):
            with self.subTest(failure=failure):
                response = TestClient(_route_app(_Endpoint(failure=failure))).post(
                    "/api/v1/plugin-view-assets/read",
                    headers=AUTHORIZATION,
                    json=COORDINATE | ASSET,
                )
                self.assertEqual(response.status_code, expected_status, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("example.board", response.text)


def _route_app(endpoint: object, *, allowed: bool = True) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=allowed),
            plugin_view_endpoint=endpoint,
        )
    )


class _Endpoint:
    def __init__(self, *, failure: str | None = None) -> None:
        self.failure = failure
        self.asset_calls: list[dict[str, object]] = []

    def list_view_types(self) -> PluginViewTypeCatalogProjection:
        return PluginViewTypeCatalogProjection(
            view_types=(
                {
                    **COORDINATE,
                    "plugin_name": "Example Board",
                    "title": "Board",
                    "description": "A bounded example view.",
                    "assets": [
                        {
                            "role": ASSET["asset_role"],
                            "path": ASSET["path"],
                            "size_bytes": ASSET["size_bytes"],
                            "content_digest": ASSET["content_digest"],
                        }
                    ],
                    "record_access": [],
                },
            )
        )

    def read_asset(self, **values: object) -> PluginViewAssetProjection:
        self.asset_calls.append(values)
        if self.failure == "not_found":
            raise PluginViewEndpointNotFound
        if self.failure == "unavailable":
            raise PluginViewEndpointUnavailable
        return PluginViewAssetProjection(
            **values,
            bytes_base64="" if values["size_bytes"] == 0 else "YWJj",
        )


if __name__ == "__main__":
    unittest.main()
