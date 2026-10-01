"""Memory reads share DELETE-mode snapshots without recovering crashed writes."""

import hashlib
import sqlite3
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from unittest.mock import Mock

from branespace.data_layer.sqlite.extensions.plugins.migrations import plugin_database_path
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MEMORY_PROVIDER_DATABASE_FAULT_AFTER_READ_END,
    MEMORY_PROVIDER_DATABASE_FAULT_AFTER_WORK,
    MemoryProviderDatabaseUnavailable,
    SQLiteMemoryProviderDatabaseController,
    seal_existing_memory_active_generation_pin_database,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MemoryProviderDatabaseSessionOutcome as Outcome,
)
from branespace.kernel.domain.memory.memory_operations import MemoryProviderDatabaseMode as Mode
from tests.integration.memory.active_generation import (
    test_memory_active_generation_pin_database_sqlite as pin_fixture,
)
from tests.integration.memory.provider_database import (
    test_memory_provider_database_sqlite as fixture,
)


class MemoryReadConcurrencyTests(unittest.TestCase):
    setUp = fixture.MemoryProviderDatabaseSQLiteTests.setUp
    _create_database = fixture.MemoryProviderDatabaseSQLiteTests._create_database
    _binding = fixture.MemoryProviderDatabaseSQLiteTests._binding
    _sealed = fixture.MemoryProviderDatabaseSQLiteTests._sealed
    _controller = fixture.MemoryProviderDatabaseSQLiteTests._controller
    _pin_binding = pin_fixture.MemoryActiveGenerationPinDatabaseSQLiteTests._pin_binding
    assertSanitized = fixture.MemoryProviderDatabaseSQLiteTests.assertSanitized

    @contextmanager
    def _writer(self):
        binding = self._sealed(Mode.WRITE)
        entered = threading.Event()
        release = threading.Event()
        errors = []

        def write():
            try:
                controller = SQLiteMemoryProviderDatabaseController(binding=binding)

                def hold(database):
                    database.execute(
                        "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                        ("uncommitted", "pending"),
                    )
                    entered.set()
                    if not release.wait(4):
                        raise AssertionError("reader did not release fixture writer")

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
            lambda database: database.fetch_one("SELECT count(item_id) FROM memory_items")
        )

    def test_sealing_and_opening_read_during_write_preserves_committed_snapshot(self):
        self._create_database()
        with self._writer():
            reader = self._controller(Mode.READ)
            self.assertEqual(self._read(reader), (0,))
        self.assertEqual(self._read(reader), (1,))
        self.assertEqual(
            [item.outcome for item in reader.freeze_and_revoke().sessions],
            [Outcome.KNOWN_READ, Outcome.KNOWN_READ],
        )

    def test_prepared_read_can_start_while_writer_holds_journal(self):
        self._create_database()
        reader = self._controller(Mode.READ)
        with self._writer():
            self.assertEqual(self._read(reader), (0,))
        self.assertEqual(self._read(reader), (1,))

    def _assert_writer_starts_at(self, stage):
        self._create_database()
        writer = None

        def start_writer(point):
            nonlocal writer
            if point == stage:
                writer = self._writer()
                writer.__enter__()

        reader = self._controller(Mode.READ, fault_hook=start_writer)
        try:
            self.assertEqual(self._read(reader), (0,))
        finally:
            if writer is not None:
                writer.__exit__(None, None, None)
        self.assertEqual(reader.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_READ)
        self.assertEqual(self._read(self._controller(Mode.READ)), (1,))

    def test_writer_can_start_after_read_callback_before_result_release(self):
        self._assert_writer_starts_at(MEMORY_PROVIDER_DATABASE_FAULT_AFTER_WORK)

    def test_writer_can_start_after_read_rollback_before_result_release(self):
        self._assert_writer_starts_at(MEMORY_PROVIDER_DATABASE_FAULT_AFTER_READ_END)

    def test_three_readers_share_committed_snapshot_during_write(self):
        self._create_database()
        barrier = threading.Barrier(3)

        def read(_index):
            reader = self._controller(Mode.READ)

            def held_read(database):
                result = database.fetch_one("SELECT count(item_id) FROM memory_items")
                barrier.wait(2)
                return result

            result = reader.with_transaction(held_read)
            return result, reader.freeze_and_revoke().sessions[0].outcome

        with self._writer(), ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(read, range(3)))
        self.assertEqual(results, [((0,), Outcome.KNOWN_READ)] * 3)
        self.assertEqual(self._read(self._controller(Mode.READ)), (1,))

    def test_active_generation_pin_reader_can_seal_during_write(self):
        self._create_database()
        with self._writer():
            binding = seal_existing_memory_active_generation_pin_database(
                app_home=self.home, binding=self._pin_binding()
            )
            reader = SQLiteMemoryProviderDatabaseController(binding=binding)
            self.assertIs(reader.mode, Mode.READ)
            self.assertEqual(self._read(reader), (0,))
        self.assertEqual(self._read(reader), (1,))

    def test_new_write_and_maintenance_admission_remain_strict(self):
        self._create_database()
        prepared = {mode: self._sealed(mode) for mode in (Mode.WRITE, Mode.MAINTENANCE)}
        with self._writer():
            for mode, binding in prepared.items():
                with self.subTest(mode=mode):
                    with self.assertRaises(MemoryProviderDatabaseUnavailable):
                        self._sealed(mode)
                    with self.assertRaises(MemoryProviderDatabaseUnavailable):
                        SQLiteMemoryProviderDatabaseController(binding=binding)
        self.assertEqual(self._read(self._controller(Mode.READ)), (1,))

    def test_read_authority_and_write_denial_apply_during_live_writer(self):
        self._create_database()
        callback = Mock()
        revoked = self._controller(Mode.READ, revalidate=Mock(side_effect=RuntimeError))
        with self._writer():
            with self.assertRaises(MemoryProviderDatabaseUnavailable):
                revoked.with_transaction(callback)
            callback.assert_not_called()
            reader = self._controller(Mode.READ)
            with self.assertRaises(MemoryProviderDatabaseUnavailable):
                reader.with_transaction(
                    lambda database: database.execute("DELETE FROM memory_items")
                )
        self.assertEqual(self._read(self._controller(Mode.READ)), (1,))

    def test_crashed_writer_hot_journal_is_never_recovered_by_read_or_pin(self):
        self._create_database()
        writer = self._controller(Mode.MAINTENANCE)
        writer.with_transaction(
            lambda database: database.execute_many(
                "INSERT INTO memory_items (item_id, body) VALUES (?, ?)",
                tuple((str(index), "a" * 8192) for index in range(64)),
            )
        )
        writer.freeze_and_revoke()
        reader = self._controller(Mode.READ)
        callback = Mock()
        path = plugin_database_path(self.home, plugin_id=fixture._PLUGIN_ID)
        # Spill dirty pages, then terminate this disposable process without close/rollback.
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
                        "connection.execute('UPDATE memory_items SET body = ?', ('b' * 8192,))",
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
        # Establish that this is recovery-required, not merely a leftover filename.
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
            with self.assertRaises(sqlite3.OperationalError) as native:
                connection.execute("SELECT count(*) FROM memory_items").fetchone()
            self.assertEqual(native.exception.sqlite_errorcode, sqlite3.SQLITE_READONLY_ROLLBACK)
        for action in (
            lambda: self._controller(Mode.READ),
            lambda: reader.with_transaction(callback),
            lambda: seal_existing_memory_active_generation_pin_database(
                app_home=self.home, binding=self._pin_binding()
            ),
        ):
            with self.subTest(action=action):
                with self.assertRaises(MemoryProviderDatabaseUnavailable) as rejected:
                    action()
                self.assertSanitized(rejected.exception)
                self.assertEqual(
                    (hashlib.sha256(path.read_bytes()).digest(), journal.read_bytes()), before
                )
        callback.assert_not_called()
        self.assertEqual(reader.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_ROLLED_BACK)
