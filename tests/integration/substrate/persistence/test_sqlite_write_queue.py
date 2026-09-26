"""Deterministic admission ordering and transaction failure boundaries."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from threading import Event, Thread, get_ident
from unittest.mock import patch

from branespace.data_layer.sqlite.transactions import write_queue
from branespace.data_layer.sqlite.transactions.admission import defer_unstarted_write
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)


class _RecordingConnection(sqlite3.Connection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.begin_timeouts: list[int] = []
        self.transaction_statements: list[str] = []
        self.restore_fault: sqlite3.OperationalError | None = None
        self.permanent_restore_fault = False
        self.begin_error: sqlite3.OperationalError | None = None
        self.lose_commit_acknowledgement = False
        self.lose_rollback_acknowledgement = False
        self.commit_fault = sqlite3.OperationalError("commit acknowledgement lost")
        self.rollback_fault = sqlite3.OperationalError("rollback acknowledgement lost")

    def execute(self, statement, *args, **kwargs):
        normalized = statement.strip().upper()
        if normalized == "BEGIN IMMEDIATE":
            self.begin_timeouts.append(super().execute("PRAGMA busy_timeout").fetchone()[0])
        if normalized in {"BEGIN IMMEDIATE", "COMMIT", "ROLLBACK"}:
            self.transaction_statements.append(normalized)
        if (
            normalized.startswith("PRAGMA BUSY_TIMEOUT")
            and "=" in normalized
            and self.begin_timeouts
            and self.restore_fault is not None
        ):
            fault = self.restore_fault
            if not self.permanent_restore_fault:
                self.restore_fault = None
            raise fault
        try:
            result = super().execute(statement, *args, **kwargs)
        except sqlite3.OperationalError as error:
            if normalized == "BEGIN IMMEDIATE":
                self.begin_error = error
            raise
        if normalized == "COMMIT" and self.lose_commit_acknowledgement:
            raise self.commit_fault
        if normalized == "ROLLBACK" and self.lose_rollback_acknowledgement:
            raise self.rollback_fault
        return result


class _WaitInterrupted(BaseException):
    pass


class SQLiteWriteQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "home.sqlite3"
        with closing(self._connect()) as connection:
            connection.execute("CREATE TABLE records (value TEXT)")
        self._assert_idle()
        self.addCleanup(self._assert_idle)

    def _connect(self, *, path=None, timeout_ms=5000):
        return sqlite3.connect(
            self.path if path is None else path,
            isolation_level=None,
            timeout=timeout_ms / 1000,
            factory=_RecordingConnection,
        )

    def _assert_idle(self):
        with write_queue._registry.condition:
            self.assertEqual(write_queue._registry.entries, {})

    def _wait_for_tickets(self, count):
        registry = write_queue._registry
        with registry.condition:
            self.assertTrue(
                registry.condition.wait_for(
                    lambda: sum(len(entry.tickets) for entry in registry.entries.values()) == count,
                    timeout=3,
                ),
                f"writer queue did not reach {count} tickets",
            )

    def _worker(self, action: Callable[[], None]):
        done = Event()
        errors: list[BaseException] = []

        def run():
            try:
                action()
            except BaseException as error:
                errors.append(error)
            finally:
                done.set()

        thread = Thread(target=run, daemon=True)
        thread.start()

        def finish():
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive(), "owned writer thread did not finish")

        self.addCleanup(finish)
        return done, errors

    def _finished(self, worker):
        done, errors = worker
        self.assertTrue(done.wait(timeout=3), "writer did not finish")
        self.assertEqual(errors, [])

    def test_fifo_prevents_new_arrivals_from_barging(self):
        order = []
        first_entered, release_first = Event(), Event()
        self.addCleanup(release_first.set)

        def append(value, *, hold=False):
            with (
                closing(self._connect()) as connection,
                SQLiteUnitOfWork(connection).transaction(),
            ):
                order.append(value)
                connection.execute("INSERT INTO records VALUES (?)", (value,))
                if hold:
                    first_entered.set()
                    if not release_first.wait(timeout=3):
                        raise AssertionError("first writer was not released")

        with closing(self._connect()) as holder:
            with SQLiteUnitOfWork(holder).transaction():
                first = self._worker(lambda: append("first", hold=True))
                self._wait_for_tickets(2)
                second = self._worker(lambda: append("second"))
                self._wait_for_tickets(3)
            self.assertTrue(first_entered.wait(timeout=3))
            newcomer = self._worker(lambda: append("newcomer"))
            self._wait_for_tickets(3)
            release_first.set()
            for worker in (first, second, newcomer):
                self._finished(worker)
            self.assertEqual(order, ["first", "second", "newcomer"])
            self.assertEqual(
                [row[0] for row in holder.execute("SELECT value FROM records ORDER BY rowid")],
                order,
            )

    def test_independent_database_proceeds_while_first_writer_is_active(self):
        other_path = self.path.with_name("other-home.sqlite3")

        def write_other():
            with (
                closing(self._connect(path=other_path)) as connection,
                SQLiteUnitOfWork(connection).transaction(),
            ):
                connection.execute("CREATE TABLE independent (value TEXT)")

        with closing(self._connect()) as holder, SQLiteUnitOfWork(holder).transaction():
            self._finished(self._worker(write_other))
            # Same-thread nesting is also legitimate for independent homes.
            with (
                closing(self._connect(path=other_path)) as other,
                SQLiteUnitOfWork(other).transaction(),
            ):
                other.execute("INSERT INTO independent VALUES ('ok')")

    def test_blank_memory_database_bypasses_queue_and_remains_independent(self):
        with (
            closing(self._connect(path=":memory:")) as first,
            closing(self._connect(path=":memory:")) as second,
            write_queue.queued_writer(first) as admission,
        ):
            self.assertIsNone(admission)
            with SQLiteUnitOfWork(first).transaction():
                with SQLiteUnitOfWork(second).transaction():
                    first.execute("CREATE TABLE first_only (value TEXT)")
                    second.execute("CREATE TABLE second_only (value TEXT)")
                self._assert_idle()

    def test_zero_timeout_admits_idle_writer_and_rejects_queued_writer(self):
        def try_contender():
            with (
                closing(self._connect(timeout_ms=0)) as contender,
                SQLiteUnitOfWork(contender).transaction(),
            ):
                self.fail("contended zero-timeout writer must not run")

        with closing(self._connect(timeout_ms=0)) as holder:
            with SQLiteUnitOfWork(holder).transaction():
                contender = self._worker(try_contender)
                self.assertTrue(contender[0].wait(timeout=3))
                self.assertEqual(len(contender[1]), 1)
                error = contender[1][0]
                self.assertIs(type(error), write_queue.SQLiteWriterAdmissionTimeout)
                self.assertIsInstance(error, sqlite3.OperationalError)
                self.assertFalse(hasattr(error, "sqlite_errorcode"))
                self.assertFalse(hasattr(error, "sqlite_errorname"))
                self._wait_for_tickets(1)
            with SQLiteUnitOfWork(holder).transaction():
                holder.execute("INSERT INTO records VALUES ('idle writer')")

    def test_same_thread_other_connection_reentry_rejects_before_begin(self):
        with closing(self._connect()) as first, closing(self._connect()) as second:
            with SQLiteUnitOfWork(first).transaction():
                with (
                    self.assertRaises(write_queue.SQLiteWriterAdmissionReentry) as raised,
                    SQLiteUnitOfWork(second).transaction(),
                ):
                    self.fail("nested writer on the same file must not run")
                self.assertEqual(second.transaction_statements, [])
                self.assertFalse(hasattr(raised.exception, "sqlite_errorcode"))
                self._wait_for_tickets(1)
            with SQLiteUnitOfWork(second).transaction():
                second.execute("INSERT INTO records VALUES ('released')")

    def test_expired_and_interrupted_tickets_are_removed_without_stranding_next(self):
        for interruption in (False, True):
            with self.subTest(interruption=interruption):
                self._assert_waiter_cleanup(interruption=interruption)

    def _assert_waiter_cleanup(self, *, interruption):
        now = [0.0]
        target_thread = []
        original_wait = write_queue._registry.condition.wait

        def wait(timeout=None):
            if target_thread == [get_ident()]:
                if interruption:
                    raise _WaitInterrupted("cancelled admission")
                now[0] = 2.0
                return False
            return original_wait(timeout)

        def rejected_writer():
            target_thread.append(get_ident())
            with (
                closing(self._connect(timeout_ms=1000)) as connection,
                SQLiteUnitOfWork(connection).transaction(),
            ):
                self.fail("expired or interrupted writer must not run")

        def next_writer():
            with (
                closing(self._connect()) as connection,
                SQLiteUnitOfWork(connection).transaction(),
            ):
                connection.execute("INSERT INTO records VALUES ('next')")

        with closing(self._connect()) as holder:
            with SQLiteUnitOfWork(holder).transaction():
                with (
                    patch.object(write_queue, "monotonic", side_effect=lambda: now[0]),
                    patch.object(write_queue._registry.condition, "wait", side_effect=wait),
                ):
                    rejected = self._worker(rejected_writer)
                    self.assertTrue(rejected[0].wait(timeout=3))
                self.assertEqual(len(rejected[1]), 1)
                self.assertIs(
                    type(rejected[1][0]),
                    _WaitInterrupted if interruption else write_queue.SQLiteWriterAdmissionTimeout,
                )
                self._wait_for_tickets(1)
                successor = self._worker(next_writer)
                self._wait_for_tickets(2)
            self._finished(successor)
            self._assert_idle()

    def test_head_ticket_cannot_begin_after_its_original_deadline(self):
        with closing(self._connect(timeout_ms=1000)) as connection:
            with (
                patch.object(write_queue, "monotonic", side_effect=[0.0, 1.0]),
                self.assertRaises(write_queue.SQLiteWriterAdmissionTimeout),
                SQLiteUnitOfWork(connection).transaction(),
            ):
                self.fail("expired head ticket must not receive a new BEGIN attempt")
            self.assertEqual(connection.transaction_statements, [])
            self.assertEqual(connection.execute("PRAGMA busy_timeout").fetchone()[0], 1000)
            self._assert_idle()

    def test_interruption_during_enrollment_cannot_strand_ticket(self):
        condition = write_queue._registry.condition
        original_notify = condition.notify_all
        interrupted = False
        interruption = KeyboardInterrupt("enrollment interrupted")

        def notify():
            nonlocal interrupted
            if not interrupted:
                interrupted = True
                raise interruption
            original_notify()

        with closing(self._connect()) as connection:
            with (
                patch.object(condition, "notify_all", side_effect=notify),
                self.assertRaises(KeyboardInterrupt) as raised,
                SQLiteUnitOfWork(connection).transaction(),
            ):
                self.fail("interrupted enrollment must not yield a transaction body")
            self.assertIs(raised.exception, interruption)
            self.assertEqual(connection.transaction_statements, [])
            self._assert_idle()
            with SQLiteUnitOfWork(connection).transaction():
                connection.execute("INSERT INTO records VALUES ('after interrupted enrollment')")

    def test_queue_wait_consumes_begin_budget_and_timeout_is_restored_before_body(self):
        now = [0.0]
        observed = {}

        def contender():
            with closing(self._connect(timeout_ms=1000)) as connection:
                with SQLiteUnitOfWork(connection).transaction():
                    observed["begin"] = connection.begin_timeouts
                    observed["body"] = connection.execute("PRAGMA busy_timeout").fetchone()[0]
                    connection.execute("INSERT INTO records VALUES ('shared budget')")
                observed["after"] = connection.execute("PRAGMA busy_timeout").fetchone()[0]

        with (
            closing(self._connect()) as holder,
            patch.object(write_queue, "monotonic", side_effect=lambda: now[0]),
        ):
            with SQLiteUnitOfWork(holder).transaction():
                worker = self._worker(contender)
                self._wait_for_tickets(2)
                now[0] = 0.375
            self._finished(worker)
        self.assertEqual(observed, {"begin": [625], "body": 1000, "after": 1000})

    def test_external_process_writer_preserves_native_busy_error_and_releases_queue(self):
        script = """
