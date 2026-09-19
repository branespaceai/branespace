"""Aggregate shape checks and bounded prefix traversal for sequential inspection reads."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from branespace.data_layer.sqlite.extensions.runtime.store import (
    move_from_row,
)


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


@dataclass(frozen=True, slots=True)
class SQLiteSequentialInspectionVocabulary:
    memory_move_type: str
    memory_recall_capability_name: str
    model_move_type: str
    computer_move_type: str
    image_generation_move_type: str
    web_search_move_type: str
    memory_intent_event_type: str
    memory_outcome_event_type: str
    model_selection_event_type: str
    model_intent_event_type: str
    model_started_event_type: str
    model_terminal_event_types: tuple[str, ...]
    computer_intent_event_type: str
    computer_terminal_event_type: str
    native_tool_intent_event_type: str
    invocation_trace_event_type: str
    memory_relation_type: str
    model_relation_type: str
    computer_relation_type: str
    native_tool_relation_type: str
    failure_closure_event_type: str
    cancellation_closure_event_type: str
    observation_claim_event_type: str
    observation_terminal_event_type: str

    def __post_init__(self) -> None:
        values = (
            self.memory_move_type,
            self.memory_recall_capability_name,
            self.model_move_type,
            self.computer_move_type,
            self.image_generation_move_type,
            self.web_search_move_type,
            self.memory_intent_event_type,
            self.memory_outcome_event_type,
            self.model_selection_event_type,
            self.model_intent_event_type,
            self.model_started_event_type,
            *self.model_terminal_event_types,
            self.computer_intent_event_type,
            self.computer_terminal_event_type,
            self.native_tool_intent_event_type,
            self.invocation_trace_event_type,
            self.memory_relation_type,
            self.model_relation_type,
            self.computer_relation_type,
            self.native_tool_relation_type,
            self.failure_closure_event_type,
            self.cancellation_closure_event_type,
            self.observation_claim_event_type,
            self.observation_terminal_event_type,
        )
        if not self.model_terminal_event_types or any(
            type(value) is not str or not value or value != value.strip() for value in values
        ):
            raise ValueError("sequential inspection vocabulary is invalid.")


def _outer_shape_is_valid(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    invocation_id: str,
    aggregate: dict[str, Any],
    vocabulary: SQLiteSequentialInspectionVocabulary,
) -> bool:
    model = connection.execute(
        """
        SELECT COALESCE(SUM(event_type = ?), 0) AS selections,
               COALESCE(SUM(event_type = ?), 0) AS intents,
               COUNT(DISTINCT CASE WHEN event_type = ? AND json_valid(payload_json)
                    THEN json_extract(payload_json, '$.move_id') END) AS selection_moves,
               COUNT(DISTINCT CASE WHEN event_type = ? AND json_valid(payload_json)
                    THEN json_extract(payload_json, '$.move_id') END) AS intent_moves,
               COALESCE(SUM(NOT EXISTS (
                    SELECT 1 FROM moves
                    WHERE moves.id = CASE WHEN json_valid(events.payload_json)
                        THEN json_extract(events.payload_json, '$.move_id') END
                      AND moves.run_id = ? AND moves.move_type = ?
               )), 0) AS foreign_rows
        FROM events
        WHERE event_type IN (?, ?)
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.invocation_id') END = ?
        """,
        (
            vocabulary.model_selection_event_type,
            vocabulary.model_intent_event_type,
            vocabulary.model_selection_event_type,
            vocabulary.model_intent_event_type,
            run_id,
            vocabulary.model_move_type,
            vocabulary.model_selection_event_type,
            vocabulary.model_intent_event_type,
            invocation_id,
        ),
    ).fetchone()
    memory = connection.execute(
        """
        SELECT COALESCE(SUM(event_type = ?), 0) AS intents,
               COALESCE(SUM(event_type = ?), 0) AS outcomes,
               COUNT(DISTINCT CASE WHEN json_valid(payload_json)
                    THEN json_extract(payload_json, '$.operation_id') END) AS operations
        FROM events
        WHERE event_type IN (?, ?)
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.parent_operation_id') END = ?
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.capability_name') END = ?
        """,
        (
            vocabulary.memory_intent_event_type,
            vocabulary.memory_outcome_event_type,
            vocabulary.memory_intent_event_type,
            vocabulary.memory_outcome_event_type,
            invocation_id,
            vocabulary.memory_recall_capability_name,
        ),
    ).fetchone()
    computer = connection.execute(
        """
        SELECT COALESCE(SUM(event_type = ?), 0) AS intents,
               COALESCE(SUM(event_type = ?), 0) AS terminals,
               COUNT(DISTINCT CASE WHEN event_type = ? AND json_valid(payload_json)
                    THEN json_extract(payload_json, '$.move_id') END) AS intent_moves,
               COUNT(DISTINCT CASE WHEN event_type = ? AND json_valid(payload_json)
                    THEN json_extract(payload_json, '$.move_id') END) AS terminal_moves,
               COALESCE(SUM(NOT EXISTS (
                    SELECT 1 FROM moves
                    WHERE moves.id = CASE WHEN json_valid(events.payload_json)
                        THEN json_extract(events.payload_json, '$.move_id') END
                      AND moves.run_id = ? AND moves.move_type = ?
               )), 0) AS foreign_rows
        FROM events
        WHERE event_type IN (?, ?)
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.invocation_id') END = ?
        """,
        (
            vocabulary.computer_intent_event_type,
            vocabulary.computer_terminal_event_type,
            vocabulary.computer_intent_event_type,
            vocabulary.computer_terminal_event_type,
            run_id,
            vocabulary.computer_move_type,
            vocabulary.computer_intent_event_type,
            vocabulary.computer_terminal_event_type,
            invocation_id,
        ),
    ).fetchone()
    native_intents = connection.execute(
        """
        SELECT COUNT(*) AS intents,
               COUNT(DISTINCT CASE WHEN json_valid(payload_json)
                    THEN json_extract(payload_json, '$.move_id') END) AS intent_moves,
               COALESCE(SUM(NOT EXISTS (
                    SELECT 1 FROM moves
                    WHERE moves.id = CASE WHEN json_valid(events.payload_json)
                        THEN json_extract(events.payload_json, '$.move_id') END
                      AND moves.run_id = ? AND moves.move_type IN (?, ?)
               )), 0) AS foreign_rows
        FROM events
        WHERE event_type = ?
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.invocation_id') END = ?
        """,
        (
            run_id,
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            vocabulary.native_tool_intent_event_type,
            invocation_id,
        ),
    ).fetchone()
    native_traces = connection.execute(
        """
        SELECT COUNT(*) AS traces,
               COUNT(DISTINCT moves.id) AS trace_moves,
               COALESCE(SUM(moves.move_type NOT IN (?, ?)), 0) AS foreign_rows
        FROM events
        JOIN moves ON moves.run_id = ?
          AND moves.id = CASE WHEN json_valid(events.payload_json)
              THEN json_extract(events.payload_json, '$.invocation_id') END
        WHERE events.event_type = ?
        """,
        (
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            run_id,
            vocabulary.invocation_trace_event_type,
        ),
    ).fetchone()
    computer_operations = connection.execute(
        """
        SELECT COUNT(*) AS total,
               COUNT(DISTINCT operations.operation_id) AS distinct_operations,
               COUNT(DISTINCT operations.move_id) AS distinct_moves,
               COALESCE(SUM(operations.state = 'terminal_recorded'), 0) AS terminal_recorded,
               COALESCE(SUM(operations.state = 'intent_recorded'), 0) AS intent_recorded,
               COALESCE(SUM(
                    moves.id IS NULL
                    OR moves.run_id != ?
                    OR moves.move_type != ?
                    OR (operations.state = 'terminal_recorded' AND moves.state != 'completed')
                    OR (operations.state = 'intent_recorded' AND moves.state != 'running')
               ), 0) AS invalid_rows
        FROM agent_run_sequential_computer_operations AS operations
        LEFT JOIN moves ON moves.id = operations.move_id
        WHERE operations.run_id = ?
        """,
        (run_id, vocabulary.computer_move_type, run_id),
    ).fetchone()
    relation = connection.execute(
        """
        SELECT COUNT(DISTINCT relations.id) AS relation_count,
               COALESCE(SUM(moves.state != 'completed'), 0) AS noncompleted,
               COALESCE(SUM(
                    (relations.relation_type = ? AND moves.move_type != ?)
                    OR (relations.relation_type = ? AND moves.move_type != ?)
                    OR (relations.relation_type = ? AND moves.move_type != ?)
                    OR (relations.relation_type = ? AND moves.move_type NOT IN (?, ?))
               ), 0) AS wrong_role
        FROM relations
        JOIN relation_participants AS anchors ON anchors.relation_id = relations.id
        JOIN moves ON anchors.target_type = 'move' AND anchors.target_id = moves.id
        WHERE moves.run_id = ? AND relations.relation_type IN (?, ?, ?, ?)
        """,
        (
            vocabulary.memory_relation_type,
            vocabulary.memory_move_type,
            vocabulary.model_relation_type,
            vocabulary.model_move_type,
            vocabulary.computer_relation_type,
            vocabulary.computer_move_type,
            vocabulary.native_tool_relation_type,
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            run_id,
            vocabulary.memory_relation_type,
            vocabulary.model_relation_type,
            vocabulary.computer_relation_type,
            vocabulary.native_tool_relation_type,
        ),
    ).fetchone()
    model_count = aggregate["model_moves"]
    memory_count = aggregate["memory_moves"]
    computer_count = aggregate["computer_moves"]
    native_tool_count = aggregate["image_generation_moves"] + aggregate["web_search_moves"]
    terminal_native_tool_count = (
        aggregate["completed_native_tool_moves"] + aggregate["failed_native_tool_moves"]
    )
    completed_count = aggregate["completed"]
    memory_outcomes = memory["outcomes"]
    memory_outcome_valid = (
        memory_outcomes == aggregate["completed_memory_moves"]
        if aggregate["completed_memory_moves"] or aggregate["running_memory_moves"]
        else memory_outcomes <= memory_count
    )
    return bool(
        model["selections"] == model_count
        and model["intents"] == model_count
        and model["selection_moves"] == model_count
        and model["intent_moves"] == model_count
        and model["foreign_rows"] == 0
        and memory["intents"] == memory_count
        and memory["operations"] == memory_count
        and memory_outcome_valid
        and computer["intents"] == computer_count
        and computer["terminals"] == aggregate["completed_computer_moves"]
        and computer["intent_moves"] == computer_count
        and computer["terminal_moves"] == aggregate["completed_computer_moves"]
        and computer["foreign_rows"] == 0
        and native_intents["intents"] == native_tool_count
        and native_intents["intent_moves"] == native_tool_count
        and native_intents["foreign_rows"] == 0
        and native_traces["traces"] == terminal_native_tool_count
        and native_traces["trace_moves"] == terminal_native_tool_count
        and native_traces["foreign_rows"] == 0
        and computer_operations["total"] == computer_count
        and computer_operations["distinct_operations"] == computer_count
        and computer_operations["distinct_moves"] == computer_count
        and computer_operations["terminal_recorded"] == aggregate["completed_computer_moves"]
        and computer_operations["intent_recorded"] == aggregate["running_computer_moves"]
        and computer_operations["invalid_rows"] == 0
        and relation["relation_count"] == completed_count
        and relation["noncompleted"] == 0
        and relation["wrong_role"] == 0
    )
