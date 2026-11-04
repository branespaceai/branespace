"""The selected inspection owner proves the complete prefix in bounded pages."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.inspection import selected
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
)
from branespace.app.services.agents.runs.sequential.inspection.selected_facts import MoveEvidence
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.ports.tools.inspection import FunctionToolReceiptRows


class SequentialAgentInspectionPrefixValidationTests(unittest.TestCase):
    def inspect(self, validate):
        moves = tuple(SimpleNamespace(id=f"move-{i}", run_id="run", sequence=i,
            move_type=SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE, state=MoveState.COMPLETED)
            for i in range(1, 258))
        run, job = SimpleNamespace(id="run"), SimpleNamespace(id="job", payload={"invocation_id": "root"})
        delegation = SimpleNamespace(delegation_id="delegation")
        receipts = FunctionToolReceiptRows(job, run, delegation, (), (), (), (), (), ())
        prefix = SimpleNamespace(move_count=257, delegation_id="delegation", last_move_id=moves[-1].id,
                                 last_move_state=MoveState.COMPLETED)
        self.pages = []

        def read(*, run_id, after_sequence, limit):
            self.assertEqual(run_id, "run")
            self.assertEqual(limit, 100)
            page = moves[after_sequence:after_sequence + limit]
            self.pages.append(len(page))
            return page

        storage = SimpleNamespace(
            agent_run_policy=SimpleNamespace(read_captured=lambda **_: SimpleNamespace(
                policy=SimpleNamespace(maximum_model_rounds=300))),
            sequential_delegations=SimpleNamespace(get_move_prefix=lambda _: prefix),
            runtime=SimpleNamespace(count_moves_for_run=lambda **_: 257, read_moves_for_run=read),
            events=SimpleNamespace(read_event_windows=lambda windows: tuple(() for _ in windows)),
            sequential_computer_approvals=SimpleNamespace(get_nonterminal_for_run=lambda _: None),
            function_tool_turns=SimpleNamespace(for_run=lambda **_: None),
        )
        with (
            patch.object(selected, "receipt_rows", return_value=receipts),
            patch.object(selected, "read_move_evidence", side_effect=lambda _storage, chunk, **_: tuple(
                MoveEvidence((), (), ()) for _ in chunk)),
        ):
            return selected.read_run_rows(storage, job_id="job", after_sequence=256,
                                          page_limit=1, validate_move=validate)

    def test_two_hundred_fifty_seven_rows_are_materialized_in_bounded_chunks(self):
        observed = []

        def validate(row, **_):
            observed.append(row.move.sequence)

        rows = self.inspect(validate)
        self.assertEqual(self.pages, [100, 100, 57, 0])
        self.assertEqual(observed, list(range(1, 258)))
        self.assertEqual(tuple(row.move.sequence for row in rows.page), (257,))
        self.assertEqual((rows.move_count, rows.completed_count), (257, 257))

    def test_two_hundred_fifty_seven_row_prefix_rejects_first_chunk_corruption(self):
        observed = []

        def validate(row, **_):
            observed.append(row.move.sequence)
            if row.move.sequence == 1:
                raise ValueError("corrupt first Move")

        with self.assertRaisesRegex(ValueError, "corrupt first Move"):
            self.inspect(validate)
        self.assertEqual(self.pages, [100])
        self.assertEqual(observed, [1])
