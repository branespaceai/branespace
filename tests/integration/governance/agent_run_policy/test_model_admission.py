"""Real model Moves obey immutable Run budgets and current policy before dispatch."""

import unittest

from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackUnavailable,
)
from branespace.data_layer.sqlite.governance.agent_run_policy import SQLiteAgentRunPolicyStore
from branespace.data_layer.sqlite.governance.agent_run_policy.run_captures import (
    read_captured_agent_run_policy,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicy,
    AgentRunPolicySnapshot,
)
from tests.integration.agents.function_tools.execution import test_model_moves as fixture


class AgentRunModelAdmissionTests(unittest.TestCase):
    def harness(self, maximum):
        harness = fixture.FunctionToolModelMoveTests()
        self.addCleanup(harness.doCleanups)
        harness.setUp(model_policy=AgentRunPolicySnapshot(None, AgentRunPolicy(maximum)))
        store = SQLiteAgentRunPolicyStore(harness.connection)
        store.replace_policy(expected_revision=None, policy=AgentRunPolicy(maximum))
        return harness, store

    def assert_denied_without_effect(self, harness):
        events = harness.events.list_events()
        moves = harness.store.list_moves_for_run(harness.run.id)
        calls = harness.requests()
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(harness.events.list_events(), events)
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id), moves)
        self.assertEqual(harness.requests(), calls)

    def test_42_real_model_calls_round_trip_and_43rd_has_no_move_or_dispatch(self):
        harness, _ = self.harness(42)
        for ordinal in range(1, 43):
            result = harness.invoke()
            self.assertEqual(result.move.sequence, ordinal)
            self.assertIs(result.move.state, MoveState.COMPLETED)
        self.assertEqual(len(harness.requests()), 42)
        self.assertEqual(
            read_captured_agent_run_policy(harness.connection, run_id=harness.run.id).policy,
            AgentRunPolicy(42),
        )
        self.assert_denied_without_effect(harness)

    def test_lowering_gates_the_next_round_and_raising_cannot_expand_capture(self):
        for current_limit in (2, 5):
            with self.subTest(current_limit=current_limit):
                harness, store = self.harness(3)
                harness.invoke()
                revision = store.inspect().revision
                store.replace_policy(
                    expected_revision=revision, policy=AgentRunPolicy(current_limit)
                )
                # A lower policy does not reject the whole retained envelope;
                # the second call remains permitted by both budgets.
                harness.invoke()
                if current_limit == 5:
                    harness.invoke()
                self.assert_denied_without_effect(harness)

    def test_tightening_after_admission_does_not_prevent_settlement(self):
        harness, store = self.harness(2)
        original = harness.moves._start

        def lower_after_start(*args, **kwargs):
            admitted = original(*args, **kwargs)
            store.replace_policy(
                expected_revision=store.inspect().revision, policy=AgentRunPolicy(1)
            )
            return admitted

        harness.invoke()
        harness.moves._start = lower_after_start
        result = harness.invoke()
        self.assertIs(result.move.state, MoveState.COMPLETED)
        self.assertEqual(len(harness.requests()), 2)
        self.assert_denied_without_effect(harness)
