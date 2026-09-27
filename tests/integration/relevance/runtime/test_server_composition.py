from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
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
    initialize_database_with_result,
)


class ProductionRelevanceServerCompositionTests(unittest.TestCase):
    def test_healthy_boot_shares_one_production_composition_and_secret_vault(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database_with_result(app_home)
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
                    side_effect=lambda _worker: events.append("maintenance.stop"),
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
                vault=vault,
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
            maintenance_stop.assert_called_once_with(composition.maintenance_runtime)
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
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database_with_result(app_home)
            injected = object()
            with patch(
                "branespace.app.server.application.main.create_production_relevance_composition"
            ) as relevance_factory:
                app = create_server_app(
                    app_home=app_home,
                    relevance_federation_query_service=injected,
                )

            relevance_factory.assert_not_called()
            endpoint = app.state.services.relevance_federation_endpoint
            lifespan = app.state.services.lifespan_startup_service
            self.assertIs(endpoint._query_service, injected)
            self.assertIsNone(endpoint._authorization_ceremony)
            self.assertIsNone(endpoint._maintenance_authorization_ceremony)
            self.assertIsNone(lifespan._relevance_maintenance_worker)

    def test_stale_and_unreachable_databases_keep_diagnostics_available(self) -> None:
        cases = (
            ("stale", _stale_database),
            ("unreachable", _unreachable_database),
        )
        for name, arrange in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                app_home = ensure_home(Path(tmpdir) / ".branespace")
                arrange(app_home)
                with patch(
                    "branespace.app.server.application.main.create_production_relevance_composition"
                ) as relevance_factory:
                    app = create_server_app(app_home=app_home)
                    with TestClient(app) as client:
                        response = client.get("/api/v1/status")

                relevance_factory.assert_not_called()
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.json()["healthy"])
                endpoint = app.state.services.relevance_federation_endpoint
                lifespan = app.state.services.lifespan_startup_service
                self.assertIsNone(endpoint._query_service)
                self.assertIsNone(endpoint._authorization_ceremony)
                self.assertIsNone(endpoint._maintenance_authorization_ceremony)
                self.assertIsNone(lifespan._relevance_maintenance_worker)
                self.assertNotIn(tmpdir, str(response.json()))


def _stale_database(app_home: Path) -> None:
    initialize_database_with_result(app_home)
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
    database_path(app_home).write_bytes(b"not a SQLite database")


if __name__ == "__main__":
    unittest.main()
