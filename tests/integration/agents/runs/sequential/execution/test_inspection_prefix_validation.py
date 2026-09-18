from __future__ import annotations

import sqlite3
import unittest
from uuid import NAMESPACE_URL, uuid5

from branespace.data_layer.sqlite.agent_run_delegations.inspection_prefix_validation import (
    validate_full_prefix_in_bounded_chunks,
)


class SequentialAgentInspectionPrefixValidationTests(unittest.TestCase):
    def test_two_hundred_fifty_seven_rows_are_materialized_in_bounded_chunks(
        self,
    ) -> None:
        connection = _connection_with_moves(total=257)
        observed_chunk_sizes: list[int] = []
        observed_sequences: list[int] = []

        def validate(*, rows: object, **_values: object) -> None:
            assert type(rows) is tuple
            observed_chunk_sizes.append(len(rows))
            observed_sequences.extend(row.sequence for row in rows)

        try:
            validate_full_prefix_in_bounded_chunks(
                connection,
                run_id=_uuid("run"),
                invocation_id=_uuid("invocation"),
                total=257,
                chunk_size=256,
                job=object(),
                delegation=object(),
                fact_loader=lambda **values: values["move"],
                validator=validate,
            )
        finally:
            connection.close()

        self.assertEqual(observed_chunk_sizes, [256, 1])
        self.assertEqual(observed_sequences, list(range(1, 258)))

    def test_two_hundred_fifty_seven_row_prefix_rejects_first_chunk_corruption(
        self,
    ) -> None:
        connection = _connection_with_moves(total=257)

        def load_fact(**values: object) -> tuple[object, bool]:
            move = values["move"]
            return move, move.sequence == 1

        def validate(*, rows: object, **_values: object) -> None:
            assert type(rows) is tuple
            if any(corrupt for _move, corrupt in rows):
                raise _CorruptPrefix

        try:
            with self.assertRaises(_CorruptPrefix):
                validate_full_prefix_in_bounded_chunks(
                    connection,
                    run_id=_uuid("run"),
                    invocation_id=_uuid("invocation"),
                    total=257,
                    chunk_size=256,
                    job=object(),
                    delegation=object(),
                    fact_loader=load_fact,
                    validator=validate,
                )
        finally:
            connection.close()


class _CorruptPrefix(RuntimeError):
    pass


def _connection_with_moves(*, total: int) -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:", isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute(
        """
        CREATE TABLE moves (
            id TEXT NOT NULL,
            run_id TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            move_type TEXT NOT NULL,
            state TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.executemany(
        """
        INSERT INTO moves (
            id, run_id, sequence, move_type, state,
            payload_json, created_at, updated_at
        ) VALUES (?, ?, ?, 'test.move.v1', 'completed', '{}', ?, ?)
        """,
        (
            (
                _uuid(f"move-{sequence}"),
                _uuid("run"),
                sequence,
                "2026-08-01T12:00:00Z",
                "2026-08-01T12:00:00Z",
            )
            for sequence in range(1, total + 1)
        ),
    )
    return connection


def _uuid(label: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"branespace.inspection-prefix:{label}"))


if __name__ == "__main__":
    unittest.main()
