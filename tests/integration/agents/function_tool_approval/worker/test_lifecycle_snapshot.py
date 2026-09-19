"""Frozen actual function-tool Move custody for aggregate Run terminalization."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveLifecycleSnapshot,
    SequentialMoveOutcomeUnknown,
)
from branespace.app.services.governance.connections.network.policy import (
    RemoteNetworkPolicyUnavailable,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from tests.integration.agents.function_tool_approval.worker import test_host_session as host_fixture
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)
from tests.support.extensions.mcp_gateway import reply


class FunctionToolLifecycleSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.h = host_fixture.FunctionToolWorkerHostSessionTests()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.f, self.host = self.h.f, self.h.host

    def run_worker(self):
        self.host.mark_worker_execution_started()
        try:
            return self.f.worker.execute(semantic_input=self.f.semantic, host_callbacks=self.host)
        finally:
            self.host.mark_worker_execution_returned()

    def test_frozen_host_preserves_completed_model_tool_model_prefix(self):
        self.h.execute()
        self.f.worker.close()
        snapshot = self.host.freeze()
        self.assertIs(type(snapshot), SequentialMoveLifecycleSnapshot)
        self.assertIs(snapshot, self.host.freeze())
        self.assertEqual(
            [record.role.value for record in snapshot.records],
            ["model_inference", "tool_invocation", "model_inference"],
        )
        self.assertEqual(snapshot.callback_attempt_count, 3)
        self.assertEqual(snapshot.callback_return_count, 3)
        self.assertEqual(snapshot.completed_move_count, 3)
        self.assertFalse(snapshot.outcome_unknown or snapshot.poisoned)
        self.assertEqual(
            tuple(record.move for record in snapshot.records),
            self.f.h.store.list_moves_for_run(self.f.h.run.id),
        )
        tool = snapshot.records[1]
        self.assertIs(tool.move.state, MoveState.COMPLETED)
        self.assertEqual(tool.terminal.relation_id, tool.move.payload["invocation_id"])
        events = self.f.h.events
        self.assertEqual(
            events.get_event(tool.intent.intent_event_id).event_type,
            "kernel.agent_tool.invocation.reserved",
        )
        self.assertEqual(
            events.get_event(tool.terminal.terminal_event_ids[0]).event_type,
            "kernel.agent_tool.invocation.settled",
        )
        self.assertNotIn("private", repr(snapshot))
        self.assertFalse(self.f.h.custody._transcript or self.f.h.custody._results)
        # Snapshot creation cannot manufacture a terminal Job or Run.
        self.assertIs(self.f.h.store.get_job(self.f.h.job.id).state, JobState.RUNNING)
        self.assertIs(self.f.h.store.get_run(self.f.h.run.id).state, RunState.RUNNING)

    def test_known_failed_tool_settlement_remains_a_completed_move(self):
        with patch.object(
            self.f.executor._network, "require_current", side_effect=RemoteNetworkPolicyUnavailable
        ):
            result, _, seen = self.h.execute()
        self.assertEqual(seen, [])
        self.assertEqual(result.text_outputs, (worker_fixture.FINAL["assistant_text"],))
        self.f.worker.close()
        snapshot = self.host.freeze()
        self.assertEqual(snapshot.completed_move_count, 3)
        self.assertIsNone(snapshot.failed_tail)
        self.assertFalse(snapshot.poisoned or snapshot.outcome_unknown)
        tool = snapshot.records[1]
        settlement = self.f.h.events.get_event(tool.terminal.terminal_event_ids[0])
        self.assertEqual(settlement.payload["settlement"], "failed")
        self.assertEqual(settlement.payload["effect_certainty"], "no_effect")

    def test_unresolved_remote_effect_preserves_one_running_tool_and_no_settlement(self):
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.h.execute(behavior=lambda body, _: reply(body, {"isError": True, "content": []}))
        snapshot = self.host.freeze()
        self.assertTrue(snapshot.outcome_unknown and snapshot.poisoned)
        self.assertEqual((snapshot.callback_attempt_count, snapshot.callback_return_count), (2, 1))
        self.assertEqual(snapshot.completed_move_count, 1)
        self.assertIs(snapshot.active_move.state, MoveState.RUNNING)
        self.assertEqual(snapshot.active_move.move_type, "agent.run.tool_invocation.v1")
        self.assertIsNone(snapshot.records[-1].terminal)
        record = self.f.journal._records[snapshot.active_move.payload["invocation_id"]]
        self.assertIsNotNone(record.dispatch_event_id)
        self.assertIsNone(record.settlement_event_id)
        self.assertIs(self.f.h.store.get_run(self.f.h.run.id).state, RunState.RUNNING)

    def test_invalid_model_result_keeps_its_run_fatal_failed_tail(self):
        self.f.responses = [worker_fixture.FINAL | {"unexpected": "private invalid result"}]
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.run_worker()
        snapshot = self.host.freeze()
        self.assertTrue(snapshot.poisoned)
        self.assertFalse(snapshot.outcome_unknown)
        self.assertEqual((snapshot.callback_attempt_count, snapshot.callback_return_count), (1, 0))
        self.assertIs(snapshot.failed_tail.state, MoveState.FAILED)
        self.assertEqual(snapshot.failed_tail.move_type, "agent.run.model_inference.v1")
        self.assertIsNone(snapshot.records[0].terminal.relation_id)
        self.assertNotIn("private invalid result", repr(snapshot))

    def test_lost_model_settlement_ack_is_not_repaired_by_freeze_readback(self):
        readback = self.f.h.moves._require_snapshot

        def lose(moves, parents):
            if moves and moves[-1].state is MoveState.COMPLETED:
                raise RuntimeError("synthetic lost model settlement acknowledgement")
            return readback(moves, parents)

        with (
            patch.object(self.f.h.moves, "_require_snapshot", side_effect=lose),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.run_worker()
        self.assertIs(
            self.f.h.store.list_moves_for_run(self.f.h.run.id)[0].state, MoveState.COMPLETED
        )
        self.assertIs(self.f.h.moves._records[0].move.state, MoveState.RUNNING)
        with self.assertRaises(SequentialMoveOutcomeUnknown):
            self.host.freeze()
        self.assertFalse(self.host.relevant_effect_outcomes_are_known())
        self.assertIsNone(self.host._lifecycle_snapshot)
        self.assertTrue(self.host.freeze_callbacks().no_active_callback)

    def test_lost_tool_settlement_ack_is_not_repaired_by_freeze_readback(self):
        readback = self.f.journal._store.get

        def lose(invocation_id):
            record = readback(invocation_id)
            if record is not None and record.settlement is not None:
                raise RuntimeError("synthetic lost tool settlement acknowledgement")
            return record

        with (
            patch.object(self.f.journal._store, "get", side_effect=lose),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.h.execute()
        moves = self.f.h.store.list_moves_for_run(self.f.h.run.id)
        self.assertEqual(len(moves), 2)
        self.assertIs(moves[-1].state, MoveState.COMPLETED)
        invocation_id = moves[-1].payload["invocation_id"]
        self.assertIsNotNone(readback(invocation_id).settlement)
        self.assertIsNone(self.f.journal._records[invocation_id].settlement)
        with self.assertRaises(SequentialMoveOutcomeUnknown):
            self.host.freeze()
        self.assertFalse(self.host.relevant_effect_outcomes_are_known())
        self.assertIs(self.f.h.store.get_run(self.f.h.run.id).state, RunState.RUNNING)
        self.assertTrue(self.host.freeze_callbacks().no_active_callback)

    def test_duplicate_settlement_after_delivery_prevents_a_known_snapshot(self):
        self.h.execute()
        self.f.worker.close()
        acknowledged = next(iter(self.f.journal._records.values()))
        event = self.f.h.events.get_event(acknowledged.settlement_event_id)
        with self.f.h.transactions.transaction():
            self.f.h.events.append(
                event_type=event.event_type,
                actor_id=event.actor_id,
                source=event.source,
                payload=event.payload,
            )
        with self.assertRaises(SequentialMoveOutcomeUnknown):
            self.host.freeze()
        self.assertFalse(self.host.relevant_effect_outcomes_are_known())
        self.assertIsNone(self.host._lifecycle_snapshot)
        self.assertIs(self.f.h.store.get_run(self.f.h.run.id).state, RunState.RUNNING)
