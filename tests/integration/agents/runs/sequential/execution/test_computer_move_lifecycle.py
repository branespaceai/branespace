from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveEffect,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from tests.integration.agents.runs.sequential.execution.test_move_lifecycle import (
    _completed_effect,
    _lifecycle_harness,
    _move_metadata,
)


class SequentialAgentComputerMoveLifecycleTests(unittest.TestCase):
    def test_completes_known_negative_with_exact_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _lifecycle_harness(Path(tmpdir)) as harness:
            known_negative = {
                "terminal_state": "denied",
                "reason": "approval_not_granted",
            }

            result = harness.owner.invoke_computer_execution(
                move_metadata=_move_metadata(SequentialMoveRole.COMPUTER_EXECUTION),
                facts=harness.facts,
                execute_effect=lambda **_kwargs: _completed_effect(known_negative),
            )
            snapshot = harness.owner.freeze()

            self.assertIs(result.role, SequentialMoveRole.COMPUTER_EXECUTION)
            self.assertEqual(result.move.move_type, "agent.run.computer_execution.v1")
            self.assertIs(result.move.state, MoveState.COMPLETED)
            self.assertFalse(result.fatal)
            self.assertEqual(result.value, known_negative)
            self.assertEqual(result.intent.supporting_event_ids, ())
            self.assertEqual(len(result.intent.event_ids), 1)
            self.assertEqual(len(result.terminal.terminal_event_ids), 1)
            self.assertIsNotNone(result.terminal.relation_id)
            self.assertEqual(snapshot.completed_move_count, 1)
            self.assertIsNone(snapshot.failed_tail)

    def test_never_terminalizes_a_failed_move(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, _lifecycle_harness(Path(tmpdir)) as harness:
            with self.assertRaises(SequentialMoveOutcomeUnknown):
                harness.owner.invoke_computer_execution(
                    move_metadata=_move_metadata(SequentialMoveRole.COMPUTER_EXECUTION),
                    facts=harness.facts,
                    execute_effect=lambda **_kwargs: SequentialMoveEffect(
                        terminal_state=MoveState.FAILED,
                        value={"known": "negative"},
                    ),
                )
            snapshot = harness.owner.freeze()
            moves = harness.runtime_store.list_moves_for_run(harness.run_id)

            self.assertEqual(len(moves), 1)
            self.assertIs(moves[0].state, MoveState.RUNNING)
            self.assertIsNone(snapshot.failed_tail)
            self.assertEqual(harness.facts.terminal_readback_count, 0)
            self.assertTrue(snapshot.outcome_unknown)


if __name__ == "__main__":
    unittest.main()
