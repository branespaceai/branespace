"""SQLite contention at the sequential cancellation receipt's commit boundary."""

import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialAgentRunCancellationCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
)
from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import RunState
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.runs.sequential.execution.test_terminalization import (
    _arrange_clean_worker,
    _terminalizer,
)
from tests.support.agents.sequential.terminalization import (
    _CancellationOwner,
    _NoopCancellationFence,
    _NoopTerminalFence,
)


class SQLiteCancellationReceiptTests(unittest.TestCase):
    def test_cancellation_commits_one_receipt_after_a_reader_releases(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = _arrange_clean_worker(Path(temporary), resources=resources)
            claim = arranged.claim
            storage = resources.enter_context(
                closing(RunStorage(claim._storage_provider, claim._history))
            )
            reader = resources.enter_context(
                closing(connect_existing_database(database_path(arranged.app_home)))
            )
            owner = _CancellationOwner(
                host_generation_id=claim.binding.payload["host_generation_id"],
                worker_session=arranged.worker_session,
                runtime_evidence=arranged.runtime_evidence,
                callbacks=arranged.callbacks,
                effects_known=True,
            )
            terminal_fence = _NoopTerminalFence()
            coordinator = SequentialAgentRunCancellationCoordinator(
                storage=storage,
                fence_for_phase=lambda phase: _NoopCancellationFence(),
                terminalizer=_terminalizer(storage, terminal_fence),
            )
            commits = []

            def hold_snapshot(*, scope, **facts):
                reader.execute("BEGIN")
                self.assertEqual(
                    reader.execute("SELECT state FROM runs WHERE id=?", (claim.run.id,)).fetchone()[
                        0
                    ],
                    "running",
                )
                writer = native_sqlite_connection(scope._connection)

                def release_on_second_commit(statement):
                    if statement == "COMMIT":
                        commits.append(statement)
                        if len(commits) == 2:
                            reader.rollback()
                    if statement == "ROLLBACK" or len(commits) == 2:
                        writer.set_trace_callback(None)

                writer.set_trace_callback(release_on_second_commit)

            with patch.object(
                terminal_fence, "require_terminal_readback", side_effect=hold_snapshot
            ) as readback:
                result = coordinator.cancel(
                    job_id=claim.job.id,
                    run_id=claim.run.id,
                    delegation_id=claim.delegation.delegation_id,
                    expected_delegation_revision=1,
                    owner=owner,
                    reason_code="operator_cancelled",
                    revoked_at="2026-08-01T12:00:03Z",
                    closed_at="2026-08-01T12:00:04Z",
                )

            self.assertEqual(result.state, "cancelled")
            self.assertEqual(commits, ["COMMIT", "COMMIT"])
            readback.assert_called_once()
            self.assertEqual((owner.revoke_count, owner.terminate_count), (1, 1))
            events = SQLiteEventStore(reader).list_events_by_type(
                event_types=(SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,)
            )
            self.assertEqual(
                [event.id for event in events], [result.terminalization.terminal_event_id]
            )
            self.assertIs(
                SQLiteRuntimeStore(reader).get_run(claim.run.id).state, RunState.CANCELLED
            )

    def test_busy_label_after_native_commit_stays_unknown(self):
        def open_connection(profile, binding):
            return closing(sqlite3.connect(":memory:", isolation_level=None, cached_statements=0))

        with (
            closing(ConnectionOwner(binding=lambda: "test", opener=open_connection)) as owner,
            owner.lease("writer", readonly=False) as lease,
        ):
            writer = LeaseConnection(lease)
            transactions = SQLiteUnitOfWork(writer)
            writer.execute("CREATE TABLE receipts(id INTEGER)")
            transactions._install_phase_guard()
            execute = writer.execute
            commits = []

            def lose_acknowledgement(connection, statement, *args):
                cursor = execute(statement, *args)
                if statement == "COMMIT":
                    commits.append(statement)
                    error = sqlite3.OperationalError("lost acknowledgement")
                    error.sqlite_errorcode = sqlite3.SQLITE_BUSY
                    raise error
                return cursor

            with (
                patch.object(LeaseConnection, "execute", lose_acknowledgement, create=True),
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                transactions.transaction() as scope,
            ):
                writer.execute("INSERT INTO receipts VALUES (1)")
                scope.allow_reader_wait_at_commit()

            self.assertEqual(commits, ["COMMIT"])
            self.assertEqual(writer.execute("SELECT id FROM receipts").fetchall(), [(1,)])
            with self.assertRaises(TransactionScopeError):
                transactions.require_rolled_back(scope)
            writer.retire()

    def test_busy_commit_wait_is_bounded_and_requires_the_same_writer_facts(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "receipt.db"
            with (
                closing(
                    sqlite3.connect(path, isolation_level=None, cached_statements=0, timeout=0)
                ) as writer,
                closing(sqlite3.connect(path, isolation_level=None)) as reader,
            ):
                writer.execute("CREATE TABLE receipts(id INTEGER)")
                transactions = SQLiteUnitOfWork(writer)
                transactions._install_phase_guard()
                reader.execute("BEGIN")
                reader.execute("SELECT id FROM receipts").fetchall()
                statements = []
                writer.set_trace_callback(statements.append)
                for mode, expected_commits in (("receipt", 2), ("ordinary", 1), ("changed", 1)):
                    with self.subTest(mode=mode):
                        statements.clear()
                        with (
                            self.assertRaises(sqlite3.OperationalError) as busy,
                            transactions.transaction() as scope,
                        ):
                            writer.execute("INSERT INTO receipts VALUES (1)")
                            if mode != "ordinary":
                                scope.allow_reader_wait_at_commit()
                            if mode == "changed":
                                writer.execute("SAVEPOINT later")
                                writer.execute("ROLLBACK TO later")
                                writer.execute("RELEASE later")
                        self.assertEqual(busy.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                        self.assertEqual(statements.count("COMMIT"), expected_commits)
                        self.assertEqual(statements.count("INSERT INTO receipts VALUES (1)"), 1)
                        self.assertEqual(statements.count("ROLLBACK"), 1)
                        transactions.require_rolled_back(scope)
                reader.rollback()
                self.assertEqual(reader.execute("SELECT id FROM receipts").fetchall(), [])
