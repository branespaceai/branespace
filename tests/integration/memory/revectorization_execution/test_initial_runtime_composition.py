"""Real selected-server composition captures one private Memory maintenance port."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from branespace.app.cli.main.storage import invocation_storage_arguments
from branespace.app.runtime.storage.selection import (
    SelectedCoreStorage,
    initialize_selected_core,
    select_core_storage,
)
from branespace.app.server.application import main
from branespace.app.services.agents.runs.memory_aware.foreground import _with_mounted_runtime
from branespace.bootstrap.home.paths import ensure_home


class InitialMemoryRuntimeCompositionTests(unittest.TestCase):
    def test_server_captures_maintenance_once_without_provisioning_on_start(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        home = ensure_home(root / "home")
        initialize_selected_core(home)
        maintenance = Mock()
        with (
            patch.object(
                SelectedCoreStorage, "memory_native_vector_layouts", return_value=maintenance
            ) as capture,
            patch.object(
                main,
                "_generate_http_command_authority_secret",
                return_value="disposable-server-proof",
            ),
        ):
            app = main.create_server_app(app_home=home, plugin_source_roots=())
            runtime = app.state.plugin_runtime
            self.addCleanup(lambda: asyncio.run(runtime.stop()))
            capture.assert_called_once_with()
            self.assertIs(
                runtime.loading_result._publication_metadata.memory_native_vector_layouts,
                maintenance,
            )
            with TestClient(
                app, headers={"Authorization": "Bearer disposable-server-proof"}
            ) as client:
                response = client.get("/api/v1/events")
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIsNone(response.json()["database_error"])
            self.assertEqual(maintenance.mock_calls, [])

    def test_foreground_runtime_keeps_the_cli_captured_maintenance_port(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        home = ensure_home(root / "home")
        initialize_selected_core(home)
        selected = select_core_storage(home)
        maintenance = Mock()
        with patch.object(
            SelectedCoreStorage, "memory_native_vector_layouts", return_value=maintenance
        ) as capture:
            arguments = invocation_storage_arguments(selected, include_memory=True)
        capture.assert_called_once_with()
        publication = _with_mounted_runtime(
            home=home,
            source_roots=(),
            storage_provider=arguments["storage_provider"],
            memory_native_vector_layouts=arguments["memory_native_vector_layouts"],
            operation=lambda runtime: runtime.loading_result._publication_metadata,
        )
        self.assertIs(publication.storage_provider, arguments["storage_provider"])
        self.assertIs(publication.memory_native_vector_layouts, maintenance)
        self.assertEqual(maintenance.mock_calls, [])
