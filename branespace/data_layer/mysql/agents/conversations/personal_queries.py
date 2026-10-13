"""Native, bounded-cursor inventories for canonical personal worker custody."""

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


def active_candidates(connection):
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
    latest = (
        " AND (a.turn_id IS NULL OR EXISTS (SELECT 1 FROM facts z WHERE z.turn_id=a.turn_id "
        "AND z.fact_rank=1 AND z.event_type IN ('kernel.conversation.turn.completed',"
        "'kernel.conversation.turn.failed','kernel.conversation.turn.cancelled')))"
        if terminal
        else ""
    )
    projected = " AND state IN ('completed','failed','cancelled')" if terminal else ""
    return rows(
        connection,
        (
            f"WITH facts AS (SELECT "
            f"{_TURN_KEY}"
            f" AS turn_id,sequence,event_type, ROW_NUMBER() OVER (PARTITION BY "
            f"{_TURN_KEY}"
            f" ORDER BY sequence DESC) AS fact_rank FROM events WHERE event_type IN ("
            f"{_TYPE_LIST}"
            f") AND ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.conversation_id')) "
            f"COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
            f"'number' WHEN 'DECIMAL' THEN 'number' ELSE "
            f"LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.conversation_id')) COLLATE "
            f"utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            f"'$.conversation_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = "
            f"%(conversation_id)s)), candidates AS (SELECT a.turn_id,a.sequence AS "
            f"accepted_sequence FROM facts a WHERE a.event_type='kernel.conversation.turn.ac"
            f"cepted'"
            f"{latest}"
            f" UNION SELECT turn_id,COALESCE((SELECT MIN(sequence) FROM facts WHERE "
            f"facts.turn_id=conversation_agent_turns.turn_id AND "
            f"event_type='kernel.conversation.turn.accepted'),accepted_event_sequence) FROM "
            f"conversation_agent_turns WHERE conversation_id=%(conversation_id)s"
            f"{projected}"
            f"), inventory AS (SELECT turn_id,MIN(accepted_sequence) AS accepted_sequence "
            f"FROM candidates GROUP BY turn_id) SELECT turn_id FROM inventory WHERE turn_id "
            f"IS NULL OR ((%(after_sequence)s IS NULL OR "
            f"accepted_sequence>%(after_sequence)s) AND (%(before_sequence)s IS NULL OR "
            f"accepted_sequence<%(before_sequence)s)) ORDER BY CASE WHEN turn_id IS NULL "
            f"THEN 0 ELSE 1 END,accepted_sequence "
            f"{('DESC' if terminal else 'ASC')}"
            f" LIMIT %(limit)s"
        ),
        _KINDS
        | {
            "conversation_id": conversation_id,
            "after_sequence": after_sequence,
            "before_sequence": before_sequence,
            "limit": limit,
        },
    )
