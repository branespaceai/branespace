"""Bounded current intake locators on the caller's already admitted transaction.

The canonical source and physical projection are both candidates. Settled
history is inspected by explicit owner queries, not by every new submission.
"""

from functools import lru_cache

from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict

_FAMILIES = (
    (
        "routing",
        "conversation_routing_attempts",
        "attempt_id",
        "conversation_id",
        "'submitted','failed','outcome_unknown','cancelled'",
        1,
    ),
    (
        "pending",
        "conversation_pending_inputs",
        "input_id",
        "session_id",
        "'completed','removed'",
        16,
    ),
    (
        "occurrence",
        "scheduled_occurrences",
        "occurrence_id",
        "session_id",
        "'completed','failed','cancelled','outcome_unknown','skipped'",
        4,
    ),
)


def _parameter(dialect, name):
    return ":" + name if dialect in {"sqlite", "oracle"} else "%(" + name + ")s"


@lru_cache(maxsize=30)
def _candidate_query(dialect, kind, table, key, session_key, terminal, bound, *, restored):
    """Compile only fixed dialect/family shapes. All conversation and claim data bind at use."""
    conversation, boundary, claim = (_parameter(dialect, name) for name in ("conversation", "boundary", "claim"))
    projection_scope = (
        f"(CASE WHEN p.state NOT IN ({terminal}) THEN p.{session_key} END)"
        if dialect == "oracle"
        else f"p.{session_key}"
    )
    projection_candidate = (
        " AND p.intake_candidate=1" if dialect in {"mysql", "sqlserver"} else ""
    )
    projection_state = (
        "1=1" if dialect in {"mysql", "sqlserver"} else f"p.state NOT IN ({terminal})"
    )
    projection_index = (
        f" INDEXED BY intake_{kind}_projection"
        if dialect == "sqlite"
        else f" WITH (INDEX(intake_{kind}_projection))"
        if dialect == "sqlserver"
        else f" FORCE INDEX (intake_{kind}_projection)"
        if dialect == "mysql"
        else ""
    )
    session_index = " FORCE INDEX (intake_current_session)" if dialect == "mysql" else ""
    origin_index = " FORCE INDEX (intake_current_origin)" if dialect == "mysql" else ""
    branches = (
        f"""SELECT record_id,latest_event_id,event_sequence FROM conversation_intake_heads{session_index}
        WHERE kind='{kind}' AND candidate=1 AND session_id={conversation}
            AND first_sequence>={boundary}""",
        f"""SELECT record_id,latest_event_id,event_sequence FROM conversation_intake_heads{origin_index}
        WHERE kind='{kind}' AND candidate=1 AND origin_session_id={conversation}
            AND first_sequence>={boundary}""",
        f"""SELECT p.{key},h.latest_event_id,h.event_sequence FROM {table} p{projection_index}
        LEFT JOIN conversation_intake_heads h ON h.kind='{kind}' AND h.record_id=p.{key}
        WHERE {projection_scope}={conversation} AND {projection_state}{projection_candidate}
            AND (h.first_sequence>={boundary} OR h.record_key IS NULL)""",
        f"""SELECT record_id,latest_event_id,event_sequence FROM conversation_intake_heads
        WHERE kind='{kind}' AND record_id={claim}""",
        f"""SELECT p.{key},h.latest_event_id,h.event_sequence FROM {table} p
        LEFT JOIN conversation_intake_heads h ON h.kind='{kind}' AND h.record_id=p.{key}
        WHERE p.{key}={claim}""",
    )

    if restored:
        # Intact prior reservations no longer compete. Return only evidence of
        # an inconsistent projection, a change across restoration, or an
        # orphaned managed origin, to the ordinary validating owner.
        invalid = [
            f"NOT EXISTS (SELECT 1 FROM {table} p WHERE p.{key}=h.record_id"
            " AND p.latest_event_id=h.latest_event_id)",
            "EXISTS (SELECT 1 FROM events t WHERE t.event_type='kernel.storage.history_transitioned.v1'"
            " AND t.sequence>h.first_sequence AND t.sequence<=h.event_sequence)",
        ]
        if kind == "pending":
            capture_id = _Native(dialect).match(
                "input_id", value="+h.record_id" if dialect == "sqlite" else "h.record_id"
            )
            invalid.append(
                "(NOT EXISTS (SELECT 1 FROM managed_pending_input_origins m WHERE m.input_id=h.record_id)"
                " AND EXISTS (SELECT 1 FROM events e WHERE e.event_type='kernel.conversation_inputs.origin.captured'"
                f" AND {capture_id}))"
            )
        for column, index in (("session_id", session_index), ("origin_session_id", origin_index)):
            branches += (f"""SELECT h.record_id,h.latest_event_id,h.event_sequence
                FROM conversation_intake_heads h{index}
                WHERE h.kind='{kind}' AND h.candidate=1 AND h.{column}={conversation}
                    AND h.first_sequence<{boundary}
                    AND ({" OR ".join(invalid)})""",)

    def limited(sql, maximum=bound + 1):
        if dialect == "sqlserver":
            return sql.replace("SELECT ", f"SELECT TOP ({maximum}) ", 1)
        if dialect == "oracle":
            return sql + f" FETCH FIRST {maximum} ROWS ONLY"
        return sql + f" LIMIT {maximum}"

    # Bound every branch before UNION/sort, including corrupt excess owners.
    union = " UNION ".join(
        f"SELECT * FROM ({limited(branch)}) branch_{i}" for i, branch in enumerate(branches)
    )
    return (
        "WITH candidates AS ("
        + union
        + ") "
        + limited("SELECT * FROM candidates ORDER BY event_sequence,record_id")
    )


