"""Real serial journal transactions; synthetic authority, no external effects."""

import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
    ToolInvocationJournalError,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.ports.tools.approvals import (
    ToolApprovalCompareAndSetError,
    ToolApprovalPersistenceError,
)
from branespace.kernel.ports.tools.invocations import ToolInvocationPersistenceError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.agents.function_tool_preparation.storage.fixture import drop_native_namespace
from tests.integration.agents.function_tools.admission import test_invocation_journal as existing
from tests.integration.agents.function_tools.admission import (
    test_operation_approval_store as approvals,
)
from tests.integration.substrate.persistence import test_conversation_storage as native


class SelectedJournalFixture:
    configure = existing.ToolInvocationJournalTests.configure
    observation = existing.ToolInvocationJournalTests.observation
    next_proposal = existing.ToolInvocationJournalTests.next_proposal
    create = approvals.ToolOperationApprovalStoreTests.create
    approve = existing.ToolInvocationJournalTests.approve
    approve_via_presenter = existing.ToolInvocationJournalTests.approve_via_presenter

    def arrange_runtime(self):
        self.storage = self.enterContext(self.provider.session())
        self.transactions = self.storage.transactions
        self.events, self.runtime_store = self.storage.events, self.storage.runtime
        self.runtime = RuntimeService(
            runtime=self.runtime_store, events=self.events, transactions=self.transactions
        )
        with self.storage.transaction() as scope:
            self.history = self.storage.history.current(scope=scope)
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
            for state in (MoveState.RUNNING, MoveState.COMPLETED):
                self.runtime.transition_move_in_current_transaction(
                    scope=scope, move_id=move.id, state=state, actor_id="local.node.operator"
                )
        self.parents = {
            "job_id": job.id,
            "run_id": run.id,
            "source_model_move_id": move.id,
            "worker_generation": approvals.OTHER_IDENTITY,
        }
        self.monotonic_now = 100.0
        self.store = self.storage.tool_approvals

    def arrange(self):
        self.arrange_runtime()
        self.configure()

    def currentness(self, scope, approval):
        self.storage.require_participants(scope)
        self.storage.history.require_current(self.history, scope=scope)

    def new_journal(self, *, require_settlement_current=None):
        return FunctionToolInvocationJournal(
            storage=self.storage,
            expected_history=self.history,
            bindings=self.bindings,
            limits=self.limits,
            run_id=self.parents["run_id"],
            worker_generation=self.parents["worker_generation"],
            requirements=(self.requirement,),
            agent_use_scopes=(existing.tool_scope(self.bindings),),
            leaf_scopes=(
                (
                    self.prepared.payload["leaf_scope_schema_id"],
                    self.prepared.payload["leaf_scope_digest"],
                ),
            ),
            model_scope=existing.model_scope(self.bindings),
            require_current=self.currentness,
            require_settlement_current=require_settlement_current,
            utc_now=lambda: datetime.fromisoformat(existing.NOW),
            monotonic_now=lambda: self.monotonic_now,
        )

    def reserve(self):
        return self.journal.reserve(approval=self.approve(), arguments=existing.ARGUMENTS)

    def records(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            return reader.tool_invocations.list_for_run(self.parents["run_id"])


class SelectedJournalContract(SelectedJournalFixture):
    def test_signed_approval_reservation_dispatch_settlement_and_restart(self):
        self.arrange()
        approved = self.approve_via_presenter()
        seal = self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        reserved = self.journal.inspect(seal)
        self.assertEqual(
            self.store.get_by_id(approved.payload["approval_id"]).payload["state"], "consumed"
        )
        self.assertIsNone(reserved.dispatch)
        dispatched = self.journal.mark_dispatch_started(seal)
        self.assertEqual(dispatched.revision, 2)
        settled = self.journal.settle(
            seal, observation=self.observation(success=True), result_bytes=19
        )
        self.assertEqual(settled.revision, 3)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                reader.tool_invocations.get(reserved.reservation.payload["invocation_id"]), settled
            )
            self.assertEqual(
                reader.tool_invocations.list_for_run(self.parents["run_id"]), (settled,)
            )
            self.assertEqual(
                [m.state for m in reader.runtime.list_moves_for_run(self.parents["run_id"])],
                [MoveState.COMPLETED, MoveState.COMPLETED],
            )
            payloads = json.dumps(
                [to_json_compatible(event.payload) for event in reader.events.list_events()]
            )
            self.assertNotIn("private-request-marker", payloads)
            self.assertNotIn('"arguments"', payloads)

    def test_unknown_dispatch_survives_restart_without_replay_or_fabricated_settlement(self):
        self.arrange()
        seal = self.reserve()
        original = self.storage.transaction

        @contextmanager
        def lost_ack():
            with original() as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        with (
            patch.object(self.storage, "transaction", lost_ack),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self.journal.mark_dispatch_started(seal)
        (persisted,) = self.records()
        self.assertIsNotNone(persisted.dispatch)
        self.assertIsNone(persisted.settlement)
        self.assertEqual(persisted.move.state, MoveState.RUNNING)
        with self.assertRaises(ToolInvocationJournalError):
            self.journal.mark_dispatch_started(seal)
        with self.assertRaisesRegex(ToolInvocationJournalError, "absence_unproven"):
            self.journal.require_not_dispatched(seal)
        with self.assertRaises(ToolInvocationPersistenceError):
            self.journal.settle(seal, observation=self.observation(stage="dispatch"))
        self.assertEqual(self.records(), (persisted,))

    def test_unknown_reservation_consumes_one_approval_but_grants_no_live_seal(self):
        self.arrange()
        approved = self.approve()
        with (
            patch.object(self.journal, "_read_record", side_effect=RuntimeError("lost readback")),
            self.assertRaises(RuntimeError),
        ):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        (persisted,) = self.records()
        self.assertIsNone(persisted.dispatch)
        self.assertEqual(
            self.store.get_by_id(approved.payload["approval_id"]).payload["state"], "consumed"
        )
        with self.assertRaises(ToolInvocationJournalError):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.records(), (persisted,))

    def test_unknown_settlement_keeps_one_fact_and_cannot_retry(self):
        self.arrange()
        seal = self.reserve()
        self.journal.mark_dispatch_started(seal)
        with (
            patch.object(self.journal, "_read_record", side_effect=RuntimeError("lost readback")),
            self.assertRaises(RuntimeError),
        ):
            self.journal.settle(seal, observation=self.observation(success=True), result_bytes=19)
        (persisted,) = self.records()
        self.assertEqual(persisted.settlement["settlement"], "succeeded")
        self.assertEqual(persisted.move.state, MoveState.COMPLETED)
        with self.assertRaises(ToolInvocationJournalError):
            self.journal.settle(seal, observation=self.observation(success=True), result_bytes=19)
        self.assertEqual(self.records(), (persisted,))

    def test_reservation_failure_rolls_back_approval_move_budget_and_events(self):
        self.arrange()
        approved = self.approve()
        before = tuple(self.events.list_events())
        with (
            patch.object(
                self.storage.tool_invocations._relations,
                "create_relation",
                side_effect=self.database_error("private database detail"),
            ),
            self.assertRaisesRegex(
                ToolInvocationPersistenceError, "^tool_invocation_persistence_unavailable$"
            ),
        ):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.events.list_events(), before)
        self.assertEqual(self.store.get_by_id(approved.payload["approval_id"]), approved)
        self.assertEqual(len(self.runtime_store.list_moves_for_run(self.parents["run_id"])), 1)
        self.assertEqual(self.records(), ())

    def test_projection_failure_preserves_outer_writer_and_exact_retry(self):
        self.arrange()
        before = tuple(self.events.list_events())
        with self.storage.transaction() as scope:
            with (
                patch.object(
                    self.store,
                    "_insert_projection",
                    side_effect=self.database_error("private database detail"),
                ),
                self.assertRaisesRegex(
                    ToolApprovalPersistenceError, "^approval_persistence_unavailable$"
                ),
            ):
                self.store.create_prepared(scope=scope, approval=self.prepared)
            self.assertEqual(self.events.list_events(), before)
            self.assertIsNone(self.storage.branes.get_brane(self.prepared.payload["approval_id"]))
            self.assertEqual(
                self.store.create_prepared(scope=scope, approval=self.prepared), self.prepared
            )
        self.assertEqual(self.store.get_by_id(self.prepared.payload["approval_id"]), self.prepared)

    def test_stale_approval_loses_without_additional_canonical_fact(self):
        self.arrange()
        self.create()
        with self.reopen().session() as other:
            stale = other.tool_approvals.get_by_id(self.prepared.payload["approval_id"])
            approved = approvals.ToolOperationApprovalStoreTests.approve(self)
            before = tuple(self.events.list_events())
            with self.assertRaises(ToolApprovalCompareAndSetError), other.transaction() as scope:
                other.tool_approvals.compare_and_set(
                    scope=scope,
                    expected=stale,
                    replacement=stale.transition(
                        "invalidated", expected_revision=1, now=existing.NOW
                    ),
                    transitioned_at=existing.NOW,
                )
            self.assertEqual(other.tool_approvals.get_by_id(stale.payload["approval_id"]), approved)
        self.assertEqual(self.events.list_events(), before)

    def test_foreign_scope_cannot_mutate_approval(self):
        self.arrange()
        with (
            self.reopen().session() as other,
            self.storage.transaction() as scope,
            self.assertRaises(TransactionScopeError),
        ):
            other.tool_approvals.create_prepared(scope=scope, approval=self.prepared)
        self.assertIsNone(self.store.get_by_id(self.prepared.payload["approval_id"]))

    def test_foreign_history_is_rejected_at_construction_and_before_reservation(self):
        self.arrange()
        approved = self.approve()
        before = tuple(self.events.list_events())
        self.history = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with self.assertRaises(CoreStorageUnavailable):
            self.new_journal()
        # The retained journal pin, independently of the caller's authority callback.
        self.journal._history = self.history
        with self.assertRaises(CoreStorageUnavailable):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.events.list_events(), before)

    def test_changed_session_participant_cannot_mix_stores_under_one_writer(self):
        self.arrange()
        approved = self.approve()
        before = tuple(self.events.list_events())
        with (
            self.reopen().session() as other,
            patch.object(self.storage, "tool_invocations", other.tool_invocations),
            self.assertRaises((TransactionScopeError, ToolInvocationJournalError)),
        ):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.events.list_events(), before)
        self.assertEqual(self.records(), ())

    def test_call_budget_is_consumed_only_by_exact_atomic_reservation(self):
        self.arrange()
        self.configure(maximum_calls=1)
        seal = self.reserve()
        self.journal.settle(seal, observation=self.observation(stage="dispatch"))
        self.next_proposal()
        approved = self.approve()
        before = tuple(self.events.list_events())
        with self.assertRaisesRegex(ToolInvocationPersistenceError, "budget_exhausted"):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.events.list_events(), before)
        self.assertEqual(self.store.get_by_id(approved.payload["approval_id"]), approved)

    def test_deadline_cannot_be_extended_by_wall_clock_rollback(self):
        self.arrange()
        seal = self.reserve()
        self.monotonic_now += 180
        before = tuple(self.events.list_events())
        with (
            patch.object(self.journal, "_now", return_value=existing.ISSUED),
            self.assertRaisesRegex(ToolInvocationJournalError, "deadline_expired"),
        ):
            self.journal.mark_dispatch_started(seal)
        self.assertEqual(self.events.list_events(), before)
        self.assertIsNone(self.records()[0].dispatch)

    def test_projection_rebuild_preserves_canonical_approval_without_new_authority(self):
        self.arrange()
        approved = self.approve()
        before = tuple(self.events.list_events())
        with self.storage.transaction():
            self.storage._connection.execute("DELETE FROM agent_tool_operation_approvals")
        with self.assertRaisesRegex(ToolApprovalPersistenceError, "projection_missing"):
            self.store.get_by_id(approved.payload["approval_id"])
        with self.storage.transaction() as scope:
            rebuilt = self.store.rebuild_projection(
                scope=scope, approval_id=approved.payload["approval_id"]
            )
        self.assertEqual(rebuilt, approved)
        self.assertEqual(self.events.list_events(), before)
        self.assertEqual(len(self.runtime_store.list_moves_for_run(self.parents["run_id"])), 1)

    def test_corrupt_projection_does_not_replace_canonical_approval(self):
        self.arrange()
        approved = self.approve()
        before = tuple(self.events.list_events())
        with self.storage.transaction():
            self.storage._connection.execute(
                "UPDATE agent_tool_operation_approvals SET record_digest='sha256:" + "f" * 64 + "'"
            )
        with self.assertRaisesRegex(ToolApprovalPersistenceError, "projection_mismatch"):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.events.list_events(), before)
        self.assertEqual(len(self.runtime_store.list_moves_for_run(self.parents["run_id"])), 1)

    def test_remote_channel_record_rebuild_and_exact_source_event_are_metadata_only(self):
        from branespace.kernel.domain.governance.remote_channels import RemoteRouteBinding
        from branespace.kernel.domain.tools.agent.authority.approvals import (
            TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID,
            ToolOperationApproval,
        )

        self.arrange()
        route = RemoteRouteBinding(
            approvals.OTHER_IDENTITY,
            2,
            approvals.OTHER_IDENTITY,
            "channel.example",
            approvals.DIGEST,
            "private-account",
            "private-chat",
            "private-participant",
            approvals.OTHER_IDENTITY,
            "profile.example",
            approvals.DIGEST,
        )
        remote = ToolOperationApproval(
            self.prepared.payload
            | {
                "schema_id": TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID,
                "presenter_origin": "remote.channel",
                "remote_channel": route.approval_context(approvals.OTHER_IDENTITY),
            }
        )
        with self.storage.transaction() as scope:
            self.store.create_prepared(scope=scope, approval=remote)
        prepared_event = self.store.source_event_id(remote)
        approved = remote.transition(
            "approved",
            expected_revision=1,
            now=existing.NOW,
            presenter_decision_proof_digest=approvals.DIGEST,
        )
        with self.storage.transaction() as scope:
            self.store.compare_and_set(
                scope=scope, expected=remote, replacement=approved, transitioned_at=existing.NOW
            )
        approved_event = self.store.source_event_id(approved)
        self.assertNotEqual(prepared_event, approved_event)
        self.assertEqual(self.events.get_event(approved_event).actor_id, route.actor_id)
        with self.assertRaises(ToolApprovalCompareAndSetError):
            self.store.source_event_id(remote)
        before = self.events.list_events()
        with self.storage.transaction():
            self.storage._connection.execute("DELETE FROM agent_tool_operation_approvals")
        with self.assertRaisesRegex(ToolApprovalPersistenceError, "projection_missing"):
            self.store.source_event_id(approved)
        with self.storage.transaction() as scope:
            rebuilt = self.store.rebuild_projection(
                scope=scope, approval_id=approved.payload["approval_id"]
            )
        self.assertEqual(rebuilt, approved)
        self.assertEqual(self.store.source_event_id(rebuilt), approved_event)
        self.assertEqual(self.events.list_events(), before)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(
                storage.tool_approvals.get_by_id(approved.payload["approval_id"]), approved
            )
            self.assertEqual(storage.tool_invocations.list_for_run(self.parents["run_id"]), ())
        self.assertEqual(len(self.runtime_store.list_moves_for_run(self.parents["run_id"])), 1)


