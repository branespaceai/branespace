from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.inspection.storage import read_selected_core_status
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.main import create_server_app
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.relevance.maintenance.runtime import (
    RelevanceHostProjectionMaintenanceRuntime,
)
from branespace.app.services.relevance.query.preparation import ProductionRelevanceQueryService
from branespace.app.services.relevance.query.settlement_recovery import QuerySettlementRecovery
from branespace.app.services.relevance.runtime.production import (
    ProductionRelevanceComposition,
    create_production_relevance_composition,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class ProductionRelevanceServerCompositionTests(unittest.TestCase):
    def test_healthy_boot_shares_one_production_composition_and_secret_vault(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            vault = object()
            events: list[str] = []
            recover_prior_runtime = ProductionRelevanceQueryService._recover_prior_runtime_once

            def recover_queries(service):
                events.append("query.recover")
                recover_prior_runtime(service)

            with (
                patch(
                    "branespace.app.server.application.main.default_secret_vault_registry",
                    return_value=vault,
                ) as vault_factory,
                patch(
                    "branespace.app.server.application.main.create_production_relevance_composition",
                    wraps=create_production_relevance_composition,
                ) as relevance_factory,
                patch.object(
                    ProductionRelevanceQueryService,
                    "_recover_prior_runtime_once",
                    autospec=True,
                    side_effect=recover_queries,
                ) as query_recovery,
                patch.object(
                    QuerySettlementRecovery,
                    "start",
                    autospec=True,
                    side_effect=lambda _worker: events.append("receipt.start"),
                ) as receipt_start,
                patch.object(
                    QuerySettlementRecovery,
                    "stop",
                    autospec=True,
                    side_effect=lambda _worker: events.append("receipt.stop"),
                ) as receipt_stop,
                patch.object(
                    RelevanceHostProjectionMaintenanceRuntime,
                    "start",
                    autospec=True,
                    side_effect=lambda _worker: events.append("maintenance.start"),
                ) as maintenance_start,
                patch.object(
                    RelevanceHostProjectionMaintenanceRuntime,
                    "stop",
                    autospec=True,
                    side_effect=lambda _worker, **_kwargs: events.append("maintenance.stop"),
                ) as maintenance_stop,
            ):
                app = create_server_app(app_home=app_home)
                with TestClient(app) as client:
                    response = client.get("/api/v1/status")

            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["healthy"])
            vault_factory.assert_called_once_with()
            relevance_factory.assert_called_once_with(
                app_home=app_home,
                plugin_source_roots=(app_home / "plugins",),
                mounted_runtime=app.state.plugin_runtime,
                native_vector_layouts=None,
                vault=vault,
            )
            memory_command = app.state.services.memory_aware_agent_run_command
            self.assertIsNotNone(memory_command._native_stats_repository)
            self.assertIs(
                app.state.plugin_runtime.loading_result._publication_metadata.storage_provider,
                memory_command._storage_provider,
            )
            endpoint = app.state.services.relevance_federation_endpoint
            lifespan = app.state.services.lifespan_startup_service
            composition = lifespan._relevance_maintenance_worker
            self.assertIs(type(composition), ProductionRelevanceComposition)
            self.assertIs(endpoint._query_service, composition.query_service)
            self.assertIs(endpoint._authorization_ceremony, composition.authorization_ceremony)
            self.assertIs(
                endpoint._maintenance_authorization_ceremony,
                composition.maintenance_authorization_ceremony,
            )
            receipt = composition.query_service._settlement_recovery
            query_recovery.assert_called_once_with(composition.query_service)
            self.assertTrue(composition.query_service._recovered)
            receipt_start.assert_called_once_with(receipt)
            receipt_stop.assert_called_once_with(receipt)
            maintenance_start.assert_called_once_with(composition.maintenance_runtime)
            maintenance_stop.assert_called_once_with(
                composition.maintenance_runtime, timeout_seconds=None
            )
            self.assertEqual(
                events,
                [
                    "query.recover",
                    "receipt.start",
                    "maintenance.start",
                    "maintenance.stop",
                    "receipt.stop",
                ],
            )
            self.assertIs(app.state.services.domain_record_endpoint._vault, vault)
            self.assertIs(
                app.state.services.domain_record_authority_endpoint._ceremony._vault,
                vault,
            )
            self.assertIs(app.state.services.secret_command._vault, vault)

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
    async def test_shutdown_waits_beyond_five_seconds_for_inflight_maintenance(self) -> None:
        await self._assert_inflight_maintenance_settles_before_teardown(
            observation_seconds=5.1, cancel_shutdown=False
        )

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


class RelevanceQueryUpdateTests(unittest.TestCase):
    def query_service(self):
        from tests.unit.app.services.relevance import test_production

        composition = test_production.ProductionRelevanceCompositionTests.lifecycle_composition(
            self
        )
        query = composition.query_service
        self.addCleanup(query._settlement_recovery.stop)
        self.assertTrue(query._settlement_recovery.reconcile_once())
        query._settlement_recovery.start()
        return query

    def test_timed_out_query_and_readiness_threads_prevent_update_settlement(self):
        for family in ("query", "readiness"):
            with self.subTest(family=family):
                query = self.query_service()
                recovery = query._settlement_recovery
                route = SimpleNamespace(operation_route_digest="sha256:" + "a" * 64)
                lane = (
                    query._query_invocation_lane(route)
                    if family == "query"
                    else query._readiness_invocation_lane(route)
                )
                entered, release, returned = threading.Event(), threading.Event(), threading.Event()
                calls = []

                def provider(
                    calls=calls, family=family, entered=entered, release=release, returned=returned
                ):
                    calls.append(family)
                    entered.set()
                    try:
                        if not release.wait(3):
                            raise AssertionError("provider was not released")
                        raise RuntimeError("synthetic provider failure after caller timeout")
                    finally:
                        returned.set()

                with recovery.reserve(family):
                    pass
                try:
                    result = lane.invoke(provider, deadline_seconds=0.01)
                    state = result[0] if family == "readiness" else result.state.value
                    self.assertEqual(state, "timed_out")
                    self.assertTrue(entered.is_set())
                    # The caller may have durably recorded outcome_unknown while
                    # the same native provider thread still owns work.
                    recovery.settled(family)
                    self.assertEqual(recovery.pending, 0)
                    hold = query.pause_for_update()
                    self.assertFalse(query.update_pause_settled(hold))
                    with self.assertRaises(RuntimeError), recovery.reserve("new-operation"):
                        self.fail("Paused query admission accepted a new operation.")
                    release.set()
                    self.assertTrue(returned.wait(1))
                    deadline = monotonic() + 2
                    while not query.update_pause_settled(hold) and monotonic() < deadline:
                        sleep(0.001)
                    self.assertTrue(query.update_pause_settled(hold))
                    self.assertEqual(calls, [family])
                    query.resume_after_update(hold)
                    with recovery.reserve("after-release"):
                        pass
                    recovery.settled("after-release")
                finally:
                    release.set()
                    self.assertTrue(returned.wait(2))

    def test_query_probe_rechecks_hold_after_observing_provider_lanes(self):
        query = self.query_service()
        lane = query._query_invocation_lane(
            SimpleNamespace(operation_route_digest="sha256:" + "b" * 64)
        )
        hold = query.pause_for_update()

        def release_during_probe(_lane):
            query.resume_after_update(hold)
            return False

        with (
            patch.object(
                type(lane), "has_active_work", autospec=True, side_effect=release_during_probe
            ),
            self.assertRaises(RuntimeError),
        ):
            query.update_pause_settled(hold)


if __name__ == "__main__":
    unittest.main()
