"""Real selected-server composition captures one private Memory maintenance port."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.custody.handoff import InstanceUpdateGroup
from branespace.app.runtime.storage.selection import (
    initialize_selected_core,
)
from branespace.app.server.application import main
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.bootstrap.home.paths import ensure_home


class InitialMemoryRuntimeCompositionTests(unittest.TestCase):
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
