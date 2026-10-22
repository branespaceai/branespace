"""Selected-store updates and recovery through a real Windows short home name."""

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

PRELUDE = """
import hashlib, json, sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.custody import storage
from branespace.app.runtime.storage.selection import _binding_descriptor, select_core_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.maintenance import read_maintenance, stage_maintenance
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

home = resolve_home(Path(sys.argv[1]))
assert home != home.resolve(), 'Native alias was normalized away before inspection'
bindings = read_bindings(home)
before = bindings[1]
database_digest = hashlib.sha256(database_path(home).read_bytes()).hexdigest()
after = replace(before, artifact_digest=_binding_descriptor(before, home).artifact_digest,
                selection_revision=before.selection_revision + 1)
scope = storage.inspect_selected_core_update(home, before=before, after=after)
"""


@unittest.skipUnless(os.name == "nt", "Native Windows update inspection and admission")
class WindowsUpdateInspectionTests(unittest.TestCase):
    def setUp(self):
        from ctypes import wintypes

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "candidate"
        shutil.copytree(
            Path(__file__).resolve().parents[5] / "branespace",
            self.source / "branespace",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        long_home = ensure_home(self.root / "instance with a long directory name")
        short_name = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
        short_name.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
        short_name.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        length = short_name(str(long_home), buffer, len(buffer))
        if not length:
            raise ctypes.WinError(ctypes.get_last_error())
        self.assertLess(length, len(buffer))
        self.home = Path(buffer.value)
        if self.home == self.home.resolve():
            self.skipTest("This filesystem does not provide a distinct short name")
        self.assertTrue(self.home.samefile(long_home))
        self.run_child("-m", "branespace", "init", "--home")
        marker = self.source / "branespace/__init__.py"
        marker.write_text(marker.read_text() + "\n# Disposable update candidate.\n")

    def run_child(self, *arguments):
        # Preserve stack locations if initialization stalls on a hosted runner.
        # No locals are printed; the original one-minute execution budget stays.
        diagnostic = """
import faulthandler, runpy, sys
mode, payload = sys.argv[1:3]
sys.argv = [payload if mode == '-m' else '-c', *sys.argv[3:]]
faulthandler.dump_traceback_later(20, repeat=True)
try:
    if mode == '-m':
        runpy.run_module(payload, run_name='__main__', alter_sys=True)
    elif mode == '-c':
        exec(compile(payload, '<windows-update-probe>', 'exec'))
    else:
        raise AssertionError('Unsupported fixture command')
finally:
    faulthandler.cancel_dump_traceback_later()
"""
        try:
            result = subprocess.run(
                [sys.executable, "-B", "-c", diagnostic, *arguments, str(self.home)],
                cwd=self.source,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except subprocess.TimeoutExpired as error:
            output = b"\n".join(value for value in (error.stdout, error.stderr) if value)
            self.fail(
                "Windows update fixture timed out; retained child diagnostics:\n"
                + output.decode("utf-8", errors="replace")
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_short_home_inspection_preserves_database_and_selection(self):
        result = self.run_child(
            "-c",
            PRELUDE
            + """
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

    def test_short_home_committed_admission_is_published_without_database_replay(self):
        self.run_child(
            "-c",
            PRELUDE
            + """
with personal_storage_maintenance(home, require_existing=True) as custody:
    with patch('branespace.app.runtime.storage.maintenance.publish_maintained_binding',
               side_effect=OSError('disposable publication interruption')):
        try:
            storage.admit_selected_core_update(home, custody=custody, expected=scope)
        except OSError as error:
            assert str(error) == 'disposable publication interruption'
        else:
            raise AssertionError('Unpublished admission reported success')
    assert read_bindings(home) == bindings and read_maintenance(home) == scope.intent
    committed_digest = hashlib.sha256(database_path(home).read_bytes()).hexdigest()
    with patch.object(storage, 'maintain_selected_core_under_maintenance',
                      side_effect=AssertionError('database admission replay')):
        result = storage.resume_selected_core_update(
            home, custody=custody, expected=scope.intent,
            source_migration_digest=scope.storage.applied_migration_digest)
        assert result.applied_count == 0
        assert storage.admit_selected_core_update(home, custody=custody, expected=scope) == result
    assert hashlib.sha256(database_path(home).read_bytes()).hexdigest() == committed_digest
assert read_maintenance(home) == scope.intent
assert read_bindings(home)[1] == after
assert select_core_storage(home).binding == after
""",
        )
        self.run_child("-m", "branespace", "init", "--home")

    def test_short_home_unknown_outcome_and_released_custody_cannot_publish(self):
        self.run_child(
            "-c",
            PRELUDE
            + """
with personal_storage_maintenance(home, require_existing=True) as custody:
    stage_maintenance(home, scope.intent)
    with (
        patch('branespace.data_layer.sqlite.runtime.provider.inspect_personal_maintenance',
              side_effect=CoreStorageUnavailable('disposable unavailable observation')),
        patch.object(storage, 'maintain_selected_core_under_maintenance') as maintain,
        patch.object(storage, 'publish_maintained_binding') as publish,
    ):
        try:
            storage.resume_selected_core_update(
                home, custody=custody, expected=scope.intent,
                source_migration_digest=scope.storage.applied_migration_digest)
        except CoreStorageUnavailable:
            pass
        else:
            raise AssertionError('Unknown outcome inferred as uncommitted')
        maintain.assert_not_called()
        publish.assert_not_called()
with patch.object(storage, '_selected_provider') as provider:
    try:
        storage.resume_selected_core_update(
            home, custody=custody, expected=scope.intent,
            source_migration_digest=scope.storage.applied_migration_digest)
    except CoreStorageUnavailable:
        pass
    else:
        raise AssertionError('Released custody admitted a storage update')
    provider.assert_not_called()
assert read_bindings(home) == bindings and read_maintenance(home) == scope.intent
assert hashlib.sha256(database_path(home).read_bytes()).hexdigest() == database_digest
""",
        )
