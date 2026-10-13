"""PostgreSQL aggregates for bounded failed-model Run diagnostics."""

from typing import Any

from psycopg import Connection

from branespace.kernel.ports.tools.inspection import SequentialInspectionVocabulary


def _move_aggregate(
    connection: Connection,
    *,
    run_id: str,
    projected_total: int,
    vocabulary: SequentialInspectionVocabulary,
) -> dict[str, Any]:
    row = connection.execute(
        """
        SELECT COUNT(*) AS total,
               COUNT(DISTINCT sequence) AS distinct_sequences,
               MIN(sequence) AS minimum_sequence,
               MAX(sequence) AS maximum_sequence,
               COALESCE(SUM(CASE WHEN state = 'completed' THEN 1 ELSE 0 END), 0) AS completed,
               COALESCE(SUM(CASE WHEN sequence < %s AND state != 'completed' THEN 1 ELSE 0 END), 0) AS bad_prefix,
               COALESCE(SUM(CASE WHEN sequence = %s AND state NOT IN ('completed','running','failed')
                    THEN 1 ELSE 0 END), 0)
                   AS bad_tail,
               COALESCE(SUM(CASE WHEN move_type = %s THEN 1 ELSE 0 END), 0) AS memory_moves,
               COALESCE(SUM(CASE WHEN move_type = %s THEN 1 ELSE 0 END), 0) AS model_moves,
               COALESCE(SUM(CASE WHEN move_type = %s THEN 1 ELSE 0 END), 0) AS computer_moves,
               COALESCE(SUM(CASE WHEN move_type = %s THEN 1 ELSE 0 END), 0) AS image_generation_moves,
               COALESCE(SUM(CASE WHEN move_type = %s THEN 1 ELSE 0 END), 0) AS web_search_moves,
               COALESCE(SUM(CASE WHEN move_type = %s AND state = 'completed' THEN 1 ELSE 0 END), 0)
                   AS completed_memory_moves,
               COALESCE(SUM(CASE WHEN move_type = %s AND state = 'running' THEN 1 ELSE 0 END), 0)
                   AS running_memory_moves,
               COALESCE(SUM(CASE WHEN move_type = %s AND state = 'completed' THEN 1 ELSE 0 END), 0)
                   AS completed_computer_moves,
               COALESCE(SUM(CASE WHEN move_type = %s AND state = 'running' THEN 1 ELSE 0 END), 0)
                   AS running_computer_moves,
               COALESCE(SUM(CASE WHEN move_type = %s AND state = 'failed' THEN 1 ELSE 0 END), 0)
                   AS failed_computer_moves,
               COALESCE(SUM(CASE WHEN move_type IN (%s, %s) AND state = 'completed' THEN 1 ELSE 0 END), 0)
                   AS completed_native_tool_moves,
               COALESCE(SUM(CASE WHEN move_type IN (%s, %s) AND state = 'running' THEN 1 ELSE 0 END), 0)
                   AS running_native_tool_moves,
               COALESCE(SUM(CASE WHEN move_type IN (%s, %s) AND state = 'failed' THEN 1 ELSE 0 END), 0)
                   AS failed_native_tool_moves,
               COALESCE(SUM(CASE WHEN move_type NOT IN (%s, %s, %s, %s, %s) THEN 1 ELSE 0 END), 0) AS foreign_moves
        FROM moves
        WHERE run_id = %s
        """,
        (
            projected_total,
            projected_total,
            vocabulary.memory_move_type,
            vocabulary.model_move_type,
            vocabulary.computer_move_type,
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            vocabulary.memory_move_type,
            vocabulary.memory_move_type,
            vocabulary.computer_move_type,
            vocabulary.computer_move_type,
            vocabulary.computer_move_type,
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            vocabulary.memory_move_type,
            vocabulary.model_move_type,
            vocabulary.computer_move_type,
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            run_id,
        ),
    ).fetchone()
    if row is None:
        raise ValueError("Move aggregate is unavailable.")
    tail = connection.execute(
        "SELECT id, state FROM moves WHERE run_id = %s AND sequence = %s LIMIT 2",
        (run_id, projected_total),
    ).fetchall()
    return {
        **dict(row),
        "tail_id": None if not tail else tail[0]["id"],
        "tail_state": None if not tail else tail[0]["state"],
        "tail_count": len(tail),
    }


def _require_move_aggregate(aggregate: dict[str, Any], *, prefix: Any) -> None:
    total = aggregate["total"]
    if (
        type(total) is not int
        or total != prefix.move_count
        or aggregate["distinct_sequences"] != total
        or aggregate["bad_prefix"] != 0
        or aggregate["bad_tail"] != 0
        or aggregate["foreign_moves"] != 0
        or aggregate["memory_moves"] > 1
        or aggregate["failed_computer_moves"] != 0
    ):
        raise ValueError("Move prefix shape is invalid.")
    if total == 0:
        if any(
            value is not None
            for value in (
                aggregate["minimum_sequence"],
                aggregate["maximum_sequence"],
                aggregate["tail_id"],
                aggregate["tail_state"],
                prefix.last_move_id,
                prefix.last_move_state,
            )
        ):
            raise ValueError("empty Move prefix has a tail.")
        return
    if (
        aggregate["minimum_sequence"] != 1
        or aggregate["maximum_sequence"] != total
        or aggregate["tail_count"] != 1
        or aggregate["tail_id"] != prefix.last_move_id
        or aggregate["tail_state"] != prefix.last_move_state.value
        or aggregate["completed"] not in {total, total - 1}
    ):
        raise ValueError("Move prefix projection is invalid.")


