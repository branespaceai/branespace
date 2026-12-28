from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.data_layer.sqlite.agents.delegations.tool_operation_approvals import (
    SQLiteToolOperationApprovalStore,
    ToolApprovalCompareAndSetError,
    ToolApprovalPersistenceError,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.tools.agent.authority.approvals import (
    ToolOperationApproval,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.contract.tools.agent.test_run_approvals import (
    DIGEST,
    NOW,
    OTHER_IDENTITY,
    approval_payload,
)
from tests.support.substrate.home import sqlite_session


def complete_move(
    runtime,
    scope,
    run_id,
    *,
    move_type="agent.run.model_inference.v1",
    actor_id="local.node.operator",
):
    move = runtime.create_move_in_current_transaction(
        scope=scope,
        run_id=run_id,
        move_type=move_type,
        payload={"schema_version": 1},
        actor_id=actor_id,
    )
    for state in (MoveState.RUNNING, MoveState.COMPLETED):
        runtime.transition_move_in_current_transaction(
            scope=scope, move_id=move.id, state=state, actor_id=actor_id
        )
    return move


def create_approval_parents(runtime, scope):
    job = runtime.create_job_in_current_transaction(
        scope=scope,
        job_type="agent.run.v1",
        payload={"schema_version": 1},
        actor_id="local.node.operator",
    )
    runtime.transition_job_in_current_transaction(
        scope=scope, job_id=job.id, state=JobState.RUNNING, actor_id="local.node.operator"
    )
    run = runtime.create_run_in_current_transaction(
        scope=scope, job_id=job.id, actor_id="local.node.operator"
    )
    runtime.transition_run_in_current_transaction(
        scope=scope, run_id=run.id, state=RunState.RUNNING, actor_id="local.node.operator"
    )
    move = complete_move(runtime, scope, run.id)
    return {"job_id": job.id, "run_id": run.id, "source_model_move_id": move.id}


class ToolOperationApprovalStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name).resolve()
        self.home = home
        initialize_selected_core(home)
        self.path = database_path(home)
        self.connection = connect_database(self.path)
        self.addCleanup(self.connection.close)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.storage = sqlite_session(self.connection, self.transactions)
        self.history = self.storage.history.current()
        self.events = SQLiteEventStore(self.connection)
        self.runtime_store = SQLiteRuntimeStore(self.connection)
        self.runtime = RuntimeService(
            runtime=self.runtime_store, events=self.events, transactions=self.transactions
        )
        self.store = SQLiteToolOperationApprovalStore(
            self.connection, transactions=self.transactions
        )
        with self.transactions.transaction() as scope:
            parents = create_approval_parents(self.runtime, scope)
        self.prepared = ToolOperationApproval(approval_payload() | parents)

    def create(self):
        with self.transactions.transaction() as scope:
            return self.store.create_prepared(scope=scope, approval=self.prepared)

    def test_run_inventory_has_a_complete_run_index_after_approval_settlement(self):
        self.create()
        self.approve()
        self.assertEqual(
            self.store.list_for_run(self.prepared.payload["run_id"])[0].payload["state"], "approved"
        )
        plan = self.connection.execute(
            "EXPLAIN QUERY PLAN SELECT approval_id FROM agent_tool_operation_approvals WHERE run_id=? LIMIT ?",
            (self.prepared.payload["run_id"], 33),
        ).fetchall()
        self.assertTrue(
            any("SEARCH" in row[3] and "tool_approvals_run_lookup" in row[3] for row in plan)
        )

    def approve(self):
        candidate = self.prepared.transition(
            "approved", expected_revision=1, now=NOW, presenter_decision_proof_digest=DIGEST
        )
        with self.transactions.transaction() as scope:
            return self.store.compare_and_set(
                scope=scope, expected=self.prepared, replacement=candidate, transitioned_at=NOW
            )

    def test_approval_survives_restart_and_replays_without_content_or_extra_moves(self):
        self.create()
        approved = self.approve()
        event_ids = tuple(event.id for event in self.events.list_events())
        with closing(connect_database(self.path)) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteToolOperationApprovalStore(connection, transactions=transactions)
            self.assertEqual(store.get_by_id(approved.payload["approval_id"]), approved)
            with transactions.transaction():
                connection.execute("DELETE FROM agent_tool_operation_approvals")
            with self.assertRaisesRegex(ToolApprovalPersistenceError, "projection_missing"):
                store.get_by_id(approved.payload["approval_id"])
            with transactions.transaction() as scope:
                rebuilt = store.rebuild_projection(
                    scope=scope, approval_id=approved.payload["approval_id"]
                )
            self.assertEqual(rebuilt, approved)
            self.assertEqual(
                tuple(event.id for event in SQLiteEventStore(connection).list_events()), event_ids
            )
            serialized = " ".join(
                row[0] for row in connection.execute("SELECT payload_json FROM events")
            )
            self.assertNotIn("private-request-marker", serialized)
            self.assertNotIn('"arguments"', serialized)
        self.assertEqual(len(self.runtime_store.list_moves_for_run(approved.payload["run_id"])), 1)

    def test_stale_writer_loses_cas_without_leaving_an_event(self):
        self.create()
        with closing(connect_database(self.path)) as connection:
            transactions = SQLiteUnitOfWork(connection)
            second = SQLiteToolOperationApprovalStore(connection, transactions=transactions)
            stale = second.get_by_id(self.prepared.payload["approval_id"])
            approved = self.approve()
            events = len(self.events.list_events())
            with (
                self.assertRaises(ToolApprovalCompareAndSetError),
                transactions.transaction() as scope,
            ):
                second.compare_and_set(
                    scope=scope,
                    expected=stale,
                    replacement=stale.transition("invalidated", expected_revision=1, now=NOW),
                    transitioned_at=NOW,
                )
            self.assertEqual(second.get_by_id(approved.payload["approval_id"]), approved)
            self.assertEqual(len(self.events.list_events()), events)

    def test_idempotency_is_exact_and_one_pending_approval_is_allowed_per_run(self):
        self.create()
        approved = self.approve()
        before = len(self.events.list_events())
        self.assertEqual(self.create(), approved)
        with (
            self.assertRaises(ToolApprovalCompareAndSetError),
            self.transactions.transaction() as scope,
        ):
            self.store.create_prepared(
                scope=scope,
                approval=ToolOperationApproval(
                    dict(self.prepared.payload) | {"nonce": OTHER_IDENTITY}
                ),
            )
        with (
            self.assertRaises(ToolApprovalPersistenceError),
            self.transactions.transaction() as scope,
        ):
            self.store.create_prepared(
                scope=scope,
                approval=ToolOperationApproval(
                    dict(self.prepared.payload) | {"approval_id": OTHER_IDENTITY}
                ),
            )
        self.assertEqual(len(self.events.list_events()), before)