import sqlite3
import sys
from contextlib import closing
with closing(sqlite3.connect(sys.argv[1], isolation_level=None)) as connection:
    connection.execute("BEGIN IMMEDIATE")
    print("ready", flush=True)
    sys.stdin.readline()
    connection.execute("ROLLBACK")
"""
        process = subprocess.Popen(
            [sys.executable, "-u", "-c", script, str(self.path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        ready = []
        try:
            self._finished(self._worker(lambda: ready.append(process.stdout.readline())))
            self.assertEqual(ready, ["ready\n"])
            with closing(self._connect(timeout_ms=0)) as contender:
                with (
                    self.assertRaises(sqlite3.OperationalError) as raised,
                    SQLiteUnitOfWork(contender).transaction(),
                ):
                    self.fail("SQLite must still reject the external writer conflict")
                self.assertIs(type(raised.exception), sqlite3.OperationalError)
                self.assertEqual(raised.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                self.assertFalse(contender.in_transaction)
                self.assertEqual(contender.execute("PRAGMA busy_timeout").fetchone()[0], 0)
                self._assert_idle()
        finally:
            try:
                _, stderr = process.communicate(input="release\n", timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                _, stderr = process.communicate(timeout=3)
            finally:
                for stream in (process.stdin, process.stdout, process.stderr):
                    stream.close()
            self.assertEqual(process.returncode, 0, stderr)
        with closing(self._connect()) as successor, SQLiteUnitOfWork(successor).transaction():
            successor.execute("INSERT INTO records VALUES ('external released')")

    def test_restore_failure_after_begin_rolls_back_or_preserves_unknown_outcome(self):
        for lost_acknowledgement in (False, True):
            with self.subTest(lost_acknowledgement=lost_acknowledgement):
                with closing(self._connect()) as connection:
                    fault = sqlite3.OperationalError("timeout restoration failed")
                    connection.restore_fault = fault
                    connection.lose_rollback_acknowledgement = lost_acknowledgement
                    expected = (
                        TransactionRollbackOutcomeUnknownError
                        if lost_acknowledgement
                        else sqlite3.OperationalError
                    )
                    with (
                        patch.object(write_queue, "monotonic", side_effect=[0.0, 0.125]),
                        self.assertRaises(expected) as raised,
                        SQLiteUnitOfWork(connection).transaction(),
                    ):
                        self.fail("failed timeout restoration must not yield a body")
                    if lost_acknowledgement:
                        self.assertIsInstance(raised.exception, TransactionOutcomeUnknownError)
                        self.assertIsInstance(raised.exception.__cause__, sqlite3.OperationalError)
                    else:
                        self.assertIs(raised.exception, fault)
                    self.assertEqual(
                        connection.transaction_statements, ["BEGIN IMMEDIATE", "ROLLBACK"]
                    )
                    self.assertFalse(connection.in_transaction)
                    self.assertEqual(connection.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
                    self._assert_idle()
                with (
                    closing(self._connect()) as next_connection,
                    SQLiteUnitOfWork(next_connection).transaction(),
                ):
                    next_connection.execute("INSERT INTO records VALUES ('after failure')")

    def test_permanent_restore_failure_cannot_mask_unknown_rollback(self):
        with closing(self._connect()) as connection:
            connection.restore_fault = sqlite3.OperationalError("private restoration detail")
            connection.permanent_restore_fault = True
            connection.lose_rollback_acknowledgement = True
            with (
                patch.object(write_queue, "monotonic", side_effect=[0.0, 0.125]),
                self.assertRaises(TransactionRollbackOutcomeUnknownError) as raised,
                defer_unstarted_write(connection),
                SQLiteUnitOfWork(connection).transaction(),
            ):
                self.fail("failed restoration must not yield a transaction body")
            self.assertIs(raised.exception.__cause__, connection.rollback_fault)
            self.assertFalse(connection.in_transaction)
            self.assertTrue(raised.exception.__notes__)
            self.assertNotIn("private restoration detail", " ".join(raised.exception.__notes__))
            self._assert_idle()
        with closing(self._connect()) as successor, SQLiteUnitOfWork(successor).transaction():
            successor.execute("INSERT INTO records VALUES ('after unknown rollback')")

    def test_failed_begin_keeps_native_busy_primary_when_timeout_restore_also_fails(self):
        with closing(self._connect()) as raw, closing(self._connect(timeout_ms=1000)) as contender:
            contender.restore_fault = sqlite3.OperationalError("private restoration detail")
            raw.execute("BEGIN IMMEDIATE")
            try:
                with (
                    patch.object(write_queue, "monotonic", side_effect=[0.0, 0.9995]),
                    self.assertRaises(sqlite3.OperationalError) as raised,
                    SQLiteUnitOfWork(contender).transaction(),
                ):
                    self.fail("blocked BEGIN must not yield a transaction body")
                self.assertIs(raised.exception, contender.begin_error)
                self.assertIs(type(raised.exception), sqlite3.OperationalError)
                self.assertEqual(raised.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                self.assertFalse(contender.in_transaction)
                self.assertTrue(raised.exception.__notes__)
                self.assertNotIn("private restoration detail", " ".join(raised.exception.__notes__))
                self._assert_idle()
            finally:
                raw.execute("ROLLBACK")
        with closing(self._connect()) as successor, SQLiteUnitOfWork(successor).transaction():
            successor.execute("INSERT INTO records VALUES ('after failed admission')")

    def test_native_subclass_lost_commit_acknowledgement_never_becomes_safe_deferral(self):
        with closing(self._connect()) as connection:
            connection.lose_commit_acknowledgement = True
            with (
                self.assertRaises(TransactionCommitOutcomeUnknownError) as raised,
                defer_unstarted_write(connection),
                SQLiteUnitOfWork(connection).transaction(),
            ):
                connection.execute("INSERT INTO records VALUES ('committed but unacknowledged')")
            self.assertIs(raised.exception.__cause__, connection.commit_fault)
            self.assertEqual(connection.transaction_statements, ["BEGIN IMMEDIATE", "COMMIT"])
            self.assertFalse(connection.in_transaction)
            self._assert_idle()
        with closing(self._connect()) as successor, SQLiteUnitOfWork(successor).transaction():
            self.assertEqual(
                successor.execute("SELECT value FROM records").fetchall(),
                [("committed but unacknowledged",)],
            )
            successor.execute("INSERT INTO records VALUES ('after unknown commit')")

    @unittest.skipUnless(hasattr(os, "fork"), "requires fork")
    def test_fork_replaces_inherited_queue_and_idle_registry_is_cleaned(self):
        script = """
import os
import signal
import sqlite3
import sys
from contextlib import closing
from branespace.data_layer.sqlite.transactions import write_queue
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

with closing(sqlite3.connect(sys.argv[1], isolation_level=None)) as inherited:
    with write_queue.queued_writer(inherited):
        original = write_queue._registry
        with original.condition:
            child = os.fork()
            if child == 0:
                signal.alarm(3)
                try:
                    assert write_queue._registry is not original
                    with closing(sqlite3.connect(sys.argv[1], isolation_level=None)) as fresh:
                        with SQLiteUnitOfWork(fresh).transaction():
                            fresh.execute("INSERT INTO records VALUES ('child')")
                    assert not write_queue._registry.entries
                except BaseException:
                    os._exit(1)
                os._exit(0)
        _, status = os.waitpid(child, 0)
        assert os.waitstatus_to_exitcode(status) == 0, status
        assert write_queue._registry is original
        assert sum(len(entry.tickets) for entry in original.entries.values()) == 1
    assert not write_queue._registry.entries
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.path)],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing(self._connect()) as connection:
            self.assertEqual(
                connection.execute("SELECT value FROM records").fetchall(), [("child",)]
            )


if __name__ == "__main__":
    unittest.main()
