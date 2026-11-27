"""Native, bounded-cursor inventories for canonical personal worker custody."""

from branespace.data_layer.common.agent_custody.turns.candidates import (
    conversation_candidate_query,
    conversation_inventory_query,
)
from branespace.data_layer.mysql.database.statements import iter_rows, row, rows
from branespace.kernel.domain.agents.sessions.personal_turns import TURN_EVENT_TYPES

_KINDS = {f"kind{index}": kind for index, kind in enumerate(TURN_EVENT_TYPES)}
_TYPE_LIST = ",".join("%(" + name + ")s" for name in _KINDS)
_IDENTITY = (
    "(CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) "
    "COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) "
    "END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE "
    "utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) END "
    "END)"
)
_TURN_KEY = (
    f"CASE WHEN ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE "
    f"utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN "
    f"'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, "
    f"'$.turn_id')) COLLATE utf8mb4_0900_bin)) END)='string') AND REGEXP_LIKE("
    f"{_IDENTITY}"
    f", '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$', 'c') THEN "
    f"{_IDENTITY}"
    f" END"
)


def facts(connection, turn_id, before_sequence):
    return rows(
        connection,
        (
            f"SELECT * FROM events WHERE event_type IN ("
            f"{_TYPE_LIST}"
            f") AND ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE "
            f"utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' "
            f"WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, "
            f"'$.turn_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND "
            f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE "
            f"utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = %(turn_id)s) AND "
            f"(%(before_sequence)s IS NULL OR sequence<%(before_sequence)s) ORDER BY "
            f"sequence LIMIT 9"
        ),
        _KINDS | {"turn_id": turn_id, "before_sequence": before_sequence},
    )


def active_candidates(connection, *, conversation_id=None):
    if conversation_id is not None:
        return iter_rows(
            connection,
            conversation_candidate_query(
                dialect="mysql",
                turn_key=_TURN_KEY,
                conversation_key=(
                    "JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.conversation_id')) "
                    "COLLATE utf8mb4_0900_bin"
                ),
                conversation_bind="%(conversation_id)s",
                ordering="candidates.turn_id COLLATE utf8mb4_0900_bin",
            ),
            {"conversation_id": conversation_id},
        )
    return iter_rows(
        connection,
        (
            f"WITH facts AS (SELECT events.*, "
            f"{_TURN_KEY}"
            f" AS candidate_turn_id, ROW_NUMBER() OVER (PARTITION BY "
            f"{_TURN_KEY}"
            f" ORDER BY sequence) AS first_rank FROM events WHERE event_type IN ("
            f"{_TYPE_LIST}"
            f")), candidates AS (SELECT candidate_turn_id AS turn_id FROM facts UNION SELECT "
            f"turn_id FROM conversation_agent_turns) SELECT candidates.turn_id AS "
            f"selected_turn_id, CASE WHEN projected.turn_id IS NOT NULL THEN 1 ELSE 0 END AS "
            f"candidate_projected, projected.state AS candidate_state, projected.history_id AS "
            f"candidate_history_id, facts.* FROM candidates LEFT JOIN conversation_agent_turns "
            f"projected ON projected.turn_id=candidates.turn_id LEFT JOIN facts ON "
            f"facts.candidate_turn_id=candidates.turn_id AND facts.first_rank<=9 AND "
            f"(projected.turn_id IS NULL OR projected.state IN "
            f"('completed','failed','cancelled','outcome_unknown')) ORDER BY candidates.turn_id "
            f"COLLATE utf8mb4_0900_bin, facts.sequence"
        ),
        _KINDS,
    )


def idle_head(connection):
    return row(
        connection,
        f"SELECT id,sequence FROM events WHERE event_type IN ({_TYPE_LIST}) ORDER BY sequence DESC LIMIT 1",
        _KINDS,
    )


def idle_candidates(connection):
    return iter_rows(
        connection,
        (
            f"WITH candidates AS (SELECT "
            f"{_TURN_KEY}"
            f" AS turn_id FROM events WHERE event_type IN ("
            f"{_TYPE_LIST}"
            f") UNION SELECT turn_id FROM conversation_agent_turns) SELECT candidates.turn_id, "
            f"CASE WHEN projected.turn_id IS NOT NULL THEN 1 ELSE 0 END AS projected, "
            f"projected.history_id, projected.state FROM candidates LEFT JOIN "
            f"conversation_agent_turns projected ON projected.turn_id=candidates.turn_id ORDER "
            f"BY candidates.turn_id COLLATE utf8mb4_0900_bin"
        ),
        _KINDS,
    )


def conversation_candidates(
    connection, conversation_id, *, after_sequence, before_sequence, limit, terminal
):
    query, parameters = conversation_inventory_query(
        conversation_id,
        dialect="mysql",
        after_sequence=after_sequence,
        before_sequence=before_sequence,
        limit=limit,
        terminal=terminal,
    )
    return rows(connection, query, parameters)
