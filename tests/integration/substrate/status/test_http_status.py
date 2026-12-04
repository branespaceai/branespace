from __future__ import annotations

import inspect
import sys
import tempfile
import unittest
from contextlib import closing
from json import dumps
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace import __version__
from branespace.app.runtime.inspection.status import local_status_service
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import StaticStatusService
from tests.support.substrate.home import initialized_home


class HttpStatusSurfaceTests(unittest.TestCase):
    def test_about_returns_only_local_release_and_optional_installed_package(self) -> None:
        for package in (None, "0.1.0-5"):
            with self.subTest(package=package):
                services = HttpServices(
                    status_service=StaticStatusService(KernelStatus(checks=())),
                    installed_package_version=package,
                )
                response = TestClient(create_asgi_app(services=services)).get("/api/v1/about")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.json(), {"version": __version__, "package_version": package}
                )
                self.assertEqual(response.headers["cache-control"], "no-store")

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

    def test_asgi_app_construction_and_plain_get_do_not_run_lifespan_startup(
        self,
    ) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        startup = CountingStartupService()

        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                lifespan_startup_service=startup,
            )
        )

        self.assertEqual(startup.count, 0)
        self.assertEqual(startup.stop_count, 0)

        response = TestClient(app).get("/api/v1/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(startup.count, 0)
        self.assertEqual(startup.stop_count, 0)

    def test_asgi_lifespan_startup_runs_once_per_context_manager(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        startup = CountingStartupService()
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                lifespan_startup_service=startup,
            )
        )

        with TestClient(app) as client:
            self.assertEqual(startup.count, 1)
            self.assertEqual(startup.stop_count, 0)
            first_response = client.get("/api/v1/status")
            second_response = client.get("/api/v1/status")

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 200)
        self.assertEqual(startup.count, 1)
        self.assertEqual(startup.stop_count, 1)

    def test_asgi_lifespan_stops_service_when_startup_fails(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        startup = FailingStartupService()
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                lifespan_startup_service=startup,
            )
        )

        with self.assertRaisesRegex(RuntimeError, "fixture startup failed"), TestClient(app):
            pass

        self.assertEqual(startup.events, ["start", "stop"])

    def test_asgi_lifespan_startup_does_not_receive_http_services_bundle(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        startup = StackProbeStartupService()
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                lifespan_startup_service=startup,
                shell_authority_handoff_command=object(),
            )
        )

        with TestClient(app) as client:
            response = client.get("/api/v1/status")

        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(app.state.services, HttpServices)
        self.assertEqual(startup.http_services_locals, [])

    def test_server_status_endpoint_is_healthy_after_init(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with TestClient(create_server_app(app_home=app_home)) as client:
                response = client.get("/api/v1/status")

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertTrue(body["healthy"])
            self.assertIn(
                {"name": "database", "state": "pass", "detail": "selected store reachable"},
                body["checks"],
            )
            self.assertIn(
                {"name": "brane registry", "state": "pass", "detail": "selected graph readable"},
                body["checks"],
            )
            self.assertIn(
                {"name": "permission grants", "state": "pass", "detail": "0 active grants"},
                body["checks"],
            )
            self.assertIn(
                {
                    "name": "source plugin manifests",
                    "state": "pass",
                    "detail": "0 discovered, 0 invalid, 0 conflicts",
                },
                body["checks"],
            )

    def assert_storage_unavailable(self, app_home: Path) -> None:
        from branespace.app.server.application.main import create_server_app

        with self.assertRaises(CoreStorageUnavailable):
            create_server_app(app_home=app_home)
        services = HttpServices(status_service=local_status_service(app_home))
        with TestClient(create_asgi_app(services=services)) as client:
            response = client.get("/api/v1/status")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["healthy"])
        self.assertIn(
            {
                "name": "database",
                "state": "fail",
                "detail": "selected Core storage unavailable; recovery required",
            },
            response.json()["checks"],
        )

    def test_missing_selected_database_is_reported_and_startup_cannot_recreate_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            path = database_path(app_home)
            path.unlink()
            self.assert_storage_unavailable(app_home)
            self.assertFalse(path.exists())

    def test_server_rejects_structurally_incomplete_selected_database_before_startup(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_existing_database(database_path(app_home))) as connection:
                connection.execute("DROP TABLE memory_revectorization_job_authorizations")
            self.assert_storage_unavailable(app_home)

    def test_server_status_endpoint_reports_explicit_plugin_source_catalog(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
                provides=("fixture.echo",),
                settings_schema={"type": "object"},
            )
            with TestClient(
                create_server_app(app_home=app_home, plugin_source_roots=(plugin_source_root,))
            ) as client:
                response = client.get("/api/v1/status")

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertTrue(body["healthy"])
            self.assertIn(
                {
                    "name": "source plugin manifests",
                    "state": "pass",
                    "detail": "1 discovered, 0 invalid, 0 conflicts",
                },
                body["checks"],
            )
            self.assertIn(
                {
                    "name": "declared capabilities",
                    "state": "pass",
                    "detail": "1 declared (1 provides, 0 requires)",
                },
                body["checks"],
            )
            self.assertIn(
                {
                    "name": "declared settings schemas",
                    "state": "pass",
                    "detail": "1 declared",
                },
                body["checks"],
            )
            self.assertIn(
                {
                    "name": "active capability providers",
                    "state": "pass",
                    "detail": "0 active providers",
                },
                body["checks"],
            )

    def test_server_status_endpoint_reports_runtime_loading_snapshot(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugin-sources"
            plugin_dir = plugin_source_root / "fixture.provider"
            plugin_id = "ai.branespace.fixture.provider"
            runtime_marker = root / "runtime-register-count.txt"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"MARKER = Path({str(runtime_marker)!r})",
                        "",
                        "def register(context):",
                        "    count = int(MARKER.read_text(encoding='utf-8')) if MARKER.exists() else 0",
                        "    MARKER.write_text(str(count + 1), encoding='utf-8')",
                        "    context.provide_capability(",
                        "        provider_id='fixture.chat.default',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_manifest(
                plugin_dir / "plugin.json",
                plugin_id=plugin_id,
                entrypoints={"python": "activated_runtime:register"},
                provides=("model.chat.infer",),
            )
            install_plugin(
                home=app_home,
                plugin_id=plugin_id,
                plugin_source_roots=(plugin_source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            enable_plugin(
                home=app_home,
                plugin_id=plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            activation = activate_plugin(
                home=app_home,
                plugin_id=plugin_id,
                plugin_source_roots=(plugin_source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertTrue(activation.activated, activation.failure_code)

            app = create_server_app(
                app_home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )
            with TestClient(app) as client:
                first_response = client.get("/api/v1/status")
                second_response = client.get("/api/v1/status")

            self.assertEqual(first_response.status_code, 200)
            body = first_response.json()
            self.assertEqual(second_response.status_code, 200)
            self.assertEqual(runtime_register_count(runtime_marker), 1)
            self.assertIn(
                {
                    "name": "runtime-loaded plugins",
                    "state": "pass",
                    "detail": (
                        "1 loaded, "
                        "0 skipped not activated, "
                        "0 skipped no runtime entrypoint, "
                        "0 failed import, "
                        "0 failed entrypoint, "
                        "0 failed provider validation"
                    ),
                },
                body["checks"],
            )
            self.assertIn(
                {
                    "name": "active capability providers",
                    "state": "pass",
                    "detail": "1 active provider",
                },
                body["checks"],
            )

    def test_server_rejects_missing_home_without_creating_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            db_path = database_path(app_home)

            self.assert_storage_unavailable(app_home)
            self.assertFalse(app_home.exists())
            self.assertFalse(db_path.exists())

    def test_server_status_endpoint_does_not_load_feature_plugins(self) -> None:
        from branespace.app.server.application.main import create_server_app

        before_modules = set(sys.modules)

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with TestClient(create_server_app(app_home=app_home)) as client:
                self.assertEqual(client.get("/api/v1/status").status_code, 200)

        loaded_plugin_modules = sorted(
            module
            for module in set(sys.modules) - before_modules
            if module == "plugins"
            or module.startswith("plugins.")
            or module == "branespace.plugins"
            or module.startswith("branespace.plugins.")
        )
        self.assertEqual(loaded_plugin_modules, [])

    def test_server_app_does_not_hide_http_surface_import_errors(self) -> None:
        from branespace.app.server.application.main import create_server_app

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

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with (
                patch("builtins.__import__", side_effect=guarded_import),
                self.assertRaisesRegex(ImportError, "surface import bug"),
            ):
                create_server_app(app_home=app_home)


class CountingStartupService:
    def __init__(self) -> None:
        self.count = 0
        self.stop_count = 0

    async def start(self) -> None:
        self.count += 1

    async def stop(self) -> None:
        self.stop_count += 1


class FailingStartupService:
    def __init__(self) -> None:
        self.events: list[str] = []

    async def start(self) -> None:
        self.events.append("start")
        raise RuntimeError("fixture startup failed")

    async def stop(self) -> None:
        self.events.append("stop")


class StackProbeStartupService:
    def __init__(self) -> None:
        self.http_services_locals: list[str] = []

    async def start(self) -> None:
        frame = inspect.currentframe()
        while frame is not None:
            for name, value in frame.f_locals.items():
                if isinstance(value, HttpServices):
                    self.http_services_locals.append(f"{frame.f_code.co_name}:{name}")
            frame = frame.f_back

    async def stop(self) -> None:
        pass


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    entrypoints: dict[str, str] | None = None,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    settings_schema: dict[str, object] | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": entrypoints if entrypoints is not None else {},
                "capabilities": {
                    "provides": [
                        {
                            "name": name,
                            "risk_class": "low",
                        }
                        for name in provides
                    ],
                    "requires": list(requires),
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": settings_schema if settings_schema is not None else {},
            }
        ),
        encoding="utf-8",
    )


def write_runtime_module(plugin_dir: Path, module_name: str, source: str) -> None:
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / f"{module_name}.py").write_text(source, encoding="utf-8")


def runtime_register_count(marker_path: Path) -> int:
    if not marker_path.exists():
        return 0
    return int(marker_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
