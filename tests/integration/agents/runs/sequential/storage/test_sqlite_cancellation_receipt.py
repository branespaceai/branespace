"""SQLite reader contention at the Stop request and sequential cancellation receipt."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from threading import Event
from time import sleep
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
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
from branespace.data_layer.sqlite.transactions import unit_of_work
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
    new_worker_generation_id,
)
from branespace.kernel.domain.extensions.runtime import RunState
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.runs.sequential.execution.test_terminalization import (
    _arrange_clean_worker,
    _terminalizer,
)
from tests.integration.agents.sessions.http_session_fixtures import (
    AUTHORIZATION,
    PATH,
    managed_session_service,
    route_app,
)
from tests.support.agents.runs.session_service import create_and_submit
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
            waits = []

            def hold_reader():
                reader.execute("BEGIN")
                self.assertIs(
                    SQLiteRuntimeStore(reader).get_run(claim.run.id).state, RunState.RUNNING
                )

            def release_after_three_refusals(interval):
                waits.append(interval)
                if len(waits) == 3:
                    reader.rollback()

            with (
                patch.object(unit_of_work, "sleep", release_after_three_refusals),
                patch.object(
                    terminal_fence,
                    "require_terminal_readback",
                    wraps=terminal_fence.require_terminal_readback,
                ) as readback,
            ):
                hold_reader()
                begun = coordinator.begin_cancellation(
                    job_id=claim.job.id,
                    run_id=claim.run.id,
                    delegation_id=claim.delegation.delegation_id,
                    expected_delegation_revision=1,
                    owner=owner,
                    reason_code="operator_cancelled",
                    revoked_at="2026-08-01T12:00:03Z",
                    closed_at="2026-08-01T12:00:04Z",
                )
                self.assertEqual(len(waits), 3)
                self.assertIsNotNone(begun.revocation_custody)
                waits.clear()
                hold_reader()
                result = coordinator.finish_cancellation(begun.revocation_custody)
                self.assertEqual(len(waits), 3)

            self.assertEqual(result.state, "cancelled")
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
            transactions.select_cancellation_writer()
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

            self.assertEqual(commits, ["COMMIT"])
            self.assertEqual(writer.execute("SELECT id FROM receipts").fetchall(), [(1,)])
            with self.assertRaises(TransactionScopeError):
                transactions.require_rolled_back(scope)
            writer.retire()

    def test_busy_admission_expires_before_writing_and_does_not_change_ordinary_writers(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "receipt.db"
            with (
                closing(
                    sqlite3.connect(path, isolation_level=None, cached_statements=0, timeout=0)
                ) as writer,
                closing(sqlite3.connect(path, isolation_level=None)) as reader,
                patch.object(unit_of_work, "_CANCELLATION_ADMISSION_SECONDS", 0.03),
                patch.object(unit_of_work, "_CANCELLATION_PROBE_SECONDS", 0.005),
            ):
                writer.execute("CREATE TABLE receipts(id INTEGER)")
                transactions = SQLiteUnitOfWork(writer)
                transactions._install_phase_guard()
                reader.execute("BEGIN")
                reader.execute("SELECT id FROM receipts").fetchall()
                statements = []
                writer.set_trace_callback(statements.append)

                transactions.select_cancellation_writer()
                with (
                    self.assertRaises(sqlite3.OperationalError) as busy,
                    transactions.transaction(),
                ):
                    self.fail("A blocked cancellation body was entered.")
                self.assertEqual(busy.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                self.assertGreaterEqual(statements.count("BEGIN EXCLUSIVE"), 1)
                self.assertNotIn("COMMIT", statements)
                self.assertNotIn("ROLLBACK", statements)
                self.assertFalse(writer.in_transaction)

                statements.clear()
                with (
                    self.assertRaises(sqlite3.OperationalError),
                    transactions.transaction() as scope,
                ):
                    writer.execute("INSERT INTO receipts VALUES (1)")
                self.assertEqual(statements.count("BEGIN IMMEDIATE"), 1)
                self.assertEqual(statements.count("COMMIT"), 1)
                self.assertEqual(statements.count("ROLLBACK"), 1)
                transactions.require_rolled_back(scope)
                reader.rollback()
                self.assertEqual(reader.execute("SELECT id FROM receipts").fetchall(), [])

    def test_probes_release_the_writer_queue_and_a_busy_body_is_never_reentered(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            path = Path(temporary) / "test.db"

            def connection():
                return stack.enter_context(
                    closing(
                        sqlite3.connect(path, isolation_level=None, cached_statements=0, timeout=0)
                    )
                )

            writer, reader, other = connection(), connection(), connection()
            writer.execute("CREATE TABLE receipts(id INTEGER)")
            reader.execute("BEGIN")
            reader.execute("SELECT * FROM receipts").fetchall()
            transactions = SQLiteUnitOfWork(writer)
            transactions._install_phase_guard()
            transactions.select_cancellation_writer()
            visits = []

            def settle_other_writer(interval):
                reader.rollback()
                with SQLiteUnitOfWork(other).transaction():
                    other.execute("INSERT INTO receipts VALUES (1)")
                visits.append("other")

            reader.execute("PRAGMA busy_timeout = 0")
            with (
                patch.object(unit_of_work, "sleep", settle_other_writer),
                self.assertRaises(sqlite3.OperationalError) as busy,
                transactions.transaction() as scope,
            ):
                visits.append("body")
                writer.execute("INSERT INTO receipts VALUES (2)")
                # A read on another connection cannot enter the reserved writer.
                reader.execute("SELECT * FROM receipts").fetchall()
            self.assertEqual(busy.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
            transactions.require_rolled_back(scope)
            self.assertEqual(visits, ["other", "body"])
            self.assertEqual(reader.execute("SELECT id FROM receipts").fetchall(), [(1,)])

    def test_first_http_stop_survives_a_reader_and_records_one_request(self):
        with managed_session_service() as (service, preset_id, revision):
            turn = create_and_submit(
                service, preset_id=preset_id, preset_revision=revision, suffix="first-stop"
            )
            self.assertIsNotNone(service.claim_next_turn(generation_id=new_worker_generation_id()))
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            url = f"{PATH}/{turn.session_id}/turns/{turn.turn_id}/cancel"
            headers = {**AUTHORIZATION, "Idempotency-Key": "first-stop"}
            refused = Event()

            def admission_wait(seconds):
                refused.set()
                sleep(seconds)

            with (
                TestClient(route_app(endpoint)) as client,
                closing(connect_existing_database(database_path(service.app_home))) as reader,
                ThreadPoolExecutor(max_workers=1) as pool,
                patch.object(unit_of_work, "sleep", admission_wait),
            ):
                reader.execute("BEGIN")
                self.assertEqual(
                    reader.execute(
                        "SELECT state FROM conversation_agent_turns WHERE turn_id=?",
                        (turn.turn_id,),
                    ).fetchone()[0],
                    "running",
                )
                request = pool.submit(client.post, url, headers=headers)
                try:
                    self.assertTrue(refused.wait(4), "Stop never reached reader contention.")
                finally:
                    reader.rollback()
                response = request.result(timeout=5)
                self.assertEqual(response.status_code, 202, response.text)
                self.assertEqual(response.json()["turn"]["state"], "cancellation_requested")
                self.assertFalse(response.json()["duplicate"])
                duplicate = client.post(url, headers=headers)
                self.assertEqual(duplicate.status_code, 202, duplicate.text)
                self.assertTrue(duplicate.json()["duplicate"])
                events = SQLiteEventStore(reader).list_events_by_type(
                    event_types=(AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,)
                )
                self.assertEqual([event.payload["turn_id"] for event in events], [turn.turn_id])
