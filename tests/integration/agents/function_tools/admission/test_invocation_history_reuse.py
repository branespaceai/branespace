"""Invocation history reads preserve coherent receipts and fresh durable dependencies."""

import sqlite3
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.authorization_journal.resource.resource_custody import (
    OAuthResourceUseUnavailable,
)
from branespace.data_layer.sqlite.agents.delegations.remembered_approvals import (
    RememberedToolApprovalUnavailable,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
    ToolInvocationPersistenceError,
)
from branespace.data_layer.sqlite.agents.delegations.tool_operation_approvals import (
    ToolApprovalPersistenceError,
)
from branespace.data_layer.sqlite.substrate.events import store as event_store
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_EVENT_SOURCE,
    tool_invocation_dispatch_fact,
)
from tests.integration.agents.function_tools.admission import test_invocation_journal as fixture
from tests.integration.agents.function_tools.admission import (
    test_typed_remembered_approval_store as remembered_fixture,
)


class ToolInvocationHistoryReuseTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.ToolInvocationJournalTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.seal = self.f.reserve()
        self.record = self.f.journal.inspect(self.seal)
        self.identity = self.record.reservation.payload["invocation_id"]
        self.store = SQLiteToolInvocationStore(self.f.connection, transactions=self.f.transactions)

    def test_each_history_read_owns_a_fresh_snapshot_and_one_combined_receipt(self):
        observations = []
        records = []
        for _ in range(2):
            statements = []
            self.f.connection.set_trace_callback(statements.append)
            try:
                records.append(self.store.get(self.identity))
            finally:
                self.f.connection.set_trace_callback(None)
            self.assertEqual(statements[0], "BEGIN")
            self.assertEqual(statements[-1], "ROLLBACK")
            receipts = [sql for sql in statements if "inv_read_invocation AS (" in sql]
            self.assertEqual(len(receipts), 1)
            observations.append(receipts[0])
        self.assertEqual(records[0], records[1])
        self.assertIsNot(records[0], records[1])
        self.assertEqual(observations[0], observations[1])
        self.assertFalse(self.f.connection.in_transaction)

    def test_dispatch_and_settlement_are_fresh_and_mutations_do_not_use_reuse(self):
        self.assertEqual(self.store.get(self.identity).revision, 1)
        self.f.journal.mark_dispatch_started(self.seal)
        self.assertEqual(self.store.get(self.identity).revision, 2)
        self.f.journal.settle(
            self.seal, observation=self.f.observation(success=True), result_bytes=0
        )
        result = self.store.get(self.identity)
        self.assertEqual(result.revision, 3)
        self.assertEqual(result.settlement["settlement"], "succeeded")
        self.assertIs(result.move.state, MoveState.COMPLETED)

    def test_invalid_identity_keeps_the_closed_persistence_error(self):
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get("not-a-correlation-id")

    def test_actual_lineage_read_uses_its_existing_identity_index(self):
        reads = []
        self.f.connection.set_trace_callback(reads.append)
        try:
            self.assertEqual(self.store.get(self.identity), self.record)
        finally:
            self.f.connection.set_trace_callback(None)
        (sql,) = [sql for sql in reads if "inv_read_invocation AS (" in sql]
        plan = self.f.connection.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
        self.assertTrue(
            any("agent_tool_invocation_event_lineage" in row["detail"] for row in plan),
            [row["detail"] for row in plan],
        )

    def test_malformed_canonical_lineage_is_not_hidden(self):
        self.store.get(self.identity)
        malformed = dict(
            tool_invocation_dispatch_fact(self.record.reservation, dispatched_at=fixture.NOW)
        )
        malformed["dispatched_at"] = "invalid-timestamp"
        # Simulate damaged canonical history beyond the normal append-time guard.
        with (patch.object(event_store, "project_resource_event", return_value=None),
              self.f.transactions.transaction()):
            self.f.events.append(
                event_type=TOOL_INVOCATION_DISPATCH_EVENT,
                source=TOOL_INVOCATION_EVENT_SOURCE,
                actor_id=self.record.reservation.approval.actor_id,
                payload=malformed,
            )
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get(self.identity)

    def test_normal_append_rejects_malformed_and_duplicate_dispatch(self):
        malformed = dict(
            tool_invocation_dispatch_fact(self.record.reservation, dispatched_at=fixture.NOW)
        )
        malformed["dispatched_at"] = "invalid-timestamp"
        with self.assertRaises(OAuthResourceUseUnavailable), self.f.transactions.transaction():
            self.f.events.append(
                event_type=TOOL_INVOCATION_DISPATCH_EVENT,
                source=TOOL_INVOCATION_EVENT_SOURCE,
                actor_id=self.record.reservation.approval.actor_id,
                payload=malformed,
            )
        self.assertEqual(self.store.get(self.identity), self.record)
        dispatched = self.f.journal.mark_dispatch_started(self.seal)
        with self.assertRaises(OAuthResourceUseUnavailable), self.f.transactions.transaction():
            self.f.events.append(
                event_type=TOOL_INVOCATION_DISPATCH_EVENT,
                source=TOOL_INVOCATION_EVENT_SOURCE,
                actor_id=self.record.reservation.approval.actor_id,
                payload=dispatched.dispatch,
            )
        self.assertEqual(self.store.get(self.identity), dispatched)

    def test_rolled_back_warm_dispatch_is_not_reused(self):
        self.assertEqual(self.store.get(self.identity).revision, 1)
        with (
            self.assertRaisesRegex(RuntimeError, "fixture rollback"),
            self.f.transactions.transaction() as scope,
        ):
            self.store.mark_dispatch_started(
                scope=scope, expected=self.record, dispatched_at=fixture.NOW
            )
            self.assertEqual(self.store.get(self.identity).revision, 2)
            raise RuntimeError("fixture rollback")
        self.assertEqual(self.store.get(self.identity).revision, 1)

    def test_same_identity_in_another_database_renews_all_its_rows(self):
        self.store.get(self.identity)
        with closing(sqlite3.connect(self.f.home / "copy.sqlite3", isolation_level=None)) as other:
            other.row_factory = sqlite3.Row
            self.f.connection.backup(other)
            other.execute(
                "UPDATE agent_tool_operation_approvals SET record_digest = ? WHERE approval_id = ?",
                ("sha256:" + "e" * 64, self.f.prepared.payload["approval_id"]),
            )
            store = SQLiteToolInvocationStore(other, transactions=SQLiteUnitOfWork(other))
            with self.assertRaises(ToolApprovalPersistenceError):
                store.get(self.identity)
        self.assertEqual(self.store.get(self.identity), self.record)

    def test_changed_consumed_approval_projection_is_not_hidden(self):
        self.store.get(self.identity)
        self.f.connection.execute(
            "UPDATE agent_tool_operation_approvals SET record_digest = ? WHERE approval_id = ?",
            ("sha256:" + "f" * 64, self.f.prepared.payload["approval_id"]),
        )
        with self.assertRaises(ToolApprovalPersistenceError):
            self.store.get(self.identity)

    def test_changed_move_state_is_not_hidden(self):
        self.store.get(self.identity)
        self.f.connection.execute(
            "UPDATE moves SET state = 'completed' WHERE id = ?", (self.record.move.id,)
        )
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get(self.identity)

    def test_missing_causal_relation_is_not_hidden(self):
        self.store.get(self.identity)
        self.f.connection.execute(
            "DELETE FROM relation_participants WHERE relation_id = ?", (self.identity,)
        )
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get(self.identity)

    def test_duplicate_canonical_lineage_is_not_hidden(self):
        dispatched = self.f.journal.mark_dispatch_started(self.seal)
        self.store.get(self.identity)
        # Simulate damaged canonical history beyond the normal append-time guard.
        with (patch.object(event_store, "project_resource_event", return_value=None),
              self.f.transactions.transaction()):
            self.f.events.append(
                event_type=TOOL_INVOCATION_DISPATCH_EVENT,
                source=TOOL_INVOCATION_EVENT_SOURCE,
                actor_id=self.record.reservation.approval.actor_id,
                payload=dispatched.dispatch,
            )
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get(self.identity)

    def test_returned_graph_cannot_mutate_retained_history(self):
        first = self.store.get(self.identity)
        object.__setattr__(first.move, "state", MoveState.COMPLETED)
        object.__setattr__(first, "dispatch", {"private_fixture": "changed"})
        second = self.store.get(self.identity)
        self.assertIs(second.move.state, MoveState.RUNNING)
        self.assertIsNone(second.dispatch)
        object.__setattr__(second.reservation, "payload", {})
        self.assertEqual(self.store.get(self.identity), self.record)

    def test_custom_nested_reader_falls_back_without_being_replaced(self):
        self.store.get(self.identity)
        original = self.store._approvals.get_by_id
        calls = []

        def read(approval_id):
            calls.append(approval_id)
            return original(approval_id)

        self.store._approvals = SimpleNamespace(get_by_id=read)
        self.assertEqual(self.store.get(self.identity), self.record)
        self.assertEqual(self.store.get(self.identity), self.record)
        self.assertEqual(calls, [self.f.prepared.payload["approval_id"]] * 2)

    def test_custom_connection_falls_back_and_existing_writer_remains_owned(self):
        class CustomConnection(sqlite3.Connection):
            pass

        original = SQLiteToolInvocationStore._read
        reconstructions = []

        def reconstruct(store, identity, **kwargs):
            reconstructions.append(identity)
            return original(store, identity, **kwargs)

        with closing(
            sqlite3.connect(self.f.path, isolation_level=None, factory=CustomConnection)
        ) as database:
            database.row_factory = sqlite3.Row
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteToolInvocationStore(database, transactions=transactions)
            with patch.object(SQLiteToolInvocationStore, "_read", reconstruct):
                self.assertEqual(store.get(self.identity), self.record)
                self.assertEqual(store.get(self.identity), self.record)
            self.assertEqual(reconstructions, [self.identity] * 2)
        with self.f.transactions.transaction():
            self.assertEqual(self.store.get(self.identity), self.record)
            self.assertTrue(self.f.connection.in_transaction)
        self.assertFalse(self.f.connection.in_transaction)


