"""Shared bounded projection and canonical challenge query parts for turns."""

from functools import lru_cache

from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder
from branespace.data_layer.common.agent_custody.graph_sets.write import (
    RelationProjectionWriter,
    _graph_insert,
)
from branespace.data_layer.common.agent_custody.turns.graph import _EVENT_FIELDS as EVENT_FIELDS
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)

TURN_FIELDS = tuple(
    name
    for name in AgentSessionTurnRecord.__dataclass_fields__
    if name not in {"selection", "attachments", "attachment_egress_confirmed"}
)
SELECTION_FIELDS = tuple(AgentSessionTurnSelection.__dataclass_fields__)
MUTABLE_TURN_FIELDS = (
    "state",
    "revision",
    "claimed_generation_id",
    "agent_run_invocation_id",
    "job_id",
    "run_id",
    "move_id",
    "output_message_id",
    "output_content_object_id",
    "latest_event_id",
    "latest_event_sequence",
    "reason_code",
    "reason",
    "updated_at",
    "started_at",
    "terminal_at",
)


def turn_projection_parts(turn_id, *, dialect):
    native = _Native(dialect)
    bind, table = native.bind, native.table
    history_field = "history_transition_id" if dialect == "sqlite" else "history_id"
    return (
        [
            f"iv_projection AS (SELECT * FROM {table('conversation_agent_turns')} "
            f"WHERE turn_id={bind('iv_turn_id')})"
        ],
        [
            "SELECT 'iv_projection' AS record_role,turn_id AS record_key,0 AS record_position "
            "FROM iv_projection"
        ],
        [
            f"iv_turn.{name} AS iv_turn_{name}"
            for name in (*TURN_FIELDS, *SELECTION_FIELDS, history_field)
        ],
        [
            "LEFT JOIN iv_projection iv_turn ON k.record_role='iv_projection' "
            "AND iv_turn.turn_id=k.record_key"
        ],
        {"iv_turn_id": turn_id},
    )


def turn_challenge_parts(*, dialect, challenge_fields):
    native = _Native(dialect)
    bind, table = native.bind, native.table
    # The challenge selector comes from the bounded canonical lifecycle, never
    # from a caller or the mutable turn projection.
    return (
        [
            f"iv_challenge_ids AS (SELECT {native.identity('initial_challenge_id')} AS challenge_id "
            "FROM ft_turn_lifecycle l "
            + ("CROSS JOIN " if dialect == "sqlite" else "JOIN ")
            + f"{table('events')} e ON e.id=l.id "
            f"WHERE l.ordinal<=6 AND e.event_type={bind('iv_bound_kind')})",
            f"iv_challenges AS (SELECT c.* FROM {table('agent_run_sequential_supervised_challenges')} c "
            "WHERE c.challenge_id IN (SELECT challenge_id FROM iv_challenge_ids))",
        ],
        [
            "SELECT 'iv_challenge' AS record_role,challenge_id AS record_key,0 AS record_position "
            "FROM iv_challenges"
        ],
        [f"iv_challenge.{name} AS iv_challenge_{name}" for name in challenge_fields],
        [
            "LEFT JOIN iv_challenges iv_challenge ON k.record_role='iv_challenge' "
            "AND iv_challenge.challenge_id=k.record_key"
        ],
        {"iv_bound_kind": FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE},
    )


def insert_turn_attachments(connection, record, relation_ids, *, dialect):
    columns = (
        "turn_id",
        "position",
        "relation_id",
        "artifact_id",
        "artifact_version_id",
        "content_object_id",
        "display_name",
        "media_type",
        "size_bytes",
        "egress_confirmed",
    )
    rows = tuple(
        (
            record.turn_id,
            item.position,
            relation_id,
            item.artifact_id,
            item.artifact_version_id,
            item.content_object_id,
            item.display_name,
            item.media_type,
            item.size_bytes,
            1,
        )
        for item, relation_id in zip(record.attachments, relation_ids, strict=True)
    )
    _graph_insert(
        RelationProjectionWriter(connection, None, dialect),
        "conversation_agent_turn_attachments",
        columns,
        rows,
    )


