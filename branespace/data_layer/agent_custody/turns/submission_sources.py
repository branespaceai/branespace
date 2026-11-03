"""Bounded first-submission acquisition under one private metadata snapshot.

This read proves only the disclosed submission, never later execution state.
The caller owns the snapshot, scope admission, native executor and history reader.
"""

from collections import defaultdict

from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError, ResourceOwnership
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    require_content_read_limit,
    verified_structured_content,
)
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)

_EVENT_COLUMNS = (
    "sequence",
    "id",
    "event_type",
    "actor_id",
    "source",
    "payload_json",
    "created_at",
)
_BRANE_COLUMNS = ("id", "brane_type", "source_event_id", "created_at")
_RELATION_COLUMNS = (
    "id",
    "relation_type",
    "source_event_id",
    "created_at",
    "weight",
    "schema_version",
)
_PARTICIPANT_COLUMNS = ("position", "role", "target_type", "target_id")
_ACCEPTED = "kernel.conversation.turn.accepted"


def _select(alias, fields):
    return ",".join(f"{alias}.{key} AS {alias}_{key}" for key in fields)


def _record(row, alias, fields):
    return {key: row[alias + "_" + key] for key in fields}


def _bind(dialect, name):
    return ":" + name if dialect in {"sqlite", "oracle"} else "%(" + name + ")s"


def _wanted(dialect, values, columns):
    parameters, statements = {}, []
    for index, values_row in enumerate(values):
        parts = [f"{index} AS slot"]
        for column, value in zip(columns, values_row, strict=True):
            name = f"wanted_{index}_{column}"
            parameters[name] = value
            bind = _bind(dialect, name)
            # PostgreSQL's standalone UNION parameters need an explicit text type.
            if dialect == "postgresql":
                bind = f"CAST({bind} AS text)"
            parts.append(f"{bind} AS {column}")
        statements.append(
            "SELECT " + ",".join(parts) + (" FROM dual" if dialect == "oracle" else "")
        )
    return " UNION ALL ".join(statements), parameters


def _json_string(dialect, field):
    value = "payload_json"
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
            f'CASE WHEN JSON_EXISTS({value}, \'$?(@.{field}.type() == "string")\') THEN '
            f"JSON_VALUE({value},'$.{field}' RETURNING VARCHAR2(4000) NULL ON ERROR) END"
        )
    if dialect == "sqlserver":
        return (
            f"CASE WHEN [__core__].core_json_type({value},N'$',N'{field}')=1 "
            f"THEN [__core__].core_json_scalar({value},N'$',N'{field}',N'1') END"
        )
    raise ValueError("First submission dialect is invalid.")


def _sources(dialect, read, conversation_ids, principal_scope, current):
    wanted, values = _wanted(dialect, ((key,) for key in conversation_ids), ("conversation_id",))
    values |= {"principal": principal_scope.principal_id, "space": principal_scope.private_space_id}
    canonical_key = _json_string(dialect, "conversation_id")
    source_index = " INDEXED BY events_accepted_conversation" if dialect == "sqlite" else ""
    source_history, history_join = "t.history_id", ""
    if dialect == "sqlite":
        values["initial_history"] = current.identity.history_id
        source_history = (
            "CASE WHEN t.history_transition_id IS NULL THEN :initial_history "
            "WHEN h.event_type='kernel.storage.history_transitioned.v1' "
            "AND json_type(h.payload_json,'$.history_id')='text' "
            "THEN json_extract(h.payload_json,'$.history_id') END"
        )
        history_join = "LEFT JOIN events h ON h.id=t.history_transition_id"
    statement = f"""
        WITH wanted AS ({wanted}), first_acceptance AS (
            SELECT {canonical_key} AS conversation_id, MIN(sequence) AS sequence
            FROM events{source_index} WHERE event_type='{_ACCEPTED}'
                AND {_accepted_selector(dialect, 'conversation_id')}
            GROUP BY {canonical_key}
        )
        SELECT w.slot,w.conversation_id,own.ownership_relation_id,own.source_event_id,
            t.turn_id,t.submitted_message_id,t.submitted_content_object_id,
            t.accepted_event_id,t.accepted_event_sequence,
            {source_history} AS source_history_id,
            {_select("a", _EVENT_COLUMNS)}
        FROM wanted w JOIN resource_ownerships own ON own.resource_id=w.conversation_id
            AND own.principal_id={_bind(dialect, "principal")}
            AND own.private_space_id={_bind(dialect, "space")}
        LEFT JOIN conversation_agent_turns t ON t.conversation_id=w.conversation_id
            AND t.accepted_event_sequence=(SELECT MIN(first.accepted_event_sequence)
                FROM conversation_agent_turns first WHERE first.conversation_id=w.conversation_id)
        {history_join}
        LEFT JOIN first_acceptance f ON f.conversation_id=w.conversation_id
        LEFT JOIN events a ON a.sequence=f.sequence ORDER BY w.slot
    """
    return read(statement, values)


