"""Delegated history reuse retains complete Run usage and parent dependencies."""

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.sqlite.agents.delegations import tool_invocations
from branespace.data_layer.sqlite.agents.delegations.tool_delegations import (
    ToolDelegationPersistenceError,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
)
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.delegation_records import (
    TOOL_DELEGATION_PUBLISHED_EVENT,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_EVENT_SOURCE,
    TOOL_INVOCATION_RESERVED_EVENT,
    ToolInvocationReservation,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_delegated_coordinator as fixture,
)


class DelegatedToolInvocationHistoryReuseTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.DelegatedTypedToolCoordinatorTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        result = self.f.execute()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.h = self.f.f.owner.harness
        events = self.h.events.list_events()
        reservations = [e for e in events if e.event_type == TOOL_INVOCATION_RESERVED_EVENT]
        publications = [e for e in events if e.event_type == TOOL_DELEGATION_PUBLISHED_EVENT]
        self.assertEqual(len(reservations), 1)
        self.assertEqual(len(publications), 1)
        self.reservation = ToolInvocationReservation.from_reserved_fact(reservations[0].payload)
        self.assertTrue(self.reservation.approval.delegated)
        self.identity = self.reservation.payload["invocation_id"]
        self.challenge_id = publications[0].payload["initial_challenge_id"]
        self.store = SQLiteToolInvocationStore(self.h.connection, transactions=self.h.transactions)
        tool_invocations._tool_get_memo.clear()
        self.addCleanup(tool_invocations._tool_get_memo.clear)

    def assert_dependency_reconstruction(self, change, reason):
        original = SQLiteToolInvocationStore._read
        reconstructions = []

        def reconstruct(store, identity, **kwargs):
            reconstructions.append(identity)
            return original(store, identity, **kwargs)

        with patch.object(SQLiteToolInvocationStore, "_read", reconstruct):
            first = self.store.get(self.identity)
            self.assertEqual(self.store.get(self.identity), first)
            self.assertEqual(reconstructions, [self.identity])
            change()
            with self.assertRaisesRegex(ToolDelegationPersistenceError, "^" + reason + "$"):
                self.store.get(self.identity)
            self.assertEqual(reconstructions, [self.identity, self.identity])

    def test_new_other_reservation_in_same_run_invalidates_cached_allowance_usage(self):
        def append_over_budget_reservation():
            # A distinct, closed reservation leaves the selected invocation's own
            # lineage unchanged. Its Run-wide allowance usage must still be read.
            approval = ToolOperationApproval(
                dict(self.reservation.approval.payload)
                | {"approval_id": str(uuid4()), "proposal_id": str(uuid4()), "call_ordinal": 2}
            )
            extra = ToolInvocationReservation(
                dict(self.reservation.payload)
                | {name: str(uuid4()) for name in ("invocation_id", "move_id", "nonce")}
                | {"approved_record": approval.payload}
            )
            with self.h.transactions.transaction():
                self.h.events.append(
                    event_type=TOOL_INVOCATION_RESERVED_EVENT,
                    source=TOOL_INVOCATION_EVENT_SOURCE,
                    actor_id=extra.approval.actor_id,
                    payload=extra.reserved_fact(),
                )

        self.assert_dependency_reconstruction(
            append_over_budget_reservation, "tool_allowance_count_exceeded"
        )

    def test_missing_parent_challenge_invalidates_cached_delegated_history(self):
        def remove_parent():
            with self.h.transactions.transaction():
                self.h.connection.execute(
                    "DELETE FROM agent_run_sequential_supervised_challenges WHERE challenge_id = ?",
                    (self.challenge_id,),
                )

        self.assert_dependency_reconstruction(remove_parent, "tool_allowance_challenge_missing")
