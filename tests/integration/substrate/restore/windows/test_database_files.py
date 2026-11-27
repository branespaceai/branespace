"""Real SQLite I/O and private database custody on native Windows."""

import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.windows.custody import create_private_directory
from branespace.data_layer.common.native_files.windows import private_database_file
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


@unittest.skipUnless(os.name == "nt", "Native Windows database-file custody")
class WindowsDatabaseFileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "private"
        create_private_directory(self.root)

    def _database(self, name="core.db"):
        path = self.root / name
        with private_database_file(path, create=True), closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE fixture (value TEXT NOT NULL)")
            db.execute("INSERT INTO fixture VALUES ('captured')")
            db.commit()
        return path

    def test_native_backup_then_replacement_preserves_sqlite_locking(self):
        source = self._database()
        archive = self.root / "archive.db"
        with (
            closing(sqlite3.connect(source)) as current,
            private_database_file(archive, create=True) as (_, check),
            closing(sqlite3.connect(archive)) as target,
        ):
            current.backup(target, pages=1, progress=lambda *_: check())
        with closing(sqlite3.connect(source)) as db:
            db.execute("UPDATE fixture SET value = 'later'")
            db.commit()
        with (
            private_database_file(source, writable=True) as (_, check_target),
            closing(sqlite3.connect(source, isolation_level=None)) as target,
            private_database_file(archive) as (descriptor, check_archive),
            closing(sqlite3.connect(archive.as_uri() + "?mode=ro", uri=True)) as backup,
        ):
            self.assertFalse(os.get_inheritable(descriptor))
            self.assertTrue(os.read(descriptor, 16).startswith(b"SQLite format 3"))
            target.execute("PRAGMA locking_mode=EXCLUSIVE")
            target.execute("BEGIN EXCLUSIVE")
            target.execute("COMMIT")
            writer = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    (
                        "import sqlite3,sys; c=sqlite3.connect(sys.argv[1],timeout=0); "
                        "c.execute(\"UPDATE fixture SET value='competing'\"); c.commit()"
                    ),
                    str(source),
                ],
                capture_output=True,
                timeout=10,
            )
            self.assertNotEqual(writer.returncode, 0)
            self.assertIn(b"database is locked", writer.stderr)
            backup.backup(target, pages=1, progress=lambda *_: (check_target(), check_archive()))
            self.assertEqual(target.execute("SELECT value FROM fixture").fetchone(), ("captured",))
            with self.assertRaises(OSError):
                archive.write_bytes(b"changed")
            with self.assertRaises(OSError):
                source.rename(self.root / "moved.db")
        with self.assertRaises(CoreStorageUnavailable):
            check_target()
        with self.assertRaises(CoreStorageUnavailable):
            check_archive()
        with closing(sqlite3.connect(source)) as db:
            self.assertEqual(db.execute("SELECT value FROM fixture").fetchone(), ("captured",))
            db.execute("UPDATE fixture SET value = 'usable after restoration'")
            db.commit()

    def test_creation_is_exclusive_and_incomplete_bytes_remain_inspectable(self):
        path = self._database()
        before = path.read_bytes()
        with self.assertRaises(CoreStorageUnavailable), private_database_file(path, create=True):
            self.fail("Existing database was adopted")
        self.assertEqual(path.read_bytes(), before)
        incomplete = self.root / "incomplete.db"
        with (
            self.assertRaisesRegex(RuntimeError, "interrupted"),
            private_database_file(incomplete, create=True) as (descriptor, _),
        ):
            os.write(descriptor, b"partial")
            raise RuntimeError("interrupted")
        with private_database_file(incomplete) as (descriptor, _):
            self.assertEqual(os.read(descriptor, 64), b"partial")

    def test_nonprivate_linked_and_named_stream_files_are_rejected(self):
        ordinary = self.root / "ordinary.db"
        with closing(sqlite3.connect(ordinary)) as db:
            db.execute("CREATE TABLE fixture (value TEXT)")
        with self.assertRaises(CoreStorageUnavailable), private_database_file(ordinary):
            self.fail("Token-default file permissions were adopted")
        path = self._database()
        linked = self.root / "linked.db"
        os.link(path, linked)
        for candidate in (path, linked):
            with self.assertRaises(CoreStorageUnavailable), private_database_file(candidate):
                self.fail("Hard-linked database was admitted")
        linked.unlink()
        with open(str(path) + ":unexpected", "wb") as stream:
            stream.write(b"untracked")
        with self.assertRaises(CoreStorageUnavailable), private_database_file(path):
            self.fail("Alternate data stream was admitted")


if __name__ == "__main__":
    unittest.main()