def _acceptance_counts(dialect, read, sources):
    wanted, values = _wanted(dialect, ((item["turn_id"],) for item in sources), ("turn_id",))
    key = _json_string(dialect, "turn_id")
    source_index = " INDEXED BY events_accepted_turn" if dialect == "sqlite" else ""
    return {
        item["slot"]: item["total"]
        for item in read(
            f"WITH wanted AS ({wanted}), counts AS (SELECT {key} AS turn_id,COUNT(*) AS total "
            f"FROM events{source_index} WHERE event_type='{_ACCEPTED}' "
            f"AND {_accepted_selector(dialect, 'turn_id')} "
            f"GROUP BY {key}) SELECT w.slot,COALESCE(c.total,0) AS total FROM wanted w "
            "LEFT JOIN counts c ON c.turn_id=w.turn_id",
            values,
        )
    }


def _accepted_selector(dialect, field):
    """Use a bounded candidate index without replacing the full typed equality."""
    value = _json_string(dialect, field)
    wanted = f"SELECT {field} FROM wanted"
    if dialect == "sqlserver":
        exact = (
            f"CONVERT(varbinary(max),{value}) IN "
            f"(SELECT CONVERT(varbinary(max),{field}) FROM wanted)"
        )
    else:
        exact = f"{value} IN ({wanted})"
    if dialect == "sqlite":
        return exact
    if dialect == "postgresql":
        candidate = f"left({value},36)"
    elif dialect in {"mysql", "sqlserver"}:
        candidate = "accepted_" + field.removesuffix("_id") + "_prefix"
    elif dialect == "oracle":
        candidate = (
            f"CASE WHEN event_type='{_ACCEPTED}' THEN "
            f"JSON_VALUE(payload_json,'$.{field}.stringOnly()' "
            "RETURNING VARCHAR2(36) NULL ON ERROR) END"
        )
    else:
        raise ValueError("First submission dialect is invalid.")
    candidates = f"{candidate} IN ({wanted})"
    if dialect == "sqlserver":
        # The native candidate function is total even for duplicate JSON keys.
        # Ambiguity must reach the original strict decoder rather than vanish
        # behind an index or become a new canonical-write rejection.
        candidates = f"({candidates} OR {candidate}=N'#')"
    return f"{candidates} AND {exact}"


def _bounded_relations(dialect):
    select = "SELECT TOP (2)" if dialect == "sqlserver" else "SELECT"
    limit = (
        " LIMIT 2"
        if dialect in {"sqlite", "postgresql", "mysql"}
        else " FETCH FIRST 2 ROWS ONLY"
        if dialect == "oracle"
        else ""
    )
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    candidates = (
        f"{select} r.id FROM relation_participants target {join} relations r ON r.id=target.relation_id "
        "WHERE target.target_type='brane' AND target.target_id=w.target_id "
        "AND r.relation_type=w.kind ORDER BY r.id" + limit
    )
    if dialect == "sqlite":
        return "CROSS JOIN relations candidate ON candidate.id IN (" + candidates + ")"
    if dialect in {"postgresql", "mysql"}:
        return "CROSS JOIN LATERAL (" + candidates + ") candidate"
    return "CROSS APPLY (" + candidates + ") candidate"


def _bounded_participants(dialect):
    if dialect == "sqlite":
        return (
            "LEFT JOIN relation_participants p ON p.relation_id=r.id AND p.position IN "
            "(SELECT position FROM relation_participants WHERE relation_id=r.id ORDER BY position LIMIT 3)"
        )
    select = "SELECT TOP (3)" if dialect == "sqlserver" else "SELECT"
    limit = (
        " LIMIT 3"
        if dialect in {"postgresql", "mysql"}
        else " FETCH FIRST 3 ROWS ONLY"
        if dialect == "oracle"
        else ""
    )
    source = (
        f"{select} * FROM relation_participants WHERE relation_id=r.id ORDER BY position" + limit
    )
    if dialect in {"postgresql", "mysql"}:
        return "LEFT JOIN LATERAL (" + source + ") p ON TRUE"
    return "OUTER APPLY (" + source + ") p"


