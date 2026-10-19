import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.desktop import bundles
from branespace.app.runtime.desktop.files import DesktopServiceError


class LocalBundleTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app = self.root / "App.app"
        self.app.mkdir(mode=0o700)
        self.file = self.app / "binary"
        self.file.write_bytes(b"local bundle")

    def test_fingerprint_survives_relocation_but_detects_bytes_modes_and_links(self):
        old = bundles.fingerprint(self.app)
        moved = self.root / "Moved.app"
        self.app.rename(moved)
        self.assertEqual(bundles.fingerprint(moved), old)
        path = moved / "binary"
        path.chmod(stat.S_IMODE(path.stat().st_mode) | 0o100)
        self.assertNotEqual(bundles.fingerprint(moved), old)
        (moved / "alias").symlink_to("binary")
        linked = bundles.fingerprint(moved)
        path.write_bytes(b"changed")
        self.assertNotEqual(bundles.fingerprint(moved), linked)

    def test_external_links_hardlinks_special_files_and_writable_input_refuse(self):
        link = self.app / "alias"
        link.symlink_to(self.file)
        with self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.app)
        link.unlink()
        os.link(self.file, link)
        with self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.app)
        link.unlink()
        os.mkfifo(link)
        with self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.app)
        link.unlink()
        self.file.chmod(0o666)
        with self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.app)

    def test_limits_are_checked_before_large_input_is_read(self):
        with patch.object(bundles, "MAX_BYTES", 1), self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.app)
        with patch.object(bundles, "MAX_ENTRIES", 1), self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.app)

    @unittest.skipUnless(sys.platform == "linux", "Native Linux tree publication")
    def test_linux_copy_and_exchange_preserve_both_exact_trees(self):
        self.file.chmod(0o700)
        os.setxattr(self.file, "user.branespace_fixture", b"retained")
        (self.app / "relative-link").symlink_to("binary")
        previous = bundles.fingerprint(self.app)
        staged = self.root / "Staged"
        bundles.copy(self.app, staged, user_home=self.root)
        self.assertEqual(bundles.fingerprint(staged), previous)
        self.assertNotEqual(self.file.stat().st_ino, (staged / "binary").stat().st_ino)
        self.assertEqual(os.getxattr(staged / "binary", "user.branespace_fixture"), b"retained")
        (staged / "binary").write_bytes(b"next version")
        candidate = bundles.fingerprint(staged, flush=True)
        bundles.swap(self.app, staged)
        self.assertEqual(
            (bundles.fingerprint(self.app), bundles.fingerprint(staged)), (candidate, previous)
        )
        with self.assertRaisesRegex(DesktopServiceError, "replacement_unverified"):
            bundles.swap(self.app, self.root / "Missing")
        self.assertEqual(
            (bundles.fingerprint(self.app), bundles.fingerprint(staged)), (candidate, previous)
        )

    def test_process_observation_refuses_unknown_consumers_and_unavailable_inspection(self):
        from subprocess import CompletedProcess

        for response, reason in (
            (
                CompletedProcess(
                    [], 0, os.fsencode(str(self.app) + "/Contents/MacOS/Branespace\n")
                ),
                "app_in_use",
            ),
            (CompletedProcess([], 1, b""), "replacement_unverified"),
        ):
            with (
                patch.object(bundles.subprocess, "run", return_value=response),
                self.assertRaisesRegex(DesktopServiceError, reason),
            ):
                bundles.require_unused(self.app)

    @unittest.skipUnless(sys.platform == "darwin", "native macOS bundle operations")
    def test_native_copy_retains_quarantine_and_exchange_preserves_both_bundles(self):
        target = self.root / "Staged.app"

        def attribute(path, name, value=None):
            arguments = (
                ["/usr/bin/xattr", "-w", name, value, str(path)]
                if value is not None
                else [
                    "/usr/bin/xattr",
                    "-p",
                    name,
                    str(path),
                ]
            )
            return subprocess.run(arguments, capture_output=True, check=True, timeout=10).stdout

        attribute(self.app, "com.apple.quarantine", "0081;00000000;BranespaceTest;")
        attribute(self.file, "com.branespace.rehearsal", "retained metadata")
        original = bundles.fingerprint(self.app)
        bundles.copy(self.app, target, user_home=self.root)
        self.assertEqual(bundles.fingerprint(target, flush=True), original)
        # macOS may normalize the sending-agent field for this synthetic marker;
        # the quarantine flags and timestamp must survive the native copy.
        self.assertEqual(
            attribute(target, "com.apple.quarantine").split(b";")[:2],
            attribute(self.app, "com.apple.quarantine").split(b";")[:2],
        )
        self.assertEqual(
            attribute(target / "binary", "com.branespace.rehearsal").strip(), b"retained metadata"
        )
        (target / "binary").write_bytes(b"new release")
        candidate = bundles.fingerprint(target)
        bundles.swap(self.app, target)
        self.assertEqual(bundles.fingerprint(self.app), candidate)
        self.assertEqual(bundles.fingerprint(target), original)


if __name__ == "__main__":
    unittest.main()
