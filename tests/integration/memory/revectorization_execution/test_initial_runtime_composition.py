"""Real selected-server composition captures one private Memory maintenance port."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.cli.main.storage import invocation_storage_arguments
from branespace.app.runtime.custody.handoff import InstanceUpdateGroup
from branespace.app.runtime.storage.selection import (
    SelectedCoreStorage,
    initialize_selected_core,
    select_core_storage,
)
from branespace.app.server.application import main
from branespace.app.services.agents.runs.memory_aware.foreground import _with_mounted_runtime
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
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
            publication = runtime.loading_result._publication_metadata
            self.assertEqual(publication.home, home)
            self.assertIs(
                runtime_storage_provider(home, runtime.loading_result),
                publication.storage_provider,
            )
            with self.assertRaisesRegex(ValueError, "profile_runtime_publication_unavailable"):
                runtime_storage_provider(root / "another-home", runtime.loading_result)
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

    @unittest.skipUnless(os.name == "nt", "Windows native short-path spelling")
    def test_windows_short_home_can_start_without_rewriting_its_identity(self):
        import ctypes
        from ctypes import wintypes

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        long_home = ensure_home(root / "instance with a long directory name")
        short_name = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
        short_name.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
        short_name.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        length = short_name(str(long_home), buffer, len(buffer))
        if not length:
            raise ctypes.WinError(ctypes.get_last_error())
        self.assertLess(length, len(buffer))
        home = Path(buffer.value)
        if home == home.resolve():
            self.skipTest("This filesystem does not provide a distinct short name")
        initialize_selected_core(home)
        app = main.create_server_app(app_home=home, plugin_source_roots=())
        runtime = app.state.plugin_runtime
        self.addCleanup(lambda: asyncio.run(runtime.stop()))
        publication = runtime.loading_result._publication_metadata
        self.assertEqual(publication.home, home)
        self.assertIs(
            runtime_storage_provider(home, runtime.loading_result), publication.storage_provider
        )
        # Alias spelling must not count the same instance twice in an update.
        with self.assertRaisesRegex(ValueError, "distinct directories"):
            InstanceUpdateGroup(
                (home, home.resolve()), update_id=str(uuid4()), selection_digest="f" * 64
            )