def _outer_shape_is_valid(
    connection: Connection,
    *,
    run_id: str,
    invocation_id: str,
    aggregate: dict[str, Any],
    vocabulary: SequentialInspectionVocabulary,
) -> bool:
    model = connection.execute(
        """
        SELECT COALESCE(SUM(CASE WHEN event_type = %s THEN 1 ELSE 0 END), 0) AS selections,
               COALESCE(SUM(CASE WHEN event_type = %s THEN 1 ELSE 0 END), 0) AS intents,
               COUNT(DISTINCT CASE WHEN event_type = %s
                    THEN (payload_json::jsonb ->> 'move_id') END) AS selection_moves,
               COUNT(DISTINCT CASE WHEN event_type = %s
                    THEN (payload_json::jsonb ->> 'move_id') END) AS intent_moves,
               COALESCE(SUM(CASE WHEN NOT EXISTS (
                    SELECT 1 FROM moves
                    WHERE moves.id = (events.payload_json::jsonb ->> 'move_id')
                      AND moves.run_id = %s AND moves.move_type = %s
               ) THEN 1 ELSE 0 END), 0) AS foreign_rows
        FROM events
        WHERE event_type IN (%s, %s)
          AND (payload_json::jsonb ->> 'invocation_id') = %s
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
        SELECT COALESCE(SUM(CASE WHEN event_type = %s THEN 1 ELSE 0 END), 0) AS intents,
               COALESCE(SUM(CASE WHEN event_type = %s THEN 1 ELSE 0 END), 0) AS outcomes,
               COUNT(DISTINCT (payload_json::jsonb ->> 'operation_id')) AS operations
        FROM events
        WHERE event_type IN (%s, %s)
          AND (payload_json::jsonb ->> 'parent_operation_id') = %s
          AND (payload_json::jsonb ->> 'capability_name') = %s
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
        SELECT COALESCE(SUM(CASE WHEN event_type = %s THEN 1 ELSE 0 END), 0) AS intents,
               COALESCE(SUM(CASE WHEN event_type = %s THEN 1 ELSE 0 END), 0) AS terminals,
               COUNT(DISTINCT CASE WHEN event_type = %s
                    THEN (payload_json::jsonb ->> 'move_id') END) AS intent_moves,
               COUNT(DISTINCT CASE WHEN event_type = %s
                    THEN (payload_json::jsonb ->> 'move_id') END) AS terminal_moves,
               COALESCE(SUM(CASE WHEN NOT EXISTS (
                    SELECT 1 FROM moves
                    WHERE moves.id = (events.payload_json::jsonb ->> 'move_id')
                      AND moves.run_id = %s AND moves.move_type = %s
               ) THEN 1 ELSE 0 END), 0) AS foreign_rows
        FROM events
        WHERE event_type IN (%s, %s)
          AND (payload_json::jsonb ->> 'invocation_id') = %s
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
               COUNT(DISTINCT (payload_json::jsonb ->> 'move_id')) AS intent_moves,
               COALESCE(SUM(CASE WHEN NOT EXISTS (
                    SELECT 1 FROM moves
                    WHERE moves.id = (events.payload_json::jsonb ->> 'move_id')
                      AND moves.run_id = %s AND moves.move_type IN (%s, %s)
               ) THEN 1 ELSE 0 END), 0) AS foreign_rows
        FROM events
        WHERE event_type = %s
          AND (payload_json::jsonb ->> 'invocation_id') = %s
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
               COALESCE(SUM(CASE WHEN moves.move_type NOT IN (%s, %s) THEN 1 ELSE 0 END), 0) AS foreign_rows
        FROM events
        JOIN moves ON moves.run_id = %s
          AND moves.id = (events.payload_json::jsonb ->> 'invocation_id')
        WHERE events.event_type = %s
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
               COALESCE(SUM(CASE WHEN operations.state = 'terminal_recorded' THEN 1 ELSE 0 END), 0)
                   AS terminal_recorded,
               COALESCE(SUM(CASE WHEN operations.state = 'intent_recorded' THEN 1 ELSE 0 END), 0) AS intent_recorded,
               COALESCE(SUM(CASE WHEN
                    moves.id IS NULL
                    OR moves.run_id != %s
                    OR moves.move_type != %s
                    OR (operations.state = 'terminal_recorded' AND moves.state != 'completed')
                    OR (operations.state = 'intent_recorded' AND moves.state != 'running')
                THEN 1 ELSE 0 END), 0) AS invalid_rows
        FROM agent_run_sequential_computer_operations AS operations
        LEFT JOIN moves ON moves.id = operations.move_id
        WHERE operations.run_id = %s
        """,
        (run_id, vocabulary.computer_move_type, run_id),
    ).fetchone()
    relation = connection.execute(
        """
        SELECT COUNT(DISTINCT relations.id) AS relation_count,
               COALESCE(SUM(CASE WHEN moves.state != 'completed' THEN 1 ELSE 0 END), 0) AS noncompleted,
               COALESCE(SUM(CASE WHEN
                    (relations.relation_type = %s AND moves.move_type != %s)
                    OR (relations.relation_type = %s AND moves.move_type != %s)
                    OR (relations.relation_type = %s AND moves.move_type != %s)
                    OR (relations.relation_type = %s AND moves.move_type NOT IN (%s, %s))
                THEN 1 ELSE 0 END), 0) AS wrong_role
        FROM relations
        JOIN relation_participants AS anchors ON anchors.relation_id = relations.id
        JOIN moves ON anchors.target_type = 'move' AND anchors.target_id = moves.id
        WHERE moves.run_id = %s AND relations.relation_type IN (%s, %s, %s, %s)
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