def _graph(dialect, read, sources):
    requested_branes, requested_relations = [], []
    for item in sources:
        conversation, turn, message = (
            item[key] for key in ("conversation_id", "turn_id", "submitted_message_id")
        )
        requested_branes.extend(((conversation,), (turn,), (message,)))
        requested_relations.extend(
            (
                ("core.conversation.has_turn", turn),
                ("core.conversation.turn.submitted_message", message),
                ("core.conversation.has_message", message),
                ("core.message.has_content_object", message),
            )
        )
    wanted, values = _wanted(dialect, requested_branes, ("brane_id",))
    branes = {
        item["slot"]: item
        for item in read(
            f"WITH wanted AS ({wanted}) SELECT w.slot,{_select('b', _BRANE_COLUMNS)},"
            f"{_select('e', _EVENT_COLUMNS)} FROM wanted w LEFT JOIN branes b ON b.id=w.brane_id "
            "LEFT JOIN events e ON e.id=b.source_event_id ORDER BY w.slot",
            values,
        )
    }
    wanted, values = _wanted(dialect, requested_relations, ("kind", "target_id"))
    relations = defaultdict(list)
    statement = f"""
        WITH wanted AS ({wanted}), candidates AS (
            SELECT w.slot,candidate.id FROM wanted w {_bounded_relations(dialect)}
        ), ranked AS (
            SELECT slot,id,ROW_NUMBER() OVER(PARTITION BY slot ORDER BY id) AS candidate_rank
            FROM candidates
        ) SELECT c.slot,c.candidate_rank,{_select("r", _RELATION_COLUMNS)},
                {_select("e", _EVENT_COLUMNS)},{_select("p", _PARTICIPANT_COLUMNS)}
            FROM ranked c JOIN relations r ON r.id=c.id
            LEFT JOIN events e ON e.id=r.source_event_id {_bounded_participants(dialect)}
            ORDER BY c.slot,c.candidate_rank,p.position
    """
    for item in read(statement, values):
        relations[item["slot"]].append(item)
    return branes, relations


def _require_graph(source, index, branes, relations, event):
    identifiers = (source["conversation_id"], source["turn_id"], source["submitted_message_id"])
    for offset, kind in enumerate(("core.conversation", "core.conversation.turn", "core.message")):
        row = branes[index * 3 + offset]
        brane, creation = (
            Brane(**_record(row, "b", _BRANE_COLUMNS)),
            event(_record(row, "e", _EVENT_COLUMNS)),
        )
        require_brane_fact(brane, creation, brane_type=kind)
        if (
            brane.id != identifiers[offset]
            or creation.sequence >= source["accepted_event_sequence"]
        ):
            raise ValueError
    conversation, turn, message = identifiers
    shapes = (
        (
            "core.conversation.has_turn",
            (("conversation", "brane", conversation, 1), ("turn", "brane", turn, 2)),
        ),
        (
            "core.conversation.turn.submitted_message",
            (("turn", "brane", turn, 1), ("message", "brane", message, 2)),
        ),
        (
            "core.conversation.has_message",
            (("conversation", "brane", conversation, 1), ("message", "brane", message, 2)),
        ),
        (
            "core.message.has_content_object",
            (
                ("message", "brane", message, 1),
                ("content", "object", source["submitted_content_object_id"], 2),
            ),
        ),
    )
    for offset, (kind, participants) in enumerate(shapes):
        records = relations[index * 4 + offset]
        if len(records) != 2 or any(row["candidate_rank"] != 1 for row in records):
            raise ValueError
        relation = Relation(
            **_record(records[0], "r", _RELATION_COLUMNS),
            participants=tuple(
                RelationParticipant(**_record(row, "p", _PARTICIPANT_COLUMNS)) for row in records
            ),
        )
        creation = event(_record(records[0], "e", _EVENT_COLUMNS))
        require_relation_fact(
            relation,
            creation,
            relation_type=kind,
            participants=tuple(RelationParticipant(*fields) for fields in participants),
        )
        if creation.sequence >= source["accepted_event_sequence"]:
            raise ValueError


