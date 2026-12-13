from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.features.substrate_inspection.composition import AppObjectStoreReader
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import StaticStatusService
from tests.support.substrate.home import initialized_home


class HttpObjectSurfaceTests(unittest.TestCase):
    def test_object_endpoint_returns_metadata_for_existing_local_object(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            content = b"metadata only"
            stored_object = LocalObjectStore(root=app_home / "objects").put(content)

            with TestClient(create_server_app(app_home=app_home)) as client:
                response = client.get(f"/api/v1/objects/{stored_object.object_id}")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "object_id": stored_object.object_id.value,
                    "exists": True,
                    "size_bytes": len(content),
                    "object_error": None,
                },
            )

    def test_object_endpoint_reports_missing_object_without_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            missing_object_id = ObjectId.from_bytes(b"missing object")
            app = create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(KernelStatus(checks=())),
                    object_store_reader=AppObjectStoreReader(app_home=app_home),
                )
            )

            with TestClient(app) as client:
                response = client.get(f"/api/v1/objects/{missing_object_id}")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "object_id": missing_object_id.value,
                    "exists": False,
                    "size_bytes": None,
                    "object_error": None,
                },
            )
            self.assertFalse(app_home.exists())

    def test_object_endpoint_rejects_invalid_object_id(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            with TestClient(create_server_app(app_home=app_home)) as client:
                response = client.get("/api/v1/objects/not-a-sha256")

            self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
