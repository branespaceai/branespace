from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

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
from branespace.kernel.domain.governance.remote_channels import RemoteRouteBinding
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_APPROVAL_EVENT_TYPE,
    TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID,
    ToolOperationApproval,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.contract.tools.agent.test_run_approvals import (
    DEADLINE,
    DIGEST,
    NOW,
    OTHER_IDENTITY,
    approval_payload,
)
from tests.support.substrate.home import sqlite_session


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
            job = self.runtime.create_job_in_current_transaction(
                scope=scope,
                job_type="agent.run.v1",
                payload={"schema_version": 1},
                actor_id="local.node.operator",
            )
            self.runtime.transition_job_in_current_transaction(
                scope=scope, job_id=job.id, state=JobState.RUNNING, actor_id="local.node.operator"
            )
            run = self.runtime.create_run_in_current_transaction(
                scope=scope, job_id=job.id, actor_id="local.node.operator"
            )
            self.runtime.transition_run_in_current_transaction(
                scope=scope, run_id=run.id, state=RunState.RUNNING, actor_id="local.node.operator"
            )
            move = self.runtime.create_move_in_current_transaction(
                scope=scope,
                run_id=run.id,
                move_type="agent.run.model_inference.v1",
                payload={"schema_version": 1},
                actor_id="local.node.operator",
            )
            self.runtime.transition_move_in_current_transaction(
                scope=scope,
                move_id=move.id,
                state=MoveState.RUNNING,
                actor_id="local.node.operator",
            )
            self.runtime.transition_move_in_current_transaction(
                scope=scope,
                move_id=move.id,
                state=MoveState.COMPLETED,
                actor_id="local.node.operator",
            )
        self.prepared = ToolOperationApproval(
            approval_payload()
            | {"job_id": job.id, "run_id": run.id, "source_model_move_id": move.id}
        )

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

    def test_remote_decision_preserves_actor_route_and_projection_replay(self):
        route = RemoteRouteBinding(
            OTHER_IDENTITY,
            2,
            OTHER_IDENTITY,
            "channel.example",
            DIGEST,
            "private-account",
            "private-chat",
            "private-participant",
            OTHER_IDENTITY,
            "profile.example",
            DIGEST,
        )
        self.prepared = ToolOperationApproval(
            {
                **self.prepared.payload,
                "schema_id": TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID,
                "presenter_origin": "remote.channel",
                "remote_channel": route.approval_context(OTHER_IDENTITY),
            }
        )
        self.create()
        approved = self.approve()
        facts = [e for e in self.events.list_events() if e.event_type == TOOL_APPROVAL_EVENT_TYPE]
        self.assertEqual([e.actor_id for e in facts], [route.actor_id, route.actor_id])
        with self.transactions.transaction() as scope:
            self.connection.execute("DELETE FROM agent_tool_operation_approvals")
            self.assertEqual(
                self.store.rebuild_projection(
                    scope=scope,
                    approval_id=approved.payload["approval_id"],
                ),
                approved,
            )

    def test_projection_failure_rolls_back_brane_and_event_even_if_caller_catches_it(self):
        before = tuple(event.id for event in self.events.list_events())
        with (
            self.transactions.transaction() as scope,
            patch.object(
                self.store,
                "_insert_projection",
                side_effect=sqlite3.OperationalError("synthetic private database detail"),
            ),
            self.assertRaisesRegex(
                ToolApprovalPersistenceError, "^approval_persistence_unavailable$"
            ),
        ):
            self.store.create_prepared(scope=scope, approval=self.prepared)
        self.assertEqual(tuple(event.id for event in self.events.list_events()), before)
        self.assertIsNone(self.store.get_by_id(self.prepared.payload["approval_id"]))
        self.assertIsNone(
            self.connection.execute(
                "SELECT id FROM branes WHERE id = ?", (self.prepared.payload["approval_id"],)
            ).fetchone()
        )
        self.assertEqual(self.create(), self.prepared)

    def test_readback_failure_keeps_canonical_approval_at_previous_revision(self):
        self.create()
        before = len(self.events.list_events())
        with (
            patch.object(
                self.store,
                "_readback",
                side_effect=ToolApprovalPersistenceError("approval_readback_uncertain"),
            ),
            self.assertRaises(ToolApprovalPersistenceError),
        ):
            self.approve()
        self.assertEqual(self.store.get_by_id(self.prepared.payload["approval_id"]), self.prepared)
        self.assertEqual(len(self.events.list_events()), before)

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

    def test_invalid_event_predecessor_and_corrupt_projection_fail_closed(self):
        self.create()
        approved = self.approve()
        with self.transactions.transaction():
            self.connection.execute(
                "UPDATE agent_tool_operation_approvals SET record_digest = ?",
                ("sha256:" + "0" * 64,),
            )
        with self.assertRaises(ToolApprovalPersistenceError):
            self.store.get_by_id(approved.payload["approval_id"])
        with self.transactions.transaction() as scope:
            self.store.rebuild_projection(scope=scope, approval_id=approved.payload["approval_id"])
        events = self.events.list_events_by_type(event_types=(TOOL_APPROVAL_EVENT_TYPE,))
        with self.transactions.transaction():
            self.events.append(
                event_type=events[-1].event_type,
                source=events[-1].source,
                actor_id=events[-1].actor_id,
                payload=events[-1].payload,
            )
        with self.assertRaises(ToolApprovalPersistenceError):
            self.store.get_by_id(approved.payload["approval_id"])
        with (
            self.assertRaises(ToolApprovalPersistenceError),
            self.transactions.transaction() as scope,
        ):
            self.store.rebuild_projection(scope=scope, approval_id=approved.payload["approval_id"])

    def test_consumption_needs_atomic_reservation_and_expiry_never_creates_a_move(self):
        self.create()
        approved = self.approve()
        consumed = approved.transition("consumed", expected_revision=2, now=NOW)
        with (
            self.assertRaisesRegex(ToolApprovalPersistenceError, "atomic_invocation"),
            self.transactions.transaction() as scope,
        ):
            self.store.compare_and_set(
                scope=scope, expected=approved, replacement=consumed, transitioned_at=NOW
            )
        expired = approved.transition("expired", expected_revision=2, now=DEADLINE)
        with self.transactions.transaction() as scope:
            self.assertEqual(
                self.store.compare_and_set(
                    scope=scope, expected=approved, replacement=expired, transitioned_at=DEADLINE
                ),
                expired,
            )
        self.assertEqual(len(self.runtime_store.list_moves_for_run(approved.payload["run_id"])), 1)

    def test_foreign_transaction_and_nonlive_model_parent_are_rejected(self):
        with self.transactions.transaction() as scope:
            pass
        with self.assertRaises(TransactionScopeError):
            self.store.create_prepared(scope=scope, approval=self.prepared)
        self.runtime.transition_run(
            run_id=self.prepared.payload["run_id"],
            state=RunState.CANCELLED,
            actor_id="local.node.operator",
        )
        with self.assertRaisesRegex(ToolApprovalPersistenceError, "parent_not_live"):
            self.create()