class SQLiteJournalTests(SelectedJournalContract, unittest.TestCase):
    def setUp(self):
        import sqlite3

        self.database_error = sqlite3.OperationalError
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        initialize_selected_core(self.home)
        self.provider = self.reopen()

    def reopen(self):
        return select_core_storage(self.home).conversation_storage()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLJournalTests(SelectedJournalContract, unittest.TestCase):
    def setUp(self):
        from psycopg import Error

        self.database_error = Error
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(drop_native_namespace, self.destination)

    reopen = native.PostgreSQLConversationStorageTests.reopen

    def test_actual_native_lineage_queries_use_their_identity_indexes(self):
        self.arrange()
        seal = self.reserve()
        record = self.journal.inspect(seal)
        connection = self.storage._connection
        queries = []

        class ReadRecorder:
            def __getattr__(self, name):
                return getattr(connection, name)

            def execute(self, statement, parameters=()):
                queries.append((statement, parameters))
                return connection.execute(statement, parameters)

        with self.storage.read_snapshot():
            connection.execute("SET LOCAL enable_seqscan = off")
            for store, operation, expected_index in (
                (
                    self.storage.tool_invocations,
                    lambda: self.storage.tool_invocations.get(
                        record.reservation.payload["invocation_id"]
                    ),
                    "agent_tool_invocation_event_lineage",
                ),
                (
                    self.store,
                    lambda: self.store.get_by_id(self.prepared.payload["approval_id"]),
                    "agent_tool_approval_event_lineage",
                ),
            ):
                queries.clear()
                with patch.object(store, "_connection", ReadRecorder()):
                    self.assertIsNotNone(operation())
                statement, parameters = queries[0]
                plan = connection.execute(
                    "EXPLAIN (FORMAT JSON) " + statement, parameters
                ).fetchone()
                self.assertIn(expected_index, json.dumps(plan))
