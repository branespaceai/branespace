"""Distributed application reads must not loosen private instance custody."""

import json
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.desktop import application, bundles, catalog, files, inputs
from branespace.app.runtime.desktop.files import DesktopServiceError

ROOT = Path(__file__).resolve().parents[4]


def changed_stat(info, **changes):
    return SimpleNamespace(
        **{
            **{key: getattr(info, key) for key in dir(info) if key.startswith("st_")},
            **changes,
        }
    )


class SharedApplicationInputsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))).resolve()
        self.metadata = self.root / "desktop.json"
        self.value = {
            "schema": application.APP_SCHEMA,
            "compatibility_sha256": "sha256:" + "a" * 64,
        }
        self.metadata.write_text(json.dumps(self.value))
        self.metadata.chmod(0o644)

    def ownership(self, owner, *, all_paths=False):
        original_lstat, original_fstat = Path.lstat, os.fstat

        def lstat(path, *args, **kwargs):
            info = original_lstat(path, *args, **kwargs)
            if all_paths and path.is_relative_to(self.root):
                return changed_stat(info, st_uid=owner)
            return info

        self.enterContext(patch.object(Path, "lstat", lstat))
        self.enterContext(
            patch.object(os, "fstat", lambda fd: changed_stat(original_fstat(fd), st_uid=owner))
        )

    def starter(self):
        root = self.root / "plugins"
        for group in ("stewards", "runtimes"):
            (root / group).mkdir(parents=True)
        plugin = root / "stewards/conversations"
        plugin.mkdir()
        shutil.copyfile(ROOT / "plugins/core.conversations/plugin.json", plugin / "plugin.json")
        self.enterContext(
            patch.object(
                catalog, "starter_plugin_ids", return_value={"ai.branespace.core.conversations"}
            )
        )
        return plugin

    def test_public_metadata_is_accepted_only_by_application_reader(self):
        self.assertEqual(inputs.read_json(self.metadata), self.value)
        with self.assertRaises(DesktopServiceError):
            files.read_json(self.metadata)

    def test_root_owned_metadata_is_not_private_service_authority(self):
        self.metadata.chmod(0o600)
        self.ownership(0)
        self.assertEqual(inputs.read_json(self.metadata), self.value)
        with self.assertRaises(DesktopServiceError):
            files.read_json(self.metadata)

    def test_shared_inputs_reach_spec_without_initializing_home(self):
        self.starter()
        runtime = self.root / "runtime"
        runtime.mkdir()
        self.ownership(0, all_paths=True)
        home = self.root / "instance"
        with (
            patch.object(application.sys, "executable", str(runtime / "bin/python3.14")),
            patch.object(application.sys, "prefix", str(runtime)),
            patch.object(application.sys, "base_prefix", str(runtime)),
        ):
            spec = application.app_spec(self.root, home)
        self.assertEqual(spec.plugin_source_roots, (self.root / "plugins",))
        self.assertFalse(home.exists())
        with self.assertRaises(DesktopServiceError):
            files.directory(self.root)
        with self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.root)

    def test_foreign_metadata_owner_is_rejected(self):
        self.ownership(os.getuid() + 100)
        with self.assertRaises(DesktopServiceError):
            inputs.read_json(self.metadata)

    def test_foreign_parent_owner_is_rejected_even_when_not_publicly_writable(self):
        original = Path.lstat
        with (
            patch.object(
                Path,
                "lstat",
                lambda path: (
                    changed_stat(original(path), st_uid=os.getuid() + 100)
                    if path == self.root
                    else original(path)
                ),
            ),
            self.assertRaises(DesktopServiceError),
        ):
            inputs.read_json(self.metadata)

    def test_writable_metadata_or_application_directory_is_rejected(self):
        for mode in (0o620, 0o602, 0o666):
            with self.subTest(mode=mode):
                self.metadata.chmod(mode)
                with self.assertRaises(DesktopServiceError):
                    inputs.read_json(self.metadata)
        self.metadata.chmod(0o644)
        for mode in (0o770, 0o707, 0o1777):
            with self.subTest(directory_mode=mode):
                self.root.chmod(mode)
                with self.assertRaises(DesktopServiceError):
                    inputs.read_json(self.metadata)
        self.root.chmod(0o700)

    def test_path_indirection_and_parent_traversal_are_rejected(self):
        real = self.root / "real"
        real.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(real, target_is_directory=True)
        for path in (Path("relative"), alias, real / "..", alias / "child"):
            with self.subTest(path=path), self.assertRaises(DesktopServiceError):
                inputs.directory(path)
        link = self.root / "metadata-link"
        link.symlink_to(self.metadata)
        with self.assertRaises((DesktopServiceError, OSError)):
            inputs.read_json(link)
        os.link(self.metadata, self.root / "hardlink")
        with self.assertRaises(DesktopServiceError):
            inputs.read_json(self.metadata)

    def test_special_files_fail_without_blocking(self):
        fifo = self.root / "pipe"
        os.mkfifo(fifo, 0o600)
        with self.assertRaises(DesktopServiceError):
            inputs.read_json(fifo)

    def test_metadata_is_bounded_and_rejects_malformed_or_ambiguous_json(self):
        for raw in (
            b"x" * (inputs.MAX_METADATA_BYTES + 1),
            b'{"schema":1,"schema":2}',
            b"[]",
            b"\xff",
            b'{"a":',
            b"[" * 2000,
        ):
            with self.subTest(prefix=raw[:20]):
                self.metadata.write_bytes(raw)
                with self.assertRaises(DesktopServiceError):
                    inputs.read_json(self.metadata)

    def test_change_during_metadata_read_is_rejected(self):
        original = os.fstat
        calls = 0

        def changing(fd):
            nonlocal calls
            calls += 1
            info = original(fd)
            return changed_stat(info, st_mtime_ns=info.st_mtime_ns + calls)

        with patch.object(os, "fstat", changing), self.assertRaises(DesktopServiceError):
            inputs.read_json(self.metadata)

    def test_catalog_checks_nested_files_before_discovery(self):
        plugin = self.starter()
        nested = plugin / "runtime"
        nested.mkdir()
        code = nested / "provider.py"
        code.write_text("raise AssertionError('catalogue must never execute code')\n")
        self.assertEqual(catalog.catalog_roots(self.root), (self.root / "plugins",))
        for mode in (0o666, stat.S_ISVTX | 0o777):
            code.chmod(mode)
            with patch.object(catalog, "discover_source_plugins") as discover:
                with self.assertRaisesRegex(DesktopServiceError, "catalog_unavailable"):
                    catalog.catalog_roots(self.root)
                discover.assert_not_called()
        code.unlink()
        code.symlink_to(plugin / "plugin.json")
        with self.assertRaisesRegex(DesktopServiceError, "catalog_unavailable"):
            catalog.catalog_roots(self.root)

    def test_catalog_rejects_foreign_files_links_specials_and_excess_entries(self):
        plugin = self.starter()
        with patch.object(inputs, "MAX_CATALOG_ENTRIES", 1), self.assertRaises(DesktopServiceError):
            catalog.catalog_roots(self.root)
        path = plugin / "foreign"
        path.write_text("inert")
        original = os.DirEntry.stat
        with (
            patch.object(
                os.DirEntry,
                "stat",
                lambda entry, **kwargs: (
                    changed_stat(original(entry, **kwargs), st_uid=os.getuid() + 100)
                    if entry.name == "foreign"
                    else original(entry, **kwargs)
                ),
            ),
            self.assertRaises(DesktopServiceError),
        ):
            catalog.catalog_roots(self.root)
        path.unlink()
        os.mkfifo(path)
        with self.assertRaises(DesktopServiceError):
            catalog.catalog_roots(self.root)
