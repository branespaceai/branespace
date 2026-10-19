"""Native ZIP streaming custody; does not claim whole Windows database recovery."""

import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.storage.backup_archive import create_archive_directory
from branespace.app.runtime.storage.backup_objects import _zip_archive, private_archive_directory
from branespace.bootstrap.windows.custody import ensure_private_home
from branespace.bootstrap.windows.streams import private_binary_file
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


@unittest.skipUnless(os.name == "nt", "requires native Windows NTFS custody")
class WindowsArchiveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "archive"
        ensure_private_home(self.root, ())

    def test_new_archive_is_private_and_existing_or_nested_directories_are_not_adopted(self):
        home, anchor = self.root.parent / "home", self.root.parent / "anchor"
        destination = self.root.parent / "new-backup"
        create_archive_directory(destination, home, anchor)
        with private_archive_directory(destination) as directory:
            directory.require()
        marker = destination / "keep"
        marker.write_bytes(b"existing archive")
        with self.assertRaisesRegex(CoreStorageUnavailable, "new archive"):
            create_archive_directory(destination, home, anchor)
        self.assertEqual(marker.read_bytes(), b"existing archive")
        for base in (home, anchor):
            ensure_private_home(base, ())
            with self.assertRaises(CoreStorageUnavailable):
                create_archive_directory(base / "inside", home, anchor)
            self.assertFalse((base / "inside").exists())
        missing = self.root.parent / "missing"
        with self.assertRaises(FileNotFoundError):
            create_archive_directory(missing / "backup", home, anchor)
        self.assertFalse(missing.exists())

    def test_zip_streams_large_member_and_read_custody_denies_writes(self):
        piece = bytes(range(256)) * 4096
        expected = hashlib.sha256()
        with private_archive_directory(self.root) as directory:
            with _zip_archive(directory, create=True) as archive:
                with archive.open("physical-video.bin", "w", force_zip64=True) as output:
                    for _ in range(9):
                        output.write(piece)
                        expected.update(piece)
                with self.assertRaises(OSError):
                    (self.root / "objects.zip").write_bytes(b"replace")
            with _zip_archive(directory) as archive:
                actual, size = hashlib.sha256(), 0
                with archive.open("physical-video.bin") as source:
                    while block := source.read(65536):
                        actual.update(block)
                        size += len(block)
                self.assertEqual(size, len(piece) * 9)
                self.assertEqual(actual.digest(), expected.digest())
                with self.assertRaises(OSError):
                    (self.root / "objects.zip").unlink()
                with self.assertRaises(OSError):
                    (self.root / "objects.zip").write_bytes(b"replace")
            with self.assertRaises(FileExistsError), _zip_archive(directory, create=True):
                self.fail("Existing archive was replaced.")
            with _zip_archive(directory) as archive:
                self.assertEqual(archive.namelist(), ["physical-video.bin"])
        with self.assertRaises(CoreStorageUnavailable), _zip_archive(directory):
            self.fail("Expired directory custody was reused.")

    def test_failed_creation_removes_only_its_incomplete_file(self):
        marker = self.root / "keep"
        marker.write_bytes(b"existing")
        with private_archive_directory(self.root) as directory:
            with (
                self.assertRaisesRegex(RuntimeError, "injected"),
                _zip_archive(directory, create=True) as archive,
            ):
                archive.writestr("partial", b"partial bytes")
                raise RuntimeError("injected")
            self.assertFalse((self.root / "objects.zip").exists())
            self.assertEqual(marker.read_bytes(), b"existing")
            with _zip_archive(directory, create=True) as archive:
                archive.writestr("complete", b"done")

    def test_corrupt_linked_and_alternate_stream_archives_fail_closed(self):
        target = self.root / "objects.zip"
        with private_archive_directory(self.root) as directory:
            with private_binary_file(directory, "objects.zip", create=True) as stream:
                stream.write(b"not a ZIP")
            with self.assertRaisesRegex(CoreStorageUnavailable, "corrupt"), _zip_archive(directory):
                self.fail("Invalid ZIP was admitted.")
        self.assertEqual(target.read_bytes(), b"not a ZIP")
        target.unlink()
        with (
            private_archive_directory(self.root) as directory,
            _zip_archive(directory, create=True) as archive,
        ):
            archive.writestr("complete", b"done")
        alias = self.root / "alias"
        os.link(target, alias)
        with (
            self.assertRaises(CoreStorageUnavailable),
            private_archive_directory(self.root) as directory,
            _zip_archive(directory),
        ):
            self.fail("Hard-linked ZIP was admitted.")
        alias.unlink()
        Path(str(target) + ":hidden").write_bytes(b"not admitted")
        with (
            self.assertRaises(CoreStorageUnavailable),
            private_archive_directory(self.root) as directory,
            _zip_archive(directory),
        ):
            self.fail("Alternate stream was admitted.")

    def test_nonprivate_archive_is_rejected_without_repair(self):
        with (
            private_archive_directory(self.root) as directory,
            _zip_archive(directory, create=True),
        ):
            pass
        target = self.root / "objects.zip"
        result = subprocess.run(
            ["icacls.exe", str(target), "/grant", "*S-1-1-0:(R)"],
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0)
        before = target.read_bytes()
        with (
            self.assertRaises(CoreStorageUnavailable),
            private_archive_directory(self.root) as directory,
            _zip_archive(directory),
        ):
            self.fail("Nonprivate ZIP was admitted.")
        self.assertEqual(target.read_bytes(), before)
