from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    database_path,
    initialize_database_with_result,
)
from branespace.kernel.domain.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.contracts.services import HttpServices


class HttpStatusSurfaceTests(unittest.TestCase):
    def test_status_endpoint_returns_kernel_status_projection(self) -> None:
        status = KernelStatus(
            checks=(
                StatusCheck(name="database", state=StatusState.FAIL, detail="missing"),
                StatusCheck(name="object store", state=StatusState.PASS, detail="configured"),
            )
        )
        app = create_asgi_app(services=HttpServices(status_service=StaticStatusService(status)))

        response = TestClient(app).get("/api/v1/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "healthy": False,
                "checks": [
                    {"name": "database", "state": "fail", "detail": "missing"},
                    {"name": "object store", "state": "pass", "detail": "configured"},
                ],
            },
        )

    def test_server_status_endpoint_is_healthy_after_init(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            ensure_home(app_home)
            initialize_database_with_result(app_home)

            response = TestClient(create_server_app(app_home=app_home)).get("/api/v1/status")

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertTrue(body["healthy"])
            self.assertIn(
                {"name": "database", "state": "pass", "detail": "reachable"},
                body["checks"],
            )
            self.assertIn(
                {"name": "brane registry", "state": "pass", "detail": "present"},
                body["checks"],
            )

    def test_server_status_endpoint_reports_missing_home_without_creating_data(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            db_path = database_path(app_home)

            response = TestClient(create_server_app(app_home=app_home)).get("/api/v1/status")

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertFalse(body["healthy"])
            self.assertIn(
                {"name": "database", "state": "fail", "detail": "missing"},
                body["checks"],
            )
            self.assertFalse(app_home.exists())
            self.assertFalse(db_path.exists())

    def test_server_status_endpoint_does_not_load_feature_plugins(self) -> None:
        from branespace.app.server.main import create_server_app

        before_modules = set(sys.modules)

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            TestClient(create_server_app(app_home=app_home)).get("/api/v1/status")

        loaded_plugin_modules = sorted(
            module
            for module in set(sys.modules) - before_modules
            if module == "branespace.plugins" or module.startswith("branespace.plugins.")
        )
        self.assertEqual(loaded_plugin_modules, [])

    def test_server_app_does_not_hide_http_surface_import_errors(self) -> None:
        from branespace.app.server.main import create_server_app

        original_import = __import__

        def guarded_import(
            name: str,
            globals: dict[str, object] | None = None,
            locals: dict[str, object] | None = None,
            fromlist: tuple[str, ...] = (),
            level: int = 0,
        ) -> object:
            if name == "branespace.surfaces.http.application.asgi":
                raise ImportError("surface import bug")
            return original_import(name, globals, locals, fromlist, level)

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch("builtins.__import__", side_effect=guarded_import),
            self.assertRaisesRegex(ImportError, "surface import bug"),
        ):
            create_server_app(app_home=Path(tmpdir) / ".branespace")


class StaticStatusService:
    def __init__(self, status: KernelStatus) -> None:
        self._status = status

    def status(self) -> KernelStatus:
        return self._status


if __name__ == "__main__":
    unittest.main()