@lru_cache(maxsize=5)
def _projection_query(dialect):
    native = _Native(dialect)
    table, bind = native.table, native.bind
    columns = (
        "t.*,CASE WHEN EXISTS (SELECT 1 FROM "
        + table("conversation_agent_turn_attachments")
        + " a WHERE a.turn_id=t.turn_id) THEN 1 ELSE 0 END AS has_attachments"
    )
    source = table("conversation_agent_turns") + " t"
    if dialect != "sqlite":
        columns += "," + ",".join("e." + name + " AS acceptance_" + name for name in EVENT_FIELDS)
        source += " LEFT JOIN " + table("events") + " e ON e.id=t.accepted_event_id"
        columns += (
            ",CASE WHEN EXISTS (SELECT 1 FROM "
            + table("relation_participants")
            + " p JOIN "
            + table("relations")
            + " r ON r.id=p.relation_id WHERE p.target_type='brane' "
            + "AND p.target_id=t.turn_id AND r.relation_type="
            + bind("kind")
            + ") THEN 1 ELSE 0 END AS has_attachment_edges"
        )
    return "SELECT " + columns + " FROM " + source + " WHERE t.turn_id=" + bind("identity")


def read_projection(
    connection, turn_id, *, dialect, decode_with_attachments, original, decode_empty=None
):
    from branespace.data_layer.common.agent_custody.currentness.parents import _read

    params = {"identity": turn_id}
    if dialect != "sqlite":
        params["kind"] = CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE
    rows = _read(connection, _projection_query(dialect), params, dialect=dialect, bound=1)
    if not rows:
        return None
    row = rows[0]
    if row["has_attachments"] or not original:
        return decode_with_attachments(row)
    if dialect == "sqlite":
        return decode_empty(row)
    try:
        accepted = (
            None
            if row["acceptance_id"] is None
            else event_decoder(dialect)({name: row["acceptance_" + name] for name in EVENT_FIELDS})
        )
        if (
            accepted is None
            or accepted.id != row["accepted_event_id"]
            or accepted.sequence != row["accepted_event_sequence"]
            or accepted.event_type != AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE
            or accepted.source != AGENT_SESSION_TURN_EVENT_SOURCE
            or accepted.payload.get("turn_id") != turn_id
            or to_json_compatible(accepted.payload.get("attachments", [])) != []
            or accepted.payload.get("attachment_egress_confirmed", False) is not False
            or row["has_attachment_edges"]
        ):
            raise ValueError
    except KeyError, TypeError, ValueError, RecursionError:
        raise AgentSessionTurnValidationError(
            "Accepted turn attachment projection is unavailable."
        ) from None
    return AgentSessionTurnRecord(
        **{name: row[name] for name in TURN_FIELDS},
        selection=AgentSessionTurnSelection(**{name: row[name] for name in SELECTION_FIELDS}),
        attachments=(),
        attachment_egress_confirmed=False,
    )


def event_text(dialect, field, *, value="payload_json"):
    """Read a string field without narrowing it to a UUID or coercing other types."""
    if dialect == "sqlite":
        return f"CASE WHEN json_type({value},'$.{field}')='text' THEN json_extract({value},'$.{field}') END"
    if dialect == "postgresql":
        return f"CASE WHEN jsonb_typeof({value}::jsonb->'{field}')='string' THEN {value}::jsonb->>'{field}' END"
    if dialect == "mysql":
        return (
            f"CASE WHEN JSON_TYPE(JSON_EXTRACT({value},'$.{field}')) "
            f"COLLATE utf8mb4_0900_bin='STRING' THEN JSON_UNQUOTE(JSON_EXTRACT({value},'$.{field}')) "
            "COLLATE utf8mb4_0900_bin END"
        )
    if dialect == "oracle":
        return (
            f"CASE WHEN JSON_EXISTS({value}, '$?(@.{field}.type() == \"string\")') THEN "
            f"JSON_VALUE({value},'$.{field}' RETURNING VARCHAR2(4000) NULL ON ERROR) END"
        )
    if dialect == "sqlserver":
        return (
            f"CASE WHEN [__core__].core_json_type({value},N'$',N'{field}')=1 "
            f"THEN [__core__].core_json_scalar({value},N'$',N'{field}',N'1') END"
        )
    raise ValueError("Unknown event storage dialect.")
