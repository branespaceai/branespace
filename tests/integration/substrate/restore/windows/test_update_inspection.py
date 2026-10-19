"""Selected-store update inspection through a real Windows short home name."""

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home


@unittest.skipUnless(os.name == "nt", "Native Windows update inspection")
class WindowsUpdateInspectionTests(unittest.TestCase):
    def test_short_home_inspection_preserves_database_and_selection(self):
        from ctypes import wintypes

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "candidate"
            shutil.copytree(
                Path(__file__).resolve().parents[5] / "branespace",
                source / "branespace",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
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
            self.assertTrue(home.samefile(long_home))

            def run(*arguments):
                result = subprocess.run(
                    [sys.executable, "-B", *arguments, str(home)],
                    cwd=source,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return result

            run("-m", "branespace", "init", "--home")
            marker = source / "branespace/__init__.py"
            marker.write_text(marker.read_text() + "\n# Disposable update candidate.\n")
            result = run(
                "-c",
                """
import hashlib, json, sys
from dataclasses import replace
from pathlib import Path
from branespace.app.runtime.custody.storage import inspect_selected_core_update
from branespace.app.runtime.storage.selection import _binding_descriptor
from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.maintenance import read_maintenance
from branespace.data_layer.sqlite.database.manager import database_path

home = resolve_home(Path(sys.argv[1]))
assert home != home.resolve(), 'Native alias was normalized away before inspection'
bindings = read_bindings(home)
before = bindings[1]
database_digest = hashlib.sha256(database_path(home).read_bytes()).hexdigest()
after = replace(before, artifact_digest=_binding_descriptor(before, home).artifact_digest,
                selection_revision=before.selection_revision + 1)
scope = inspect_selected_core_update(home, before=before, after=after)
scope.storage.require_compatible_forward()
assert scope.intent.before == before and scope.intent.after == after
assert scope.storage.pending == ()
assert read_bindings(home) == bindings
assert read_maintenance(home) is None
assert hashlib.sha256(database_path(home).read_bytes()).hexdigest() == database_digest
print(json.dumps({'inspected': True, 'unchanged': True}))
""",
            )
            self.assertEqual(json.loads(result.stdout), {"inspected": True, "unchanged": True})
