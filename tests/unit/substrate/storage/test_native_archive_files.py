"""Real archive file I/O through each server adapter; no database connection."""

import hashlib
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

_ADAPTERS = (
    ("postgresql.database.native_tools", "psycopg"),
    ("mysql.runtime.archive", "pymysql"),
    ("oracle.runtime.archive", "oracledb"),
    ("sqlserver.runtime.archive", "pyodbc"),
)


class NativeArchiveFileTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temporary).resolve() / "private"
        if os.name == "nt":
            from branespace.bootstrap.windows.custody import create_private_directory

            create_private_directory(self.root)
        else:
            self.root.mkdir(mode=0o700)

    def adapters(self):
        adapters = []
        for module, driver in _ADAPTERS:
            if importlib.util.find_spec(driver) is None:
                self.skipTest(f"Requires optional {driver} driver for adapter import")
            adapter = importlib.import_module("branespace.data_layer." + module)
            adapters.append((adapter._archive, self.root / (module.split(".")[0] + ".archive")))
        return adapters

    def test_native_clients_preserve_only_required_environment(self):
        from branespace.data_layer.mysql.runtime.archive import MySQLTools
        from branespace.data_layer.postgresql.database.native_tools import PostgreSQLTools

        executable = Path(sys.executable)
        clients = (
            (MySQLTools(executable, executable), "mysql"),
            (PostgreSQLTools(executable, executable), "pg_dump"),
        )
        script = (
            "import json,os; print(json.dumps(dict("
            "ambient_absent='BRANESPACE_SYNTHETIC_AMBIENT' not in os.environ, "
            "root_present=os.name!='nt' or bool(os.environ.get('SYSTEMROOT')))))"
        )
        with patch.dict(
            os.environ, {"BRANESPACE_SYNTHETIC_AMBIENT": "must-not-reach-native-child"}
        ):
            for client, kind in clients:
                result = client._run(kind, ["-B", "-c", script], deadline=time.monotonic() + 10)
                self.assertEqual(json.loads(result), dict(ambient_absent=True, root_present=True))

    def test_native_child_and_parent_share_binary_offset_without_size_cap(self):
        header = b"archive header\x00\r\n"
        piece = bytes(range(256)) * 256
        expected = hashlib.sha256(header)
        for _ in range(129):
            expected.update(piece)
        for archive, path in self.adapters():
            with archive(path, create=True) as stream:
                self.assertFalse(os.get_inheritable(stream.fileno()))
                stream.write(header)
                subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-c",
                        "import sys; block=bytes(range(256))*256; "
                        "[sys.stdout.buffer.write(block) for _ in range(129)]; "
                        "sys.stdout.buffer.flush()",
                    ],
                    stdout=stream,
                    stderr=subprocess.PIPE,
                    check=True,
                    timeout=15,
                )
                self.assertEqual(stream.tell(), len(header) + len(piece) * 129)
            self.assertTrue(stream.closed)
            with archive(path) as source:
                # A native consumer must start exactly after the parent read.
                self.assertEqual(source.read(len(header)), header)
                native = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-c",
                        "import sys; print(len(sys.stdin.buffer.read()))",
                    ],
                    stdin=source,
                    capture_output=True,
                    check=True,
                    timeout=15,
                )
                self.assertEqual(int(native.stdout), len(piece) * 129)
                source.seek(0)
                actual = hashlib.sha256()
                while chunk := source.read(65536):
                    actual.update(chunk)
                self.assertEqual(actual.digest(), expected.digest())

    def test_creation_never_replaces_existing_or_discards_incomplete_bytes(self):
        for archive, path in self.adapters():
            with (
                self.assertRaisesRegex(RuntimeError, "interrupted"),
                archive(path, create=True) as out,
            ):
                out.write(b"partial archive")
                raise RuntimeError("interrupted")
            self.assertTrue(out.closed)
            with self.assertRaises(CoreStorageUnavailable), archive(path, create=True):
                self.fail("Existing archive was replaced")
            with archive(path) as source:
                self.assertEqual(source.read(), b"partial archive")
                with self.assertRaises(OSError):
                    source.write(b"not writable")

    def test_hardlinks_and_nonprivate_files_are_rejected_without_modification(self):
        for archive, path in self.adapters():
            with archive(path, create=True) as out:
                out.write(b"retained")
            alias = path.with_suffix(".alias")
            os.link(path, alias)
            with self.assertRaises(CoreStorageUnavailable), archive(path):
                self.fail("Hard-linked archive admitted")
            alias.unlink()
            if os.name == "nt":
                subprocess.run(
                    ["icacls.exe", str(path), "/grant", "*S-1-1-0:(R)"],
                    capture_output=True,
                    check=True,
                    timeout=10,
                )
            else:
                path.chmod(0o644)
            with self.assertRaises(CoreStorageUnavailable), archive(path):
                self.fail("Nonprivate archive adopted")
            self.assertEqual(path.read_bytes(), b"retained")

    @unittest.skipUnless(os.name == "nt", "Windows sharing and alternate streams")
    def test_read_custody_prevents_replacement_and_rejects_alternate_streams(self):
        for archive, path in self.adapters():
            with archive(path, create=True) as out:
                out.write(b"retained")
            with archive(path):
                with self.assertRaises(OSError):
                    path.write_bytes(b"changed")
                with self.assertRaises(OSError):
                    path.unlink()
                with self.assertRaises(OSError):
                    path.parent.rename(path.parent.with_name("moved"))
            with open(str(path) + ":unexpected", "wb") as hidden:
                hidden.write(b"untracked")
            with self.assertRaises(CoreStorageUnavailable), archive(path):
                self.fail("Alternate stream admitted")

    @unittest.skipUnless(os.name == "posix", "POSIX symbolic links")
    def test_symlink_is_not_followed(self):
        for archive, path in self.adapters():
            with archive(path, create=True) as out:
                out.write(b"retained")
            alias = path.with_suffix(".alias")
            alias.symlink_to(path)
            with self.assertRaises(CoreStorageUnavailable), archive(alias):
                self.fail("Symbolic link admitted")
            self.assertEqual(path.read_bytes(), b"retained")
