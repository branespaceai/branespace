"""Explicit archive pins bind the Windows starter payload before native writes."""

import hashlib
import json
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation import starter


class StarterArchiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        name = "plugins/stewards/fixture/plugin.json"
        raw = b"inert fixture bytes"
        self.files = {name: raw}
        self.record = {
            "schema": "branespace.desktop_starter_inventory.v1",
            "release_qualified": False,
            "plugins": {starter.WINDOWS_COMPUTER_PLUGIN: {}},
            "files": {
                name: {
                    "size": len(raw),
                    "sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
                    "executable": False,
                }
            },
        }

    def archive(self, *, extra=None, symlink=False):
        path = self.root / "starter.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(starter.INVENTORY, json.dumps(self.record))
            for name, raw in {**self.files, **(extra or {})}.items():
                entry = zipfile.ZipInfo(name)
                if symlink:
                    entry.create_system = 3
                    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(entry, raw)
        return path, hashlib.sha256(path.read_bytes()).hexdigest()

    def test_exact_archive_preserves_inert_bytes_and_inventory(self):
        files, record = starter.read_starter(*self.archive())
        self.assertEqual(record, self.record)
        self.assertEqual({n: v for n, v in files.items() if n != starter.INVENTORY}, self.files)

    def test_wrong_external_pin_is_refused_even_when_internal_hashes_agree(self):
        path, _digest = self.archive()
        with self.assertRaisesRegex(ReleaseValidationError, "explicit pin"):
            starter.read_starter(path, "0" * 64)

    def test_two_source_captures_use_the_same_bytes_and_fixed_archive_metadata(self):
        def capture(_sources, output, *, computer_plugin_id):
            self.assertEqual(computer_plugin_id, starter.WINDOWS_COMPUTER_PLUGIN)
            (output / starter.INVENTORY).write_text(json.dumps(self.record))
            for name, raw in self.files.items():
                path = output / name
                path.parent.mkdir(parents=True)
                path.write_bytes(raw)

        with patch(
            "tools.web_shell.distribution.starter_plugins.capture_starter_plugins",
            side_effect=capture,
        ):
            for name in ("direct", "chocolatey"):
                starter.capture_starter((), self.root / name)
        first = self.root / "direct/windows-starter.zip"
        self.assertEqual(
            first.read_bytes(), (self.root / "chocolatey/windows-starter.zip").read_bytes()
        )
        with zipfile.ZipFile(first) as archive:
            for entry in archive.infolist():
                self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(entry.external_attr >> 16, stat.S_IFREG | 0o644)

    def test_changed_missing_or_extra_file_is_refused(self):
        for case in ("changed", "missing", "extra"):
            original = self.files.copy()
            if case == "changed":
                self.files[next(iter(self.files))] = b"changed"
            if case == "missing":
                self.files = {}
            args = self.archive(extra={"unlisted.py": b"code"} if case == "extra" else None)
            with self.subTest(case=case), self.assertRaises(ReleaseValidationError):
                starter.read_starter(*args)
            self.files = original

    def test_non_windows_inventory_and_symlink_payload_are_refused(self):
        for case in ("host", "symlink"):
            plugins = self.record["plugins"]
            if case == "host":
                self.record["plugins"] = {"ai.branespace.provider.computer.local_macos": {}}
            with self.subTest(case=case), self.assertRaises(ReleaseValidationError):
                starter.read_starter(*self.archive(symlink=case == "symlink"))
            self.record["plugins"] = plugins

    def test_windows_unsafe_path_is_refused_even_with_matching_inventory(self):
        raw = b"inert"
        for name in ("plugins/../escape", "plugins/nul.txt", "plugins/stream:secret"):
            self.files = {name: raw}
            self.record["files"] = {
                name: {
                    "size": len(raw),
                    "sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
                    "executable": False,
                }
            }
            with self.subTest(name=name), self.assertRaises(ReleaseValidationError):
                starter.read_starter(*self.archive())