def _contents(dialect, read, sources, max_bytes):
    wanted, values = _wanted(
        dialect,
        ((item["submitted_message_id"], item["submitted_content_object_id"]) for item in sources),
        ("message_id", "object_id"),
    )
    values["max_bytes"] = max_bytes
    size = _bind(dialect, "max_bytes")
    substring = "substr" if dialect in {"sqlite", "oracle"} else "substring"
    return {
        item["slot"]: item
        for item in read(
            f"WITH wanted AS ({wanted}) SELECT w.slot,o.size_bytes,CASE WHEN o.size_bytes<={size} "
            f"THEN {substring}(o.payload_text,1,{size}) END AS payload_text FROM wanted w "
            "JOIN structured_content_references r ON r.brane_id=w.message_id AND r.object_id=w.object_id "
            "AND r.schema_id='core.message.content.v1' JOIN structured_content_objects o ON o.object_id=r.object_id",
            values,
        )
    }


def read_first_submission_content(
    *,
    dialect,
    read,
    event,
    history,
    ownership,
    principal_scope,
    conversation_ids,
    excluded,
    max_bytes,
):
    """Return bounded exact bytes or per-item unavailability; never repair on read."""
    if (
        type(conversation_ids) is not tuple
        or len(conversation_ids) > 101
        or len(set(conversation_ids)) != len(conversation_ids)
    ):
        raise ValueError("First submission selection is invalid.")
    for key in conversation_ids:
        validate_uuid("conversation_id", key)
    require_content_read_limit(max_bytes)
    if not conversation_ids:
        return ()
    ownership.require_private_scope(principal_scope)
    selected = tuple(key for key in conversation_ids if key not in excluded)
    if not selected:
        return (None,) * len(conversation_ids)
    current = history.current()
    sources = tuple(dict(item) for item in _sources(dialect, read, selected, principal_scope, current))
    ownership._require_ownership_facts(
        tuple(
            ResourceOwnership(
                item["conversation_id"],
                principal_scope.principal_id,
                principal_scope.private_space_id,
                item["ownership_relation_id"],
                item["source_event_id"],
            )
            for item in sources
        )
    )
    sources = tuple(item for item in sources if item["turn_id"] is not None)
    if not sources:
        return (None,) * len(conversation_ids)
    counts = _acceptance_counts(dialect, read, sources)
    branes, relations = _graph(dialect, read, sources)
    contents = _contents(dialect, read, sources, max_bytes)
    result, intervals = {}, defaultdict(list)
    for index, item in enumerate(sources):
        try:
            accepted = event(_record(item, "a", _EVENT_COLUMNS))
            payload = accepted.payload
            if (
                counts[index] != 1
                or accepted.id != item["accepted_event_id"]
                or accepted.sequence != item["accepted_event_sequence"]
                or accepted.event_type != _ACCEPTED
                or accepted.source != AGENT_SESSION_TURN_EVENT_SOURCE
            ):
                raise ValueError
            for key in (
                "turn_id",
                "conversation_id",
                "submitted_message_id",
                "submitted_content_object_id",
            ):
                if payload[key] != item[key]:
                    raise ValueError
            if type(payload.get("schema_version")) is not int or payload["schema_version"] != 1:
                raise ValueError
            fact_history = validate_uuid("history_id", item["source_history_id"])
            if "managed" in payload:
                managed = payload["managed"]
                if (
                    managed["store_id"] != current.identity.store_id
                    or managed["principal_id"] != principal_scope.principal_id
                    or managed["private_space_id"] != principal_scope.private_space_id
                    or accepted.actor_id != managed["principal_id"]
                    or payload["command_origin"] != "managed.http"
                    or managed["history_id"] != fact_history
                ):
                    raise ValueError
            else:
                if accepted.actor_id != "local.node.operator" or payload["command_origin"] not in {
                    "local.cli",
                    "local.http",
                }:
                    raise ValueError
            _require_graph(item, index, branes, relations, event)
            content = contents[index]
            if type(content["size_bytes"]) is not int or content["size_bytes"] > max_bytes:
                raise ValueError
            body = verified_structured_content(
                ObjectId(item["submitted_content_object_id"]),
                content["size_bytes"],
                content["payload_text"],
            )
            result[item["conversation_id"]] = body
            intervals[fact_history].append(accepted.sequence)
        except KeyError, TypeError, ValueError, ResourceAuthorityError:
            result[item["conversation_id"]] = None
    # Distinct historical cohorts need distinct lineage proofs. A current cohort
    # is already proved by admission and the exact canonical event rows above.
    for fact_history, sequences in intervals.items():
        first, last = min(sequences), max(sequences)
        if fact_history == current.history_id and (
            current.transition_sequence is None or first >= current.transition_sequence
        ):
            continue
        history.require_fact_history(fact_history, first, last_sequence=last)
    return tuple(result.get(key) for key in conversation_ids)
