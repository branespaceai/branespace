"""Windows manifest reads retain exact bytes and descriptor stability checks."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.plugins import manifest_io
from branespace.kernel.domain.extensions.plugins import PluginManifestValidationError


class ManifestFingerprintTests(unittest.TestCase):
    def test_cross_api_birthtime_does_not_replace_descriptor_change_time(self):
        original = SimpleNamespace(
            st_dev=1,
            st_ino=2,
            st_mode=0o100600,
            st_size=3,
            st_mtime_ns=4,
            st_ctime_ns=5,
            st_birthtime_ns=5,
        )
        changed = SimpleNamespace(**vars(original))
        changed.st_ctime_ns = 6
        with patch.object(manifest_io.os, "name", "nt"):
            self.assertEqual(
                manifest_io._manifest_file_fingerprint(original, compare_path=True),
                manifest_io._manifest_file_fingerprint(changed, compare_path=True),
            )
            self.assertNotEqual(
                manifest_io._manifest_file_fingerprint(original),
                manifest_io._manifest_file_fingerprint(changed),
            )


@unittest.skipUnless(sys.platform == "win32", "requires native Windows metadata semantics")
class NativeWindowsManifestTests(unittest.TestCase):
    def test_modified_manifest_reads_exact_bytes_and_rejects_descriptor_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plugin.json"
            path.write_bytes(b"before")
            contents = b'{\r\n"value":"after"\r\n}\x1a'
            path.write_bytes(contents)
            # Setting a historical mtime separates file birth and change times,
            # reproducing discovery of an unpacked distribution manifest.
            os.utime(path, ns=(0, 0))
            self.assertEqual(manifest_io._read_bounded_regular_manifest(path), contents)
            with path.open("rb") as stream:
                observed = os.fstat(stream.fileno())
            fields = (
                "st_dev",
                "st_ino",
                "st_mode",
                "st_size",
                "st_mtime_ns",
                "st_ctime_ns",
                "st_birthtime_ns",
            )
            changed = SimpleNamespace(**{name: getattr(observed, name) for name in fields})
            changed.st_ctime_ns += 1
            with (
                patch.object(manifest_io.os, "fstat", side_effect=(observed, changed)),
                self.assertRaises(PluginManifestValidationError),
            ):
                manifest_io._read_bounded_regular_manifest(path)
