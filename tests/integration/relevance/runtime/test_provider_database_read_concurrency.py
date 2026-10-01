"""Relevance reads coexist with private projection writes without doing recovery."""

import hashlib
import sqlite3
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import Mock

from branespace.data_layer.sqlite.extensions.plugins.migrations import plugin_database_path
from branespace.data_layer.sqlite.relevance.projections.provider_database import (
    RelevanceProviderDatabaseMode as Mode,
)
from branespace.data_layer.sqlite.relevance.projections.provider_database import (
    RelevanceProviderDatabaseSessionOutcome as Outcome,
)
from branespace.data_layer.sqlite.relevance.projections.provider_database import (
    RelevanceProviderDatabaseUnavailable,
    SQLiteRelevanceProviderDatabaseController,
    seal_existing_relevance_provider_database,
)
from tests.integration.relevance.runtime import test_provider_database as fixture


class RelevanceReadConcurrencyTests(unittest.TestCase):
    setUp = fixture.RelevanceProviderDatabaseTests.setUp
    _operation = fixture.RelevanceProviderDatabaseTests._operation
    _controller = fixture.RelevanceProviderDatabaseTests._controller

    @contextmanager
    def _writer(self):
        binding = seal_existing_relevance_provider_database(
            app_home=self.home, binding=self._operation(Mode.MAINTENANCE)
        )
        entered = threading.Event()
        release = threading.Event()
        errors = []

        def write():
            try:
                controller = SQLiteRelevanceProviderDatabaseController(binding=binding)

                def hold(database):
                    database.execute(
                        "INSERT INTO relevance_documents (document_id, body) VALUES (?, ?)",
                        ("uncommitted", "pending"),
                    )
                    entered.set()
                    if not release.wait(4):
                        raise AssertionError("reader did not release test writer")

                controller.with_transaction(hold)
                self.assertEqual(
                    controller.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_COMMITTED
                )
            except BaseException as error:
                errors.append(error)
                entered.set()

        thread = threading.Thread(target=write)
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertEqual(errors, [])
            path = plugin_database_path(self.home, plugin_id=fixture._PLUGIN_ID)
            self.assertTrue(path.with_name(path.name + "-journal").exists())
            yield
        finally:
            release.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])

    def _read(self, controller):
        return controller.with_transaction(
            lambda database: database.fetch_one(
                "SELECT count(document_id) FROM relevance_documents"
            )
        )

    def test_sealing_and_opening_reads_during_write_preserves_committed_snapshot(self):
        with self._writer():
            reader = self._controller(Mode.READ)
            self.assertEqual(self._read(reader), (0,))
        self.assertEqual(self._read(reader), (1,))
        self.assertEqual(
            [item.outcome for item in reader.freeze_and_revoke().sessions],
            [Outcome.KNOWN_READ, Outcome.KNOWN_READ],
        )

    def test_already_prepared_read_can_start_while_writer_holds_journal(self):
        reader = self._controller(Mode.READ)
        with self._writer():
            self.assertEqual(self._read(reader), (0,))
        self.assertEqual(self._read(reader), (1,))

    def test_writer_starts_after_read_callback_before_result_release(self):
        reader = self._controller(Mode.READ)
        writer = None

        def read(database):
            nonlocal writer
            result = database.fetch_one("SELECT count(document_id) FROM relevance_documents")
            writer = self._writer()
            writer.__enter__()
            return result

        try:
            self.assertEqual(reader.with_transaction(read), (0,))
        finally:
            if writer is not None:
                writer.__exit__(None, None, None)
        self.assertEqual(self._read(reader), (1,))

    def test_sixteen_readers_share_snapshot_during_background_write(self):
        barrier = threading.Barrier(16)

        def read(_index):
            reader = self._controller(Mode.READ)

            def held_read(database):
                result = database.fetch_one("SELECT count(document_id) FROM relevance_documents")
                barrier.wait(2)
                return result

            result = reader.with_transaction(held_read)
            return result, reader.freeze_and_revoke().sessions[0].outcome

        with self._writer(), ThreadPoolExecutor(max_workers=16) as pool:
            results = list(pool.map(read, range(16)))
        self.assertEqual(results, [((0,), Outcome.KNOWN_READ)] * 16)
        self.assertEqual(self._read(self._controller(Mode.READ)), (1,))

    def test_read_never_recovers_hot_journal_left_by_crashed_process(self):
        writer = self._controller(Mode.MAINTENANCE)
        writer.with_transaction(
            lambda database: database.execute_many(
                "INSERT INTO relevance_documents (document_id, body) VALUES (?, ?)",
                tuple((str(index), "a" * 8192) for index in range(64)),
            )
        )
        writer.freeze_and_revoke()
        reader = self._controller(Mode.READ)
        path = plugin_database_path(self.home, plugin_id=fixture._PLUGIN_ID)
        # Spill modified pages to disk, then terminate without rollback/close.
        # No live home or provider is involved in this crash fixture.
        subprocess.run(
            [
                sys.executable,
                "-c",
                "\n".join(
                    (
                        "import os, sqlite3, sys",
                        "connection = sqlite3.connect(sys.argv[1], isolation_level=None)",
                        "connection.execute('PRAGMA cache_size = 5')",
                        "connection.execute('PRAGMA synchronous = FULL')",
                        "connection.execute('BEGIN IMMEDIATE')",
                        "connection.execute('UPDATE relevance_documents SET body = ?', ('b' * 8192,))",
                        "os._exit(0)",
                    )
                ),
                str(path),
            ],
            check=True,
            timeout=5,
            capture_output=True,
        )
        journal = path.with_name(path.name + "-journal")
        self.assertNotEqual(journal.read_bytes()[:8], b"\0" * 8)
        before = (hashlib.sha256(path.read_bytes()).digest(), journal.read_bytes())
        for action in (
            lambda: self._controller(Mode.READ),
            lambda: self._read(reader),
        ):
            with (
                self.subTest(action=action),
                self.assertRaises(RelevanceProviderDatabaseUnavailable) as rejected,
            ):
                action()
            error = rejected.exception
            codes = []
            while error is not None:
                codes.append(getattr(error, "sqlite_errorcode", None))
                error = error.__context__
            self.assertIn(sqlite3.SQLITE_READONLY_ROLLBACK, codes)
            self.assertEqual(
                (hashlib.sha256(path.read_bytes()).digest(), journal.read_bytes()), before
            )
        self.assertEqual(reader.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_ROLLED_BACK)

    def test_read_authority_and_write_denial_still_apply_during_background_write(self):
        callback = Mock()
        revoked = self._controller(Mode.READ, revalidate=Mock(side_effect=RuntimeError))
        with self._writer():
            with self.assertRaises(RelevanceProviderDatabaseUnavailable):
                revoked.with_transaction(callback)
            callback.assert_not_called()
            reader = self._controller(Mode.READ)
            with self.assertRaises(RelevanceProviderDatabaseUnavailable):
                reader.with_transaction(
                    lambda database: database.execute("DELETE FROM relevance_documents")
                )
        self.assertEqual(self._read(self._controller(Mode.READ)), (1,))
