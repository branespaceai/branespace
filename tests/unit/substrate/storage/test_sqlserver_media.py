"""Native shared-media custody; no database, service, or permission repair."""

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.native_files.sqlserver import SQLServerMediaLocation, shared_media
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


@unittest.skipUnless(os.name == "posix", "POSIX native shared-media custody")
class SQLServerSharedMediaTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.directory = self.root / "shared"
        self.directory.mkdir(mode=0o770)
        self.directory.chmod(0o2770)
        self.location = SQLServerMediaLocation(
            self.directory, "/sql-backup", str(os.getuid()), str(os.getgid())
        )

    def test_native_peer_can_fill_large_media_and_success_removes_only_that_file(self):
        retained = self.directory / "unrelated.txt"
        retained.write_bytes(b"retained")
        with shared_media(self.location) as shared:
            with shared.create() as media:
                path = self.directory / media.name
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o660)
                self.assertEqual(path.stat().st_gid, os.getgid())
                self.assertFalse(os.get_inheritable(media.stream.fileno()))
                self.assertEqual(media.server_path, "/sql-backup/" + media.name)
                media.prepare_server_write()
                chunk = bytes(range(256)) * 4096
                with path.open("r+b", buffering=0) as peer:
                    for _ in range(9):
                        peer.write(chunk)
                    peer.flush()
                    os.fsync(peer.fileno())
                media.seal()
                for _ in range(9):
                    self.assertEqual(media.stream.read(len(chunk)), chunk)
                self.assertEqual(media.stream.read(1), b"")
                media.remove()
                self.assertFalse(path.exists())
            self.assertEqual(retained.read_bytes(), b"retained")
        with self.assertRaises(CoreStorageUnavailable):
            shared.require_held()

    def test_failure_retains_exact_partial_media(self):
        with (
            self.assertRaisesRegex(RuntimeError, "interrupted"),
            shared_media(self.location) as shared,
            shared.create() as media,
        ):
            path = self.directory / media.name
            media.stream.write(b"partial native output")
            raise RuntimeError("interrupted")
        self.assertEqual(path.read_bytes(), b"partial native output")
        self.assertTrue(media.stream.closed)

    def test_unconfigured_or_broad_directory_is_refused_without_repair(self):
        with self.assertRaises(CoreStorageUnavailable), shared_media(None):
            self.fail("Missing shared-directory admission accepted")
        self.directory.chmod(0o2775)
        before = stat.S_IMODE(self.directory.stat().st_mode)
        with self.assertRaises(CoreStorageUnavailable), shared_media(self.location):
            self.fail("World-readable media directory accepted")
        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), before)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_symlink_and_changed_ancestor_never_redirect_media(self):
        link = self.root / "link"
        link.symlink_to(self.directory, target_is_directory=True)
        with (
            self.assertRaises(CoreStorageUnavailable),
            shared_media(replace(self.location, local_directory=link)),
        ):
            self.fail("Symbolic shared-directory mapping accepted")
        with (
            self.assertRaises(CoreStorageUnavailable),
            shared_media(self.location) as shared,
            shared.create() as media,
        ):
            media.stream.write(b"original")
            moved = self.root / "retained"
            self.directory.rename(moved)
            self.directory.mkdir(mode=0o770)
            self.directory.chmod(0o2770)
            media.require_held()
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual((moved / media.name).read_bytes(), b"original")

    def test_hardlink_and_changed_bytes_cannot_be_sealed_or_removed(self):
        with shared_media(self.location) as shared, shared.create() as media:
            path = self.directory / media.name
            media.stream.write(b"original")
            link = self.directory / "alias.bak"
            os.link(path, link)
            with self.assertRaises(CoreStorageUnavailable):
                media.seal()
            link.unlink()
            media.seal()
            with path.open("r+b", buffering=0) as peer:
                peer.write(b"modified")
            with self.assertRaises(CoreStorageUnavailable):
                media.require_held()
            with self.assertRaises(CoreStorageUnavailable):
                media.remove()
            self.assertTrue(path.exists())

    def test_file_replacement_is_retained_and_never_deleted_as_original(self):
        with shared_media(self.location) as shared, shared.create() as media:
            path = self.directory / media.name
            media.stream.write(b"original")
            media.seal()
            original = self.directory / "original.bak"
            path.rename(original)
            path.write_bytes(b"replacement")
            path.chmod(0o660)
            with self.assertRaises(CoreStorageUnavailable):
                media.remove()
            self.assertEqual(original.read_bytes(), b"original")
            self.assertEqual(path.read_bytes(), b"replacement")

    def test_server_mapping_is_absolute_and_filename_is_adapter_owned(self):
        for directory in ("relative", "/sql/../backup", "C:relative", "C:\\sql\\..\\backup"):
            with self.subTest(directory=directory), self.assertRaises(CoreStorageUnavailable):
                replace(self.location, server_directory=directory)
        for name in ("../other.bak", "x.bak", "0" * 32 + ".zip"):
            with self.subTest(name=name), self.assertRaises(CoreStorageUnavailable):
                self.location.server_file(name)
        windows = replace(self.location, server_directory="C:\\SqlBackup")
        self.assertEqual(
            windows.server_file("1" * 32 + ".bak"), "C:\\SqlBackup\\" + "1" * 32 + ".bak"
        )

    @unittest.skipUnless(sys.platform == "darwin", "Native macOS ACL admission")
    def test_acl_grant_cannot_override_the_configured_private_group(self):
        subprocess.run(
            [
                "/bin/chmod",
                "+a",
                "everyone allow list,readattr,readextattr,readsecurity",
                str(self.directory),
            ],
            check=True,
            capture_output=True,
            timeout=5,
        )
        with self.assertRaises(CoreStorageUnavailable), shared_media(self.location):
            self.fail("Extended ACL widened shared-media access")
        self.assertEqual(list(self.directory.iterdir()), [])