def read_current_intake(read, conversation_id, *, dialect, claims=None):
    """Return raw canonical rows and projections; existing owners validate them."""
    if dialect not in {"sqlite", "postgresql", "mysql", "oracle", "sqlserver"}:
        raise ValueError("Unknown intake SQL dialect.")
    claims = {} if claims is None else claims
    if set(claims) - {"routing", "pending", "occurrence"}:
        raise ValueError("Unknown intake claim kind.")

    current = read(
        "SELECT COALESCE(MAX(sequence),0) AS boundary FROM events "
        "WHERE event_type='kernel.storage.history_transitioned.v1'",
        {},
    )[0]["boundary"]
    events, projections = [], []
    for kind, table, key, session_key, terminal, bound in _FAMILIES:
        parameters = {
            "conversation": conversation_id,
            "boundary": current,
            "claim": claims.get(kind),
        }
        query = _candidate_query(dialect, kind, table, key, session_key, terminal, bound,
                                 restored=bool(current))
        candidates = read(query, parameters)
        if len(candidates) > bound:
            raise PendingInputConflict("Current intake candidates exceed their bound.")
        event_ids = tuple(
            dict.fromkeys(
                row["latest_event_id"] for row in candidates if row["latest_event_id"] is not None
            )
        )
        record_ids = tuple(
            dict.fromkeys(row["record_id"] for row in candidates if row["record_id"] is not None)
        )

        def selected(table_name, column, values, *, ordered=False):
            if not values:
                return []
            bindings = {f"value_{i}": value for i, value in enumerate(values)}
            slots = ",".join(_parameter(dialect, name) for name in bindings)
            return [
                dict(row)
                for row in read(
                    f"SELECT * FROM {table_name} WHERE {column} IN ({slots})"
                    + (" ORDER BY sequence" if ordered else ""),
                    bindings,
                )
            ]

        events.extend(selected("events", "id", event_ids, ordered=True))
        records = selected(table, key, record_ids)
        if dialect == "sqlserver":
            for record in records:
                del record["intake_candidate"]
        projections.append(records)
    return events, projections
