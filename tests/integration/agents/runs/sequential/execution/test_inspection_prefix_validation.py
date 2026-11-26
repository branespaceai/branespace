"""The selected inspection owner proves the complete prefix in bounded pages."""

import sqlite3
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.inspection import selected
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
)
from branespace.app.services.agents.runs.sequential.inspection.selected_facts import MoveEvidence
from branespace.data_layer.sqlite.agents.delegations.inspection_prefix_validation import (
    validate_full_prefix_in_bounded_chunks,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.ports.tools.inspection import FunctionToolReceiptRows


class SequentialAgentInspectionPrefixValidationTests(unittest.TestCase):
    def inspect(self, validate):
        moves = tuple(
            SimpleNamespace(
                id=f"move-{i}",
                run_id="run",
                sequence=i,
                move_type=SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
                state=MoveState.COMPLETED,
            )
            for i in range(1, 258)
        )
        run, job = (
            SimpleNamespace(id="run"),
            SimpleNamespace(id="job", payload={"invocation_id": "root"}),
        )
        delegation = SimpleNamespace(delegation_id="delegation")
        receipts = FunctionToolReceiptRows(job, run, delegation, (), (), (), (), (), ())
        prefix = SimpleNamespace(
            move_count=257,
            delegation_id="delegation",
            last_move_id=moves[-1].id,
            last_move_state=MoveState.COMPLETED,
        )
        self.pages = []

        def read(*, run_id, after_sequence, limit):
            self.assertEqual(run_id, "run")
            self.assertEqual(limit, 100)
            page = moves[after_sequence : after_sequence + limit]
            self.pages.append(len(page))
            return page

        storage = SimpleNamespace(
            agent_run_policy=SimpleNamespace(
                read_captured=lambda **_: SimpleNamespace(
                    policy=SimpleNamespace(maximum_model_rounds=300)
                )
            ),
            sequential_delegations=SimpleNamespace(get_move_prefix=lambda _: prefix),
            runtime=SimpleNamespace(count_moves_for_run=lambda **_: 257, read_moves_for_run=read),
            events=SimpleNamespace(read_event_windows=lambda windows: tuple(() for _ in windows)),
            sequential_computer_approvals=SimpleNamespace(get_nonterminal_for_run=lambda _: None),
            function_tool_turns=SimpleNamespace(for_run=lambda **_: None),
        )
        with (
            patch.object(selected, "receipt_rows", return_value=receipts),
            patch.object(
                selected,
                "read_move_evidence",
                side_effect=lambda _storage, chunk, **_: tuple(
                    MoveEvidence((), (), ()) for _ in chunk
                ),
            ),
        ):
            return selected.read_run_rows(
                storage, job_id="job", after_sequence=256, page_limit=1, validate_move=validate
            )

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


class SQLiteInspectionPrefixValidationTests(unittest.TestCase):
    def validate(self, validator, *, remove_last=False):
        with closing(sqlite3.connect(":memory:")) as database:
            database.row_factory = sqlite3.Row
            database.execute(
                "CREATE TABLE moves (id, run_id, sequence, move_type, state, "
                "payload_json, created_at, updated_at)"
            )
            database.executemany(
                "INSERT INTO moves VALUES (?, 'run', ?, 'model', 'completed', '{}', ?, ?)",
                (
                    (f"move-{i}", i, "2026-11-04T00:00:00Z", "2026-11-04T00:00:00Z")
                    for i in range(1, 258)
                ),
            )
            if remove_last:
                database.execute("DELETE FROM moves WHERE sequence = 257")
            self.pages = []

            def load(*, move, invocation_id, cache):
                self.assertEqual(invocation_id, "invocation")
                cache[move.id] = move
                return move

            def validate(*, job, delegation, rows):
                self.assertEqual((job, delegation), ("job", "delegation"))
                self.pages.append(tuple(row.sequence for row in rows))
                validator(rows)

            validate_full_prefix_in_bounded_chunks(
                database,
                run_id="run",
                invocation_id="invocation",
                total=257,
                chunk_size=256,
                job="job",
                delegation="delegation",
                fact_loader=load,
                validator=validate,
            )

    def test_real_sqlite_rows_reach_the_validator_in_bounded_chunks(self):
        self.validate(lambda rows: None)
        self.assertEqual(tuple(map(len, self.pages)), (256, 1))
        self.assertEqual(tuple(i for page in self.pages for i in page), tuple(range(1, 258)))

    def test_first_chunk_corruption_blocks_later_rows(self):
        def reject(rows):
            self.assertEqual(rows[0].sequence, 1)
            raise ValueError("corrupt first Move")

        with self.assertRaisesRegex(ValueError, "corrupt first Move"):
            self.validate(reject)
        self.assertEqual(tuple(map(len, self.pages)), (256,))

    def test_missing_last_chunk_cannot_validate_a_claimed_complete_prefix(self):
        with self.assertRaisesRegex(ValueError, "not contiguous"):
            self.validate(lambda rows: None, remove_last=True)
        self.assertEqual(tuple(map(len, self.pages)), (256,))