class DerivedToolInvocationHistoryReuseTests(unittest.TestCase):
    def test_remembered_approval_brane_is_a_fresh_dependency(self):
        builder = remembered_fixture.TypedRememberedApprovalStoreTests()
        self.addCleanup(builder.doCleanups)
        f, _ = builder.configure()
        consent = builder.first_consent(f)
        approved = builder.next_derived(f, consent)
        seal = f.journal.reserve(approval=approved, arguments=fixture.ARGUMENTS)
        record = f.journal.inspect(seal)
        store = SQLiteToolInvocationStore(f.connection, transactions=f.transactions)
        identity = record.reservation.payload["invocation_id"]
        self.assertEqual(store.get(identity), record)
        self.assertEqual(store.get(identity), record)
        f.connection.execute(
            "DELETE FROM branes WHERE id = ?", (consent.payload["consent_id"],)
        )
        with self.assertRaises(RememberedToolApprovalUnavailable):
            store.get(identity)


class SelectedInvocationReceiptTests(unittest.TestCase):
    """Use the selected storage composition exercised by the production journal."""

    def setUp(self):
        from branespace.data_layer.sqlite.database.manager import (
            connect_existing_database,
            database_path,
        )
        from tests.integration.agents.function_tools.storage.test_journal import SQLiteJournalTests

        self.owner = SQLiteJournalTests()
        self.owner.setUp()
        self.addCleanup(self.owner.doCleanups)
        self.owner.arrange()
        seal = self.owner.reserve()
        self.record = self.owner.journal.inspect(seal)
        self.identity = self.record.reservation.payload["invocation_id"]
        self.connection = connect_existing_database(database_path(self.owner.home))
        self.addCleanup(self.connection.close)
        self.store = SQLiteToolInvocationStore(self.connection, transactions=SQLiteUnitOfWork(self.connection))

    def test_native_receipt_acquires_lineage_and_all_dependencies_in_one_read(self):
        statements = []
        self.connection.set_trace_callback(statements.append)
        try:
            self.assertEqual(self.store.get(self.identity), self.record)
        finally:
            self.connection.set_trace_callback(None)
        reads = [sql for sql in statements if sql.lstrip().startswith(("SELECT", "WITH"))]
        self.assertEqual(len(reads), 1)

    def test_caught_projection_failure_cannot_commit_a_fixed_dispatch_prefix(self):
        from branespace.data_layer.sqlite.substrate.events import store as events
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError
        from branespace.kernel.ports.tools.invocation_commands import ToolInvocationDispatchCommand

        before = self.owner.event_rows()
        command = ToolInvocationDispatchCommand.capture(self.owner.history, self.record,
            dispatched_at=self.record.reservation.payload["issued_at"])
        original_project, original_append = events.project_resource_event, events.SQLiteEventStore.append
        captured = []

        def project(connection, event, **options):
            original_project(connection, event, **options)
            if event.event_type == TOOL_INVOCATION_DISPATCH_EVENT:
                captured.append(event)
                raise RuntimeError("fixture failed after projecting canonical append")

        def swallow(owner, **values):
            try:
                return original_append(owner, **values)
            except RuntimeError:
                return captured[-1]

        with (patch.object(events, "project_resource_event", project),
              patch.object(events.SQLiteEventStore, "append", swallow),
              self.assertRaises(TransactionScopeError),
              self.owner.run_storage.write("fixture_caught_projection") as phase,
              self.assertRaises(TransactionScopeError)):
            phase.session.tool_invocations.apply_command(command, scope=phase.scope)
        self.assertEqual(len(captured), 1)
        self.assertEqual(self.owner.event_rows(), before)
        self.assertEqual(self.store.get(self.identity), self.record)

    def test_joint_receipt_rejects_an_extra_causal_participant(self):
        event = self.owner.event_rows()[0]
        self.connection.execute(
            "INSERT INTO relation_participants(relation_id,role,target_type,target_id,position) "
            "VALUES(?, 'extra', 'event', ?, 7)", (self.identity, event.id),
        )
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get(self.identity)

    def test_joint_receipt_rejects_each_changed_dependency(self):
        changes = (
            ("UPDATE agent_tool_operation_approvals SET record_digest=? WHERE approval_id=?",
             ("sha256:" + "f" * 64, self.record.reservation.approval.payload["approval_id"])),
            ("UPDATE moves SET state='completed' WHERE id=?", (self.record.move.id,)),
            ("DELETE FROM relation_participants WHERE relation_id=?", (self.identity,)),
            ("UPDATE branes SET brane_type='fixture.changed' WHERE id=?",
             (self.record.reservation.approval.payload["approval_id"],)),
        )
        for sql, parameters in changes:
            with self.subTest(sql=sql):
                self.connection.execute("SAVEPOINT corrupt_receipt")
                try:
                    self.connection.execute(sql, parameters)
                    with self.assertRaises((ToolInvocationPersistenceError, ToolApprovalPersistenceError)):
                        self.store.get(self.identity)
                finally:
                    self.connection.execute("ROLLBACK TO SAVEPOINT corrupt_receipt")
                    self.connection.execute("RELEASE SAVEPOINT corrupt_receipt")
                self.assertEqual(self.store.get(self.identity), self.record)

    def test_joint_receipt_preserves_a_custom_approval_reader(self):
        original, calls = self.store._approvals.get_by_id, []

        def read(identity):
            calls.append(identity)
            return original(identity)

        self.store._approvals = SimpleNamespace(get_by_id=read)
        self.assertEqual(self.store.get(self.identity), self.record)
        self.assertEqual(calls, [self.record.reservation.approval.payload["approval_id"]])
