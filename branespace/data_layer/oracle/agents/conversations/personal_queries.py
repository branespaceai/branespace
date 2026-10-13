"""Native, bounded-cursor inventories for canonical personal worker custody."""

from branespace.data_layer.oracle.database.statements import iter_rows, row, rows
from branespace.kernel.domain.agents.sessions.personal_turns import TURN_EVENT_TYPES

_KINDS = {f"kind{index}": kind for index, kind in enumerate(TURN_EVENT_TYPES)}
_TYPE_LIST = ",".join(":" + name for name in _KINDS)
_IDENTITY = "JSON_VALUE(payload_json, '$.turn_id' RETURNING VARCHAR2(36) NULL ON ERROR)"
_TURN_KEY = (
    "CASE WHEN JSON_EXISTS(payload_json, '$?(@.turn_id.type() == \"string\")') "
    f"AND REGEXP_LIKE({_IDENTITY}, '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-"
    f"[0-9a-f]{{4}}-[0-9a-f]{{12}}$', 'c') THEN {_IDENTITY} END"
)


def facts(connection, turn_id, before_sequence):
    return rows(
        connection,
        f"SELECT * FROM events WHERE event_type IN ({_TYPE_LIST}) "
        "AND JSON_EXISTS(payload_json, '$?(@.turn_id.type() == \"string\" && @.turn_id == $identity)' "
        'PASSING :turn_id AS "identity") '
        "AND (:before_sequence IS NULL OR sequence<:before_sequence) "
        "ORDER BY sequence FETCH FIRST 9 ROWS ONLY",
        _KINDS | {"turn_id": turn_id, "before_sequence": before_sequence},
    )


def active_candidates(connection):
    return iter_rows(
        connection,
        f"WITH facts AS (SELECT events.*, {_TURN_KEY} AS candidate_turn_id, "
        f"ROW_NUMBER() OVER (PARTITION BY {_TURN_KEY} ORDER BY sequence) AS first_rank "
        f"FROM events WHERE event_type IN ({_TYPE_LIST})), "
        "candidates AS (SELECT candidate_turn_id AS turn_id FROM facts "
        "UNION SELECT turn_id FROM conversation_agent_turns) "
        "SELECT candidates.turn_id AS selected_turn_id, "
        "CASE WHEN projected.turn_id IS NOT NULL THEN 1 ELSE 0 END AS candidate_projected, "
        "projected.state AS candidate_state, projected.history_id AS candidate_history_id, facts.* "
        "FROM candidates LEFT JOIN conversation_agent_turns projected ON projected.turn_id=candidates.turn_id "
        "LEFT JOIN facts ON facts.candidate_turn_id=candidates.turn_id "
        "AND facts.first_rank<=9 AND (projected.turn_id IS NULL "
        "OR projected.state IN ('completed','failed','cancelled','outcome_unknown')) "
        "ORDER BY candidates.turn_id COLLATE BINARY NULLS FIRST, facts.sequence",
        _KINDS,
    )


def idle_head(connection):
    return row(
        connection,
        f"SELECT id,sequence FROM events WHERE event_type IN ({_TYPE_LIST}) "
        "ORDER BY sequence DESC FETCH FIRST 1 ROW ONLY",
        _KINDS,
    )


def idle_candidates(connection):
    return iter_rows(
        connection,
        f"WITH candidates AS (SELECT {_TURN_KEY} AS turn_id FROM events WHERE event_type IN ({_TYPE_LIST}) "
        "UNION SELECT turn_id FROM conversation_agent_turns) "
        "SELECT candidates.turn_id, CASE WHEN projected.turn_id IS NOT NULL THEN 1 ELSE 0 END AS projected, "
        "projected.history_id, projected.state FROM candidates "
        "LEFT JOIN conversation_agent_turns projected ON projected.turn_id=candidates.turn_id "
        "ORDER BY candidates.turn_id COLLATE BINARY NULLS FIRST",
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
        f"WITH facts AS (SELECT {_TURN_KEY} AS turn_id,sequence,event_type, "
        f"ROW_NUMBER() OVER (PARTITION BY {_TURN_KEY} ORDER BY sequence DESC) AS fact_rank "
        f"FROM events WHERE event_type IN ({_TYPE_LIST}) "
        "AND JSON_EXISTS(payload_json, '$?(@.conversation_id.type() == \"string\" && @.conversation_id == $identity)' "
        'PASSING :conversation_id AS "identity")), '
        "candidates AS (SELECT a.turn_id,a.sequence AS accepted_sequence FROM facts a "
        "WHERE a.event_type='kernel.conversation.turn.accepted'"
        + latest
        + " UNION SELECT turn_id,COALESCE((SELECT MIN(sequence) FROM facts "
        "WHERE facts.turn_id=conversation_agent_turns.turn_id "
        "AND event_type='kernel.conversation.turn.accepted'),accepted_event_sequence) "
        "FROM conversation_agent_turns WHERE conversation_id=:conversation_id"
        + projected
        + "), inventory AS (SELECT turn_id,MIN(accepted_sequence) AS accepted_sequence "
        "FROM candidates GROUP BY turn_id) "
        "SELECT turn_id FROM inventory WHERE turn_id IS NULL OR "
        "((:after_sequence IS NULL OR accepted_sequence>:after_sequence) "
        "AND (:before_sequence IS NULL OR accepted_sequence<:before_sequence)) "
        "ORDER BY CASE WHEN turn_id IS NULL THEN 0 ELSE 1 END,accepted_sequence "
        + ("DESC" if terminal else "ASC")
        + " FETCH FIRST :limit ROWS ONLY",
        _KINDS
        | {
            "conversation_id": conversation_id,
            "after_sequence": after_sequence,
            "before_sequence": before_sequence,
            "limit": limit,
        },
    )
