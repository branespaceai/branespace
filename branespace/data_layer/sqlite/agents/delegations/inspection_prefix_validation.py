"""Bounded full-prefix traversal for coherent sequential inspection reads."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Any

from branespace.data_layer.sqlite.extensions.runtime.store import move_from_row


def validate_full_prefix_in_bounded_chunks(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    invocation_id: str,
    total: int,
    chunk_size: int,
    job: object,
    delegation: object,
    fact_loader: Callable[..., object],
    validator: Callable[..., None],
) -> None:
    """Validate every Move while retaining at most one bounded fact chunk."""

    after_sequence = 0
    while after_sequence < total:
        move_rows = connection.execute(
            """
            SELECT id, run_id, sequence, move_type, state,
                   payload_json, created_at, updated_at
            FROM moves
            WHERE run_id = ? AND sequence > ?
            ORDER BY sequence
            LIMIT ?
            """,
            (run_id, after_sequence, chunk_size),
        ).fetchall()
        moves = tuple(move_from_row(row) for row in move_rows)
        if (
            not moves
            or moves[0].sequence != after_sequence + 1
            or moves[-1].sequence <= after_sequence
        ):
            raise ValueError("sequential Move validation page is not contiguous.")
        cache: dict[str, Any] = {}
        facts = tuple(
            fact_loader(move=move, invocation_id=invocation_id, cache=cache) for move in moves
        )
        validator(job=job, delegation=delegation, rows=facts)
        after_sequence = moves[-1].sequence
        del facts, moves, move_rows, cache
