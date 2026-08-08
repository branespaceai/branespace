from __future__ import annotations

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_existing_database,
)


class DatabaseCrashRecoveryTests(unittest.TestCase):
    def test_real_sqlite_full_rolls_back_without_corrupting_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            database_path = Path(tmpdir) / "full.sqlite3"
            with closing(connect_database(database_path)) as connection:
                connection.execute(
                    "CREATE TABLE records (id INTEGER PRIMARY KEY, payload BLOB NOT NULL)"
                )
                initial_pages = int(connection.execute("PRAGMA page_count").fetchone()[0])
                accepted_limit = int(
                    connection.execute(f"PRAGMA max_page_count = {initial_pages + 1}").fetchone()[0]
                )
                self.assertEqual(accepted_limit, initial_pages + 1)

                connection.execute("BEGIN IMMEDIATE")
                try:
                    with self.assertRaisesRegex(
                        sqlite3.OperationalError,
                        "database or disk is full",
                    ):
                        connection.execute(
                            "INSERT INTO records (payload) VALUES (zeroblob(1048576))"
                        )
                finally:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")

            with closing(connect_existing_database(database_path)) as connection:
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM records").fetchone()[0],
                    0,
                )
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_abrupt_exit_during_immediate_transaction_recovers_hot_journal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            database_path = Path(tmpdir) / "crash.sqlite3"
            with closing(connect_database(database_path)) as connection:
                connection.execute(
                    "CREATE TABLE records (id INTEGER PRIMARY KEY, payload BLOB NOT NULL)"
                )
                connection.execute(
                    "INSERT INTO records (id, payload) VALUES (1, ?)",
                    (b"committed-before-crash",),
                )

            crashing_writer = "\n".join(
                (
                    "import os, sqlite3, sys",
                    "database_path = sys.argv[1]",
                    "connection = sqlite3.connect(database_path, isolation_level=None)",
                    "connection.execute('PRAGMA journal_mode = DELETE')",
                    "connection.execute('PRAGMA synchronous = FULL')",
                    "connection.execute('BEGIN IMMEDIATE')",
                    'connection.execute("UPDATE records SET payload = zeroblob(8388608) WHERE id = 1")',
                    "journal_path = database_path + '-journal'",
                    "if not os.path.isfile(journal_path): raise RuntimeError('rollback journal missing')",
                    "os.write(1, b'journal-ready\\n')",
                    "os._exit(91)",
                )
            )
            result = subprocess.run(
                [sys.executable, "-c", crashing_writer, str(database_path)],
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 91, result.stderr)
            self.assertEqual(result.stdout, "journal-ready\n")
            self.assertTrue(Path(f"{database_path}-journal").is_file())

            with closing(connect_existing_database(database_path)) as connection:
                payload = connection.execute("SELECT payload FROM records WHERE id = 1").fetchone()[
                    0
                ]
                self.assertEqual(bytes(payload), b"committed-before-crash")
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

            self.assertFalse(Path(f"{database_path}-journal").exists())


if __name__ == "__main__":
    unittest.main()
