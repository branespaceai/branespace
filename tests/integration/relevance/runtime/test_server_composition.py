from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.inspection.storage import read_selected_core_status
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.main import create_server_app
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.relevance.runtime.production import (
    ProductionRelevanceComposition,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class ProductionRelevanceServerCompositionTests(unittest.TestCase):
    def test_injected_query_service_remains_query_only(self) -> None:
        tmpdir = self.enterContext(tempfile.TemporaryDirectory())
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_selected_core(app_home)
        injected = object()
        with patch(
            "branespace.app.server.application.main.create_production_relevance_composition"
        ) as relevance_factory:
            app = create_server_app(
                app_home=app_home,
                relevance_federation_query_service=injected,
            )

        lifespan = app.state.services.lifespan_startup_service
        self.addCleanup(lambda: asyncio.run(lifespan.stop()))

        relevance_factory.assert_not_called()
        endpoint = app.state.services.relevance_federation_endpoint
        self.assertIs(endpoint._query_service, injected)
        self.assertIsNone(endpoint._authorization_ceremony)
        self.assertIsNone(endpoint._maintenance_authorization_ceremony)
        self.assertIsNone(lifespan._relevance_maintenance_worker)

    def test_stale_and_unreachable_selection_deny_runtime_and_report_unavailable(self) -> None:
        cases = (
            ("stale", _stale_database),
            ("unreachable", _unreachable_database),
        )
        for name, arrange in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                app_home = ensure_home(Path(tmpdir) / ".branespace")
                arrange(app_home)
                with (
                    patch(
                        "branespace.app.server.application.main.create_production_relevance_composition"
                    ) as relevance_factory,
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    create_server_app(app_home=app_home)

                relevance_factory.assert_not_called()
                # Selected-storage recovery runs before the full server starts.
                # Its read-only diagnostic remains content-free and unavailable.
                status = read_selected_core_status(app_home)
                self.assertFalse(status.available)
                self.assertNotIn(tmpdir, repr(status))


class ProductionRelevanceShutdownSettlementTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_shutdown_keeps_runtime_until_maintenance_settles(self) -> None:
        await self._assert_inflight_maintenance_settles_before_teardown(
            observation_seconds=0.05, cancel_shutdown=True
        )

    async def _assert_inflight_maintenance_settles_before_teardown(
        self, *, observation_seconds: float, cancel_shutdown: bool
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            app = create_server_app(app_home=app_home)
            lifespan = app.state.services.lifespan_startup_service
            composition = lifespan._relevance_maintenance_worker
            self.assertIs(type(composition), ProductionRelevanceComposition)
            worker = composition.maintenance_runtime.worker
            entered = threading.Event()
            release = threading.Event()
            events: list[str] = []
            mounted_stop = MountedPluginRuntime.stop

            def run_once() -> bool:
                events.append("attempt.started")
                entered.set()
                if not release.wait(15):
                    raise AssertionError("test did not release the maintenance attempt")
                events.append("attempt.settled")
                return True

            async def stop_mounted(runtime: MountedPluginRuntime) -> None:
                events.append("mounted.stop")
                await mounted_stop(runtime)

            with (
                patch.object(worker, "_reconcile", return_value=None),
                patch.object(worker, "_run_once", side_effect=run_once) as run_attempt,
                patch.object(
                    MountedPluginRuntime, "stop", autospec=True, side_effect=stop_mounted
                ) as stop_runtime,
            ):
                shutdown: asyncio.Task[None] | None = None
                try:
                    await lifespan.start()
                    self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                    lifespan.begin_request_drain()
                    shutdown = asyncio.create_task(lifespan.stop())
                    await asyncio.sleep(0.02)
                    if cancel_shutdown:
                        shutdown.cancel()
                    await asyncio.sleep(observation_seconds)

                    self.assertFalse(shutdown.done())
                    self.assertTrue(worker.snapshot.running)
                    self.assertEqual(events, ["attempt.started"])
                    stop_runtime.assert_not_called()

                    release.set()
                    if cancel_shutdown:
                        with self.assertRaises(asyncio.CancelledError):
                            await asyncio.wait_for(shutdown, timeout=2)
                    else:
                        await asyncio.wait_for(shutdown, timeout=2)

                    self.assertFalse(worker.snapshot.running)
                    run_attempt.assert_called_once_with()
                    stop_runtime.assert_awaited_once_with(app.state.plugin_runtime)
                    self.assertEqual(events, ["attempt.started", "attempt.settled", "mounted.stop"])
                finally:
                    release.set()
                    if shutdown is not None:
                        await asyncio.gather(shutdown, return_exceptions=True)
                    await lifespan.stop()


def _stale_database(app_home: Path) -> None:
    initialize_selected_core(app_home)
    with closing(connect_existing_database(database_path(app_home))) as connection:
        latest = connection.execute(
            "SELECT version FROM kernel_migrations "
            "ORDER BY CAST(version AS INTEGER) DESC, version DESC LIMIT 1"
        ).fetchone()
        assert latest is not None
        connection.execute(
            "DELETE FROM kernel_migrations WHERE version = ?",
            (latest["version"],),
        )


def _unreachable_database(app_home: Path) -> None:
    initialize_selected_core(app_home)
    database_path(app_home).write_bytes(b"not a SQLite database")


if __name__ == "__main__":
    unittest.main()
