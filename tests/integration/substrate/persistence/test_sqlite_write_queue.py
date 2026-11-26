"""Deterministic admission ordering and transaction failure boundaries."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from contextlib import closing, nullcontext
from pathlib import Path
from threading import Event, Thread, get_ident
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from branespace.app.services.relevance.maintenance.diagnostics import failure_evidence
from branespace.data_layer.sqlite.database.manager import DatabaseSessionError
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
        self.before_commit = None
        self.commit_host_line = None

    def execute(self, statement, *args, **kwargs):
        normalized = statement.strip().upper()
        if normalized == "BEGIN IMMEDIATE":
            self.begin_timeouts.append(super().execute("PRAGMA busy_timeout").fetchone()[0])
        if normalized in {"BEGIN IMMEDIATE", "COMMIT", "ROLLBACK"}:
            self.transaction_statements.append(normalized)
        if normalized == "COMMIT" and self.before_commit is not None:
            self.commit_host_line = sys._getframe(1).f_lineno
            self.before_commit()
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

    def test_deferred_writer_uses_zero_begin_wait_and_restores_original_timeout(self):
        with closing(self._connect()) as blocked, closing(self._connect()) as other:
            manager = SQLiteUnitOfWork(blocked)
            other.execute("BEGIN IMMEDIATE")
            try:
                with (
                    self.assertRaises(sqlite3.OperationalError),
                    manager.transaction(defer_unstarted=True),
                ):
                    self.fail("A contended writer entered its body")
                self.assertFalse(blocked.in_transaction)
                self.assertEqual(blocked.begin_timeouts, [0])
                self.assertEqual(blocked.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
            finally:
                other.execute("ROLLBACK")
            with manager.transaction(defer_unstarted=True):
                self.assertEqual(blocked.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
                blocked.execute("INSERT INTO records VALUES ('accepted once')")
            self.assertEqual(blocked.begin_timeouts, [0, 0])
            with manager.transaction():
                self.assertGreater(blocked.begin_timeouts[-1], 0)
                self.assertEqual(blocked.execute("SELECT COUNT(*) FROM records").fetchone()[0], 1)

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

    def test_deferred_busy_writer_leaves_the_queue_without_a_timeout_warning(self):
        def try_contender():
            with closing(self._connect()) as contender:
                with (
                    self.assertRaises(write_queue.SQLiteWriterAdmissionTimeout),
                    SQLiteUnitOfWork(contender).transaction(defer_unstarted=True),
                ):
                    self.fail("A deferred write started while another writer held the queue")
                self.assertFalse(contender.in_transaction)

        with (
            closing(self._connect()) as holder,
            SQLiteUnitOfWork(holder).transaction(),
            self.assertNoLogs(write_queue._LOGGER, level="WARNING"),
            patch.object(
                write_queue, "_timeout_evidence", wraps=write_queue._timeout_evidence
            ) as capture,
        ):
            self._finished(self._worker(try_contender))
            capture.assert_not_called()
            self._wait_for_tickets(1)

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

    def test_timeout_identifies_current_holder_without_paths_or_plugin_content(self):
        held, release = Event(), Event()
        provider = ModuleType("branespace.private_prompt_credential")
        provider.__file__ = "/private/plugin-secret/private_prompt_credential.py"
        exec(
            compile(
                "def pause():\n"
                "    private_prompt = 'secret user request'\n"
                "    held.set()\n"
                "    if not release.wait(3):\n"
                "        raise RuntimeError(private_prompt)\n",
                provider.__file__,
                "exec",
            ),
            provider.__dict__,
        )
        provider.held, provider.release = held, release
        holder_connections = []

        def hold_commit():
            with closing(self._connect()) as connection:
                holder_connections.append(connection)
                connection.before_commit = provider.pause
                with SQLiteUnitOfWork(connection).transaction():
                    connection.execute("INSERT INTO records VALUES ('private query text')")

        def write_next():
            with closing(self._connect()) as connection, SQLiteUnitOfWork(connection).transaction():
                connection.execute("INSERT INTO records VALUES ('next')")

        with patch.dict(sys.modules, {provider.__name__: provider}):
            holder = self._worker(hold_commit)
            self.addCleanup(release.set)
            self.assertTrue(held.wait(3))
            successor = self._worker(write_next)
            self.addCleanup(release.set)
            self._wait_for_tickets(2)
            with (
                self.assertLogs(write_queue.__name__, level="WARNING") as logs,
                closing(self._connect(timeout_ms=20)) as contender,
                self.assertRaises(write_queue.SQLiteWriterAdmissionTimeout) as raised,
                SQLiteUnitOfWork(contender).transaction(),
            ):
                self.fail("contended writer must not run")
            self.assertIs(type(raised.exception), write_queue.SQLiteWriterAdmissionTimeout)
            self.assertEqual(str(raised.exception), "SQLite writer admission timed out.")
            self.assertEqual(contender.transaction_statements, [])
            self.assertEqual(len(logs.records), 1)
            record = logs.records[0]
            state, sites, holder_ms, wait_ms, depth = record.args
            self.assertEqual(state, "admitted")
            self.assertEqual(depth, 3)
            self.assertGreaterEqual(holder_ms, wait_ms)
            self.assertGreaterEqual(wait_ms, 19)
            self.assertIn(
                "data_layer.sqlite.transactions.unit_of_work:"
                + str(holder_connections[0].commit_host_line),
                sites.split(","),
            )
            self.assertLessEqual(len(sites.split(",")), 16)
            self.assertIsNone(record.exc_info)
            for private in (
                str(self.path),
                "/private/",
                "plugin-secret",
                "private_prompt_credential",
                "secret user request",
                "private query text",
            ):
                self.assertNotIn(private, record.getMessage())
            self._wait_for_tickets(2)
            release.set()
            self._finished(holder)
            self._finished(successor)

    def test_timeout_diagnostic_failures_cannot_replace_failure_or_strand_queue(self):
        for fault in ("frames", "logging"):
            with self.subTest(fault=fault):
                observed = []

                def logging_failed(*args, observed=observed):
                    # The timed-out ticket is already removed, and no registry
                    # lock is held while a potentially user-configured handler runs.
                    owned = write_queue._registry.condition._is_owned()
                    with write_queue._registry.condition:
                        observed.append(
                            (
                                owned,
                                sum(
                                    len(item.tickets)
                                    for item in write_queue._registry.entries.values()
                                ),
                            )
                        )
                    raise RuntimeError("private logging failure")

                def contender():
                    with (
                        closing(self._connect(timeout_ms=0)) as connection,
                        SQLiteUnitOfWork(connection).transaction(),
                    ):
                        self.fail("contended writer must not run")

                with (
                    closing(self._connect()) as connection,
                    SQLiteUnitOfWork(connection).transaction(),
                ):
                    if fault == "frames":
                        scope = patch.object(
                            write_queue.sys,
                            "_current_frames",
                            side_effect=RuntimeError("private frame failure"),
                        )
                    else:
                        scope = patch.object(
                            write_queue._LOGGER, "warning", side_effect=logging_failed
                        )
                    with (
                        scope,
                        self.assertLogs(write_queue.__name__)
                        if fault == "frames"
                        else nullcontext() as logs,
                    ):
                        failed = self._worker(contender)
                        self.assertTrue(failed[0].wait(3))
                    if fault == "frames":
                        self.assertEqual(logs.records[0].args[1], "unavailable")
                    self.assertEqual(len(failed[1]), 1)
                    self.assertIs(type(failed[1][0]), write_queue.SQLiteWriterAdmissionTimeout)
                    self.assertEqual(str(failed[1][0]), "SQLite writer admission timed out.")
                    self._wait_for_tickets(1)
                self._assert_idle()
                if fault == "logging":
                    self.assertEqual(observed, [(False, 1)])
                with closing(self._connect()) as after, SQLiteUnitOfWork(after).transaction():
                    after.execute("INSERT INTO records VALUES ('after diagnostic failure')")

    def test_holder_stack_inspection_is_bounded_and_rejects_forged_host_provenance(self):
        namespace = dict(vars(write_queue))
        frame = SimpleNamespace(
            f_globals=namespace,
            f_code=SimpleNamespace(co_filename=write_queue.__file__),
            f_lineno=1,
            f_back=None,
        )
        self.assertIsNone(write_queue._host_site(frame))
        frame.f_globals = vars(write_queue)
        frame.f_code = SimpleNamespace(co_filename="/private/plugin.py")
        self.assertIsNone(write_queue._host_site(frame))
        frame.f_back = frame
        with (
            patch.object(write_queue.sys, "_current_frames", return_value={12: frame}),
            patch.object(write_queue, "_host_site", return_value=None) as inspect_site,
        ):
            self.assertEqual(write_queue._holder_sites(12), "unavailable")
        self.assertEqual(inspect_site.call_count, 128)

    def test_ordinary_admission_and_other_failures_do_not_inspect_or_log(self):
        with (
            patch.object(write_queue.sys, "_current_frames") as frames,
            patch.object(write_queue._LOGGER, "warning") as warning,
            closing(self._connect()) as first,
            closing(self._connect(timeout_ms=0)) as second,
        ):
            with SQLiteUnitOfWork(first).transaction():
                first.execute("INSERT INTO records VALUES ('normal')")
                with (
                    self.assertRaises(write_queue.SQLiteWriterAdmissionReentry),
                    SQLiteUnitOfWork(second).transaction(),
                ):
                    self.fail("same-thread reentry must fail")
            first.execute("BEGIN IMMEDIATE")
            try:
                with (
                    self.assertRaises(sqlite3.OperationalError) as raised,
                    SQLiteUnitOfWork(second).transaction(),
                ):
                    self.fail("direct SQLite contention must fail")
                self.assertIs(type(raised.exception), sqlite3.OperationalError)
            finally:
                first.execute("ROLLBACK")
            frames.assert_not_called()
            warning.assert_not_called()

    def test_admission_diagnostics_do_not_expose_native_errors_or_private_text(self):
        for error_type in (
            write_queue.SQLiteWriterAdmissionTimeout,
            write_queue.SQLiteWriterAdmissionReentry,
        ):
            with self.subTest(error=error_type.__name__):
                error = error_type("private path, query and credential")
                wrapped = DatabaseSessionError("private wrapper", sqlite_cause=error)
                wrapped.__cause__ = error
                for observed in (error, wrapped):
                    evidence = failure_evidence(observed)
                    self.assertEqual(evidence[2], "unavailable")
                    self.assertNotIn("private", " ".join(evidence))
                foreign = type("private_subclass", (error_type,), {})("private detail")
                self.assertEqual(failure_evidence(foreign)[2], "unavailable")
                self.assertIsNone(wrapped.sqlite_error_code)
                self.assertIsNone(wrapped.sqlite_error_name)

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
                patch.object(write_queue, "monotonic", side_effect=[0.0, 0.0, 1.0]),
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
                        patch.object(write_queue, "monotonic", side_effect=[0.0, 0.0, 0.125]),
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
                patch.object(write_queue, "monotonic", side_effect=[0.0, 0.0, 0.125]),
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
                    patch.object(write_queue, "monotonic", side_effect=[0.0, 0.0, 0.9995]),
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
