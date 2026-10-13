"""Native, bounded-cursor inventories for canonical personal worker custody."""

from branespace.data_layer.sqlserver.database.statements import iter_rows, row, rows
from branespace.kernel.domain.agents.sessions.personal_turns import TURN_EVENT_TYPES

_KINDS = {f"kind{index}": kind for index, kind in enumerate(TURN_EVENT_TYPES)}
_TYPE_LIST = ",".join(f"%({name})s" for name in _KINDS)
_IDENTITY = (
    "CASE WHEN (LEN((([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1,2,3') "
    "COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
    "([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1,2,3') COLLATE "
    "Latin1_General_100_BIN2_UTF8) END"
)
_TURN_KEY = (
    f"CASE WHEN ((CASE [__core__].core_json_type(payload_json,N'$',N'turn_id') WHEN 0 THEN "
    f"'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN "
    f"'array' WHEN 5 THEN 'object' END)='string') AND REGEXP_LIKE("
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
            f") AND ((CASE [__core__].core_json_type(payload_json,N'$',N'turn_id') WHEN 0 THEN "
            f"'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 "
            f"THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
            f"CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N"
            f"'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(turn_id)s)) "
            f"AND (%(before_sequence)s IS NULL OR sequence<%(before_sequence)s) ORDER BY "
            f"sequence OFFSET 0 ROWS FETCH NEXT 9 ROWS ONLY"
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
            f"COLLATE Latin1_General_100_BIN2_UTF8, facts.sequence"
        ),
        _KINDS,
    )


def idle_head(connection):
    return row(
        connection,
        (
            f"SELECT id,sequence FROM events WHERE event_type IN ("
            f"{_TYPE_LIST}"
            f") ORDER BY sequence DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
        ),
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
            f"BY candidates.turn_id COLLATE Latin1_General_100_BIN2_UTF8"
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
            f") AND ((CASE [__core__].core_json_type(payload_json,N'$',N'conversation_id') WHEN "
            f"0 THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' "
            f"WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
            f"CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'conversati"
            f"on_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(conve"
            f"rsation_id)s))), candidates AS (SELECT a.turn_id,a.sequence AS accepted_sequence "
            f"FROM facts a WHERE a.event_type='kernel.conversation.turn.accepted'"
            f"{latest}"
            f" UNION SELECT turn_id,COALESCE((SELECT MIN(sequence) FROM facts WHERE "
            f"facts.turn_id=conversation_agent_turns.turn_id AND "
            f"event_type='kernel.conversation.turn.accepted'),accepted_event_sequence) FROM "
            f"conversation_agent_turns WHERE conversation_id=%(conversation_id)s"
            f"{projected}"
            f"), inventory AS (SELECT turn_id,MIN(accepted_sequence) AS accepted_sequence FROM "
            f"candidates GROUP BY turn_id) SELECT turn_id FROM inventory WHERE turn_id IS NULL "
            f"OR ((%(after_sequence)s IS NULL OR accepted_sequence>%(after_sequence)s) AND "
            f"(%(before_sequence)s IS NULL OR accepted_sequence<%(before_sequence)s)) ORDER BY "
            f"CASE WHEN turn_id IS NULL THEN 0 ELSE 1 END,accepted_sequence "
            f"{('DESC' if terminal else 'ASC')}"
            f" OFFSET 0 ROWS FETCH NEXT %(limit)s ROWS ONLY"
        ),
        _KINDS
        | {
            "conversation_id": conversation_id,
            "after_sequence": after_sequence,
            "before_sequence": before_sequence,
            "limit": limit,
        },
    )
