"""Conversation-scoped candidate selection for native personal turn readers.

Canonical and projected identities both select candidates. Once selected, all
of a turn's lifecycle facts are read, including facts naming another conversation.
The existing domain validators still decide whether a candidate is active or has
a valid terminal closure. Global worker inventories keep their separate query.
"""

from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.kernel.domain.agents.sessions.personal_turns import TURN_EVENT_TYPES


def conversation_candidate_query(
    *,
    turn_key: str,
    conversation_key: str,
    conversation_bind: str,
    ordering: str,
    history_column: bool = True,
) -> str:
    """Compose closed adapter SQL fragments; values are supplied as native binds."""
    kinds = ",".join("'" + kind + "'" for kind in TURN_EVENT_TYPES)
    history = "projected.history_id AS candidate_history_id," if history_column else ""
    return f"""
        WITH candidates AS (
            SELECT {turn_key} AS turn_id FROM events
            WHERE event_type IN ({kinds}) AND {conversation_key}={conversation_bind}
            UNION SELECT turn_id FROM conversation_agent_turns
            WHERE conversation_id={conversation_bind}
        ), facts AS (
            SELECT events.*, {turn_key} AS candidate_turn_id,
                ROW_NUMBER() OVER (PARTITION BY {turn_key} ORDER BY sequence) AS first_rank
            FROM events WHERE event_type IN ({kinds})
                AND {turn_key} IN (SELECT turn_id FROM candidates)
        )
        SELECT candidates.turn_id AS selected_turn_id,
            CASE WHEN projected.turn_id IS NOT NULL THEN 1 ELSE 0 END AS candidate_projected,
            projected.state AS candidate_state, {history} facts.*
        FROM candidates
        LEFT JOIN conversation_agent_turns projected ON projected.turn_id=candidates.turn_id
        LEFT JOIN facts ON facts.candidate_turn_id=candidates.turn_id AND facts.first_rank<=9
            AND (projected.turn_id IS NULL OR projected.state IN
                ('completed','failed','cancelled','outcome_unknown'))
        ORDER BY {ordering}, facts.sequence
    """


def conversation_inventory_parts(
    conversation_id, *, dialect, after_sequence, before_sequence, limit, terminal,
):
    """The original canonical/projection inventory, also composable in a closed read.

    Do not select only an expected turn. Missing projections, conflicting accepted
    coordinates and native malformed-identity sentinels must still be observable.
    """
    native = _Native(dialect)
    bind, table = native.bind, native.table
    turn = native.identity("turn_id").replace("e.payload_json", "payload_json")
    if dialect in ("sqlite", "postgresql"):
        conversation = native.identity("conversation_id").replace("e.payload_json", "payload_json")
        match = conversation + "=" + bind("pi_conversation")
    else:
        match = native.match("conversation_id", value=bind("pi_conversation")).replace(
            "e.payload_json", "payload_json")
    parameters = {"pi_conversation": conversation_id}
    parameters.update({f"pi_kind{i}": value for i, value in enumerate(TURN_EVENT_TYPES)})
    kinds = ",".join(bind(f"pi_kind{i}") for i in range(len(TURN_EVENT_TYPES)))
    latest = (
        " AND EXISTS (SELECT 1 FROM pi_facts z WHERE z.turn_id=a.turn_id "
        "AND z.fact_rank=1 AND z.event_type IN ('kernel.conversation.turn.completed',"
        "'kernel.conversation.turn.failed','kernel.conversation.turn.cancelled'))"
        if terminal else ""
    )
    # SQLite/PostgreSQL previously joined accepted facts to the same inventory;
    # that join excludes NULL identities. Native typed readers preserve NULL
    # sentinels ahead of the cursor so malformed facts cannot disappear.
    if dialect in ("sqlite", "postgresql"):
        latest = " AND a.turn_id IS NOT NULL" + latest
    elif terminal:
        latest = " AND (a.turn_id IS NULL OR " + latest.removeprefix(" AND ") + ")"
    projected = " AND state IN ('completed','failed','cancelled')" if terminal else ""
    ctes = [
        f"pi_facts AS (SELECT {turn} AS turn_id,sequence,event_type,ROW_NUMBER() OVER "
        f"(PARTITION BY {turn} ORDER BY sequence DESC) AS fact_rank FROM {table('events')} "
        f"WHERE event_type IN ({kinds}) AND ({match}))",
        "pi_candidates AS (SELECT a.turn_id,a.sequence AS accepted_sequence FROM pi_facts a "
        "WHERE a.event_type='kernel.conversation.turn.accepted'" + latest +
        " UNION SELECT turn_id,COALESCE((SELECT MIN(sequence) FROM pi_facts "
        "WHERE pi_facts.turn_id=t.turn_id AND event_type='kernel.conversation.turn.accepted'),"
        f"accepted_event_sequence) FROM {table('conversation_agent_turns')} t "
        f"WHERE conversation_id={bind('pi_conversation')}" + projected + ")",
        "pi_inventory AS (SELECT turn_id,MIN(accepted_sequence) AS accepted_sequence "
        "FROM pi_candidates GROUP BY turn_id)",
    ]
    filters = []
    for name, value, operator in (("after", after_sequence, ">"), ("before", before_sequence, "<")):
        if value is not None:
            parameters["pi_" + name] = value
            filters.append("accepted_sequence" + operator + bind("pi_" + name))
    where = " AND ".join(filters) or "1=1"
    order = "accepted_sequence " + ("DESC" if terminal else "ASC")
    if dialect not in ("sqlite", "postgresql"):
        where = "turn_id IS NULL OR (" + where + ")"
        order = "CASE WHEN turn_id IS NULL THEN 0 ELSE 1 END," + order
    parameters["pi_limit"] = limit
    query = "SELECT turn_id FROM pi_inventory WHERE " + where + " ORDER BY " + order
    query += (
        " OFFSET 0 ROWS FETCH NEXT " + bind("pi_limit") + " ROWS ONLY" if dialect == "sqlserver" else
        " FETCH FIRST " + bind("pi_limit") + " ROWS ONLY" if dialect == "oracle" else
        " LIMIT " + bind("pi_limit")
    )
    return ctes, query, parameters


def conversation_inventory_query(conversation_id, **selectors):
    ctes, query, parameters = conversation_inventory_parts(conversation_id, **selectors)
    return "WITH " + ",".join(ctes) + " " + query, parameters
