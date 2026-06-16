from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.objects import ObjectId


class HttpObjectSurfaceTests(unittest.TestCase):
    def test_object_endpoint_returns_metadata_for_existing_local_object(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            content = b"metadata only"
            stored_object = LocalObjectStore(root=app_home / "objects").put(content)

            response = TestClient(create_server_app(app_home=app_home)).get(
                f"/api/v1/objects/{stored_object.object_id}"
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "object_id": stored_object.object_id.value,
                    "exists": True,
                    "size_bytes": len(content),
                    "object_error": None,
                },
            )

    def test_object_endpoint_reports_missing_object_without_creating_home(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            missing_object_id = ObjectId.from_bytes(b"missing object")

            response = TestClient(create_server_app(app_home=app_home)).get(
                f"/api/v1/objects/{missing_object_id}"
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home.resolve()),
                    "object_id": missing_object_id.value,
                    "exists": False,
                    "size_bytes": None,
                    "object_error": None,
                },
            )
            self.assertFalse(app_home.exists())

    def test_object_endpoint_rejects_invalid_object_id(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/objects/not-a-sha256"
            )

            self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
