"""Invocation history reads preserve coherent receipts and fresh durable dependencies."""

import sqlite3
import unittest
from contextlib import closing, contextmanager
from unittest.mock import patch

from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    OAuthResourceUseUnavailable,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
    ToolInvocationPersistenceError,
)
from branespace.data_layer.sqlite.substrate.events import store as event_store
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_EVENT_SOURCE,
    tool_invocation_dispatch_fact,
)
from tests.integration.agents.function_tools.admission import test_invocation_journal as fixture
from tests.integration.agents.function_tools.admission import (
    test_operation_approval_store as store_fixture,
)


class ScopedGrantReadbackContract:
    """Exercise the same protected grant reads on the selected native store."""


class ToolInvocationHistoryReuseTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.ToolInvocationJournalTests()
        self.f.addCleanup = self.addCleanup
        self.f.setUp()
        self.seal = self.f.reserve()
        self.record = self.f.journal.inspect(self.seal)
        self.identity = self.record.reservation.payload["invocation_id"]
        self.store = SQLiteToolInvocationStore(self.f.connection, transactions=self.f.transactions)

    def _malformed_dispatch(self):
        malformed = dict(
            tool_invocation_dispatch_fact(self.record.reservation, dispatched_at=fixture.NOW)
        )
        malformed["dispatched_at"] = "invalid-timestamp"
        return malformed

    def _append_dispatch(self, payload):
        self.f.events.append(
            event_type=TOOL_INVOCATION_DISPATCH_EVENT,
            source=TOOL_INVOCATION_EVENT_SOURCE,
            actor_id=self.record.reservation.approval.actor_id,
            payload=payload,
        )

    @contextmanager
    def assert_damaged_dispatch_rejected(self):
        # Simulate damaged canonical history beyond the normal append-time guard.
        with (
            patch.object(event_store, "project_resource_event", return_value=None),
            self.f.transactions.transaction(),
        ):
            yield
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get(self.identity)

    def test_normal_append_rejects_malformed_and_duplicate_dispatch(self):
        malformed = self._malformed_dispatch()
        with self.assertRaises(OAuthResourceUseUnavailable), self.f.transactions.transaction():
            self._append_dispatch(malformed)
        self.assertEqual(self.store.get(self.identity), self.record)
        dispatched = self.f.journal.mark_dispatch_started(self.seal)
        with self.assertRaises(OAuthResourceUseUnavailable), self.f.transactions.transaction():
            self._append_dispatch(dispatched.dispatch)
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

    def test_duplicate_canonical_lineage_is_not_hidden(self):
        dispatched = self.f.journal.mark_dispatch_started(self.seal)
        self.store.get(self.identity)
        with self.assert_damaged_dispatch_rejected():
            self._append_dispatch(dispatched.dispatch)


class PendingReviewRawInputsTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.ToolInvocationJournalTests()
        self.f.addCleanup = self.addCleanup
        self.f.setUp()

    @contextmanager
    def inputs(self, phase, *, grants=None):

        if grants is None:
            grants = (
                ScopedPermissionGrant(
                    "fixture.agent",
                    "model.infer",
                    RiskClass.HIGH,
                    "fixture.pending.v1",
                    "sha256:" + "0" * 64,
                ),
            )
        cursor = phase.session.transactions._storage_phase.observation.cursor
        with phase.session.pending_tool_approval_inputs(
            scope=phase.scope,
            job_id=self.f.parents["job_id"],
            run_id=self.f.parents["run_id"],
            profile_cursor=cursor,
            runtime_cursor=cursor,
            grants=grants,
        ) as inputs:
            yield inputs

    def available(self, store):
        return store.available_call_ordinal(**self.f.call_ordinal_inputs())

    def test_complete_model_prefix_is_not_truncated_at_the_raw_page_size(self):
        from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval

        with self.f.transactions.transaction() as scope:
            for _ in range(65):
                move = store_fixture.complete_move(
                    self.f.runtime,
                    scope,
                    self.f.parents["run_id"],
                    move_type="agent.run.model_inference.v1",
                    actor_id="fixture.operator",
                )
        self.f.prepared = ToolOperationApproval(
            self.f.prepared.payload | {"source_model_move_id": move.id}
        )
        expected = self.f.available_call_ordinal()
        with (
            self.f.run_storage.write("fixture.pending.long_prefix") as phase,
            self.inputs(phase) as inputs,
        ):
            self.assertIsNotNone(inputs)
            self.assertEqual(self.available(phase.session.tool_invocations), expected)
            self.assertEqual(len(inputs.history.moves()), 66)

    def test_foreign_runtime_reader_declines_before_any_raw_input(self):
        from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore

        with closing(sqlite3.connect(":memory:")) as connection:
            foreign = SQLiteRuntimeStore(connection)
        with (
            self.assertRaises(ToolInvocationPersistenceError),
            self.f.run_storage.write("fixture.pending.foreign") as phase,
        ):
            store = phase.session.tool_invocations
            store._runtime.list_moves_for_run = foreign.list_moves_for_run
            with self.inputs(phase) as inputs:
                self.assertIsNone(inputs)
                self.available(store)
