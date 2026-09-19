"""Acknowledged serial composition across separately owned callback services."""

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveLifecycleUnavailable,
    SequentialMoveRole,
)
from tests.integration.agents.runs.sequential.execution.test_move_lifecycle import (
    _completed_effect,
    _lifecycle_harness,
    _move_metadata,
)


def sharing_owner(original, read_prefix):
    return SequentialAgentMoveLifecycleOwner(
        job=original._job,
        run=original._run,
        actor_id=original._actor_id,
        runtime_store=original._runtime_store,
        runtime=original._runtime,
        transactions=original._transactions,
        session=original._session,
        read_acknowledged_prefix=read_prefix,
    )


def invoke(owner, facts, effect=None):
    return owner.invoke_model_move(
        move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
        facts=facts,
        execute_effect=effect or (lambda **_: _completed_effect("synthetic result")),
    )


class SharedMovePrefixTests(unittest.TestCase):
    def test_two_owners_extend_the_same_acknowledged_serial_history(self):
        with tempfile.TemporaryDirectory() as tmp, _lifecycle_harness(Path(tmp)) as harness:
            first = harness.owner
            second = sharing_owner(first, lambda: tuple(first._records))
            invoke(first, harness.facts)
            result = invoke(second, harness.facts)
            self.assertEqual(result.move.sequence, 2)
            first._read_acknowledged_prefix = lambda: tuple(second._records)
            result = invoke(first, harness.facts)
            self.assertEqual(result.move.sequence, 3)
            snapshot = first.freeze()
            self.assertEqual(snapshot.completed_move_count, 3)
            self.assertFalse(snapshot.poisoned)
            self.assertEqual(
                tuple(record.move for record in snapshot.records),
                tuple(harness.runtime_store.list_moves_for_run(harness.run_id)),
            )

    def test_unacknowledged_or_duplicate_prefix_never_enters_effect(self):
        for defect in ("missing", "duplicate", "wrong_type"):
            with (
                self.subTest(defect=defect),
                tempfile.TemporaryDirectory() as tmp,
                _lifecycle_harness(Path(tmp)) as harness,
            ):
                first = harness.owner

                def read_prefix(first=first, defect=defect):
                    records = tuple(first._records)
                    return {
                        "missing": (),
                        "duplicate": records + records,
                        "wrong_type": list(records),
                    }[defect]

                second = sharing_owner(first, read_prefix)
                invoke(first, harness.facts)
                effects = []
                with self.assertRaises(SequentialMoveLifecycleUnavailable):
                    invoke(second, harness.facts, lambda effects=effects, **_: effects.append(True))
                self.assertEqual(effects, [])
                self.assertEqual(len(harness.runtime_store.list_moves_for_run(harness.run_id)), 1)
                self.assertTrue(second.freeze().poisoned)

    def test_previously_consumed_prefix_cannot_be_removed(self):
        with tempfile.TemporaryDirectory() as tmp, _lifecycle_harness(Path(tmp)) as harness:
            first = harness.owner
            second = sharing_owner(first, lambda: tuple(first._records))
            invoke(first, harness.facts)
            invoke(second, harness.facts)
            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                invoke(second, harness.facts)
            self.assertEqual(len(harness.runtime_store.list_moves_for_run(harness.run_id)), 2)
            self.assertTrue(second.freeze().poisoned)

    def test_cancellation_does_not_consult_prefix_or_enter_another_effect(self):
        with tempfile.TemporaryDirectory() as tmp, _lifecycle_harness(Path(tmp)) as harness:
            reads = []
            second = sharing_owner(harness.owner, lambda: reads.append(True))
            second.revoke_for_cancellation()
            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                invoke(second, harness.facts)
            self.assertEqual(reads, [])
            self.assertEqual(harness.runtime_store.list_moves_for_run(harness.run_id), ())
            self.assertTrue(second.freeze().cancellation_revoked)


if __name__ == "__main__":
    unittest.main()
