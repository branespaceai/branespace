from __future__ import annotations

import unittest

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
from tests.support.http.local_server import LocalHttpTestCase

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


class HttpPluginViewTests(LocalHttpTestCase):
    def test_resource_identity_and_asset_size_are_validated_before_dispatch(self):
        endpoint = _Endpoint()
        client = self.client(_route_app(endpoint))
        for change in (
            {"size_bytes": 0},
            {"asset_role": "data"},
            {"asset_role": "worker", "resource_id": None},
            {"resource_id": "mesh"},
            {"resource_id": None},
            {"asset_role": "data", "resource_id": "../mesh"},
            {"size_bytes": 16_777_217},
            {"asset_role": "style", "size_bytes": 1_048_577},
        ):
            with self.subTest(change=change):
                endpoint.asset_calls.clear()
                response = client.post(
                    "/api/v1/plugin-view-assets/read",
                    headers=AUTHORIZATION,
                    json=COORDINATE | ASSET | change,
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(endpoint.asset_calls, [])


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
