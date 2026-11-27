"""One bounded native acquisition for a function-tool turn's canonical graph.

The caller still owns its snapshot, selected history, turn projection and
challenge. Duplicate creation facts and overflow witnesses are retained rather
than hidden by a point lookup of the projected source event.
"""

from contextlib import closing
from dataclasses import dataclass
from importlib import import_module

from branespace.data_layer.common.transactions.query_parts import cursor_records, statement
from branespace.kernel.domain.agents.sessions.personal_turns import TURN_EVENT_TYPES
from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    validate_uuid,
)
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    RELATION_CREATED_EVENT_TYPE,
    Brane,
    Relation,
    RelationParticipant,
)

_RELATIONS = (
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
)
_EVENT_FIELDS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_BRANE_FIELDS = ("id", "brane_type", "source_event_id", "created_at")
_RELATION_FIELDS = (
    "id",
    "relation_type",
    "source_event_id",
    "created_at",
    "weight",
    "schema_version",
)
_PARTICIPANT_FIELDS = ("position", "role", "target_type", "target_id")
MAXIMUM_GRAPH_ROWS = 49  # lifecycle6 + brane1/creation2 + relations5/creation10/participants25


class _Native:
    def __init__(self, dialect):
        if dialect not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            raise ValueError("Unsupported turn graph adapter.")
        self.dialect = dialect

    def bind(self, name):
        return ":" + name if self.dialect in ("sqlite", "oracle") else f"%({name})s"

    def table(self, name):
        return "[__core__].[" + name + "]" if self.dialect == "sqlserver" else name

    def match(self, field, *, value):
        if self.dialect == "sqlite":
            return f"json_type(e.payload_json,'$.{field}')='text' AND json_extract(e.payload_json,'$.{field}')={value}"
        if self.dialect == "postgresql":
            return (
                f"jsonb_typeof(e.payload_json::jsonb->'{field}')='string' AND "
                f"(e.payload_json::jsonb->>'{field}') COLLATE \"C\"={value}"
            )
        native = import_module(f"branespace.data_layer.{self.dialect}.database.event_queries")
        # These closed turn-graph selectors are canonical UUID columns/parameters.
        # Preserve the complete predicate after locating their indexed candidates.
        if self.dialect == "oracle" and field in native.EXECUTION_LOOKUPS:
            predicate = native.execution_identity_match(field, "tg_identity")
        elif self.dialect in ("mysql", "sqlserver") and field in {
            "job_id",
            "run_id",
            "move_id",
            "invocation_id",
            "operation_id",
            "parent_operation_id",
            "agent_run_invocation_id",
            "child_model_invocation_id",
            "turn_id",
            "conversation_id",
            "brane_id",
            "relation_id",
            "source_id",
            "generation_id",
            "input_id",
            "attempt_id",
            "request_key_digest",
        }:
            events = import_module(f"branespace.data_layer.{self.dialect}.substrate.events")
            predicate = events._correlation(field).replace(
                self.bind(field), self.bind("tg_identity")
            )
            predicate = predicate.replace("correlation_", "e.correlation_")
        else:
            predicate = native.identity_match(field, "tg_identity")
        return predicate.replace("payload_json", "e.payload_json").replace(
            self.bind("tg_identity"), value
        )

    def identity(self, field):
        if self.dialect == "sqlite":
            return f"json_extract(e.payload_json,'$.{field}')"
        if self.dialect == "postgresql":
            return f"(e.payload_json::jsonb->>'{field}') COLLATE \"C\""
        native = import_module(f"branespace.data_layer.{self.dialect}.database.event_queries")
        return native.identity_key(field).replace("payload_json", "e.payload_json")

    def creation_match(self, field, *, value):
        if self.dialect == "sqlite":
            # JSON expression indexes have no affinity. Remove the RHS column's
            # TEXT affinity too; otherwise SQLite scans the event-type index.
            # The typed predicate already excludes every non-string JSON value.
            return self.match(field, value="+" + value)
        if self.dialect != "oracle":
            return self.match(field, value=value)
        native = import_module("branespace.data_layer.oracle.database.event_queries")
        return (
            native.creation_identity_match(field, "tg_identity")
            .replace("payload_json", "e.payload_json")
            .replace("event_type", "e.event_type")
            .replace(":tg_identity", value)
        )


def turn_graph_parts(*, dialect, turn_id):
    """Private query parts for composition with another fixed host acquisition."""
    native = _Native(dialect)
    parameters = {
        "tg_turn_id": validate_uuid("turn_id", turn_id),
        "tg_brane_created": BRANE_CREATED_EVENT_TYPE,
        "tg_relation_created": RELATION_CREATED_EVENT_TYPE,
    }

    def kinds(prefix, values):
        parameters.update({f"tg_{prefix}_{index}": value for index, value in enumerate(values)})
        return ",".join(native.bind(f"tg_{prefix}_{index}") for index in range(len(values)))

    turn = native.bind("tg_turn_id")
    events, branes = native.table("events"), native.table("branes")
    relations, participants = native.table("relations"), native.table("relation_participants")
    ctes = [
        f"ft_turn_lifecycle AS (SELECT e.id,e.sequence,ROW_NUMBER() OVER (ORDER BY e.sequence) AS ordinal "
        f"FROM {events} e WHERE e.event_type IN ({kinds('life', TURN_EVENT_TYPES)}) "
        f"AND ({native.match('turn_id', value=turn)}))",
        f"ft_turn_brane AS (SELECT * FROM {branes} WHERE id={turn})",
        f"ft_turn_relation_ids AS (SELECT DISTINCT relation_id FROM {participants} "
        f"WHERE target_type='brane' AND target_id={turn})",
        "ft_turn_relations_ranked AS (SELECT r.*,ROW_NUMBER() OVER (ORDER BY r.created_at,r.id) "
        f"AS ordinal FROM ft_turn_relation_ids a JOIN {relations} r ON r.id=a.relation_id "
        f"WHERE r.relation_type IN ({kinds('rel', _RELATIONS)}))",
        "ft_turn_relations AS (SELECT * FROM ft_turn_relations_ranked WHERE ordinal<=5)",
        # Keep creation kinds separate so each canonical identity lookup uses
        # its own index. Joining an OR over both kinds scans creation families.
        "ft_turn_creations AS ("
        + " UNION ALL ".join(
            f"SELECT '{kind}' AS object_kind,o.id AS object_id,e.id,ROW_NUMBER() OVER "
            f"(PARTITION BY o.id ORDER BY e.sequence) AS ordinal FROM {source} o "
            + ("CROSS JOIN " if dialect == "sqlite" else "JOIN ")
            + events
            + " e ON "
            f"e.event_type={native.bind('tg_' + kind + '_created')} AND "
            f"({native.creation_match(kind + '_id', value='o.id')})"
            for kind, source in (("brane", "ft_turn_brane"), ("relation", "ft_turn_relations"))
        )
        + ")",
        "ft_turn_participants AS (SELECT p.*,ROW_NUMBER() OVER "
        f"(PARTITION BY p.relation_id ORDER BY p.position) AS ordinal FROM {participants} p "
        "WHERE p.relation_id IN (SELECT id FROM ft_turn_relations))",
    ]
    # MySQL promotes unsigned ROW_NUMBER plus a signed literal in UNION to
    # DECIMAL. Keep the bounded positions integer-typed at the native boundary.
    ordinal = "CAST(ordinal AS SIGNED)" if dialect == "mysql" else "ordinal"
    keys = [
        f"SELECT 'ft_turn_lifecycle' AS record_role,id AS record_key,{ordinal} AS record_position "
        "FROM ft_turn_lifecycle WHERE ordinal<=6",
        "SELECT 'ft_turn_brane',id,0 FROM ft_turn_brane",
        f"SELECT 'ft_turn_relation',id,{ordinal} FROM ft_turn_relations",
        f"SELECT 'ft_turn_brane_creation',object_id,{ordinal} FROM ft_turn_creations "
        "WHERE object_kind='brane' AND ordinal<=2",
        f"SELECT 'ft_turn_relation_creation',object_id,{ordinal} FROM ft_turn_creations "
        "WHERE object_kind='relation' AND ordinal<=2",
        f"SELECT 'ft_turn_participant',relation_id,{ordinal} FROM ft_turn_participants WHERE ordinal<=5",
    ]
    columns = [f"e.{name} AS tg_event_{name}" for name in _EVENT_FIELDS]
    columns += [f"b.{name} AS tg_brane_{name}" for name in _BRANE_FIELDS]
    columns += [f"r.{name} AS tg_relation_{name}" for name in _RELATION_FIELDS]
    columns += [f"p.{name} AS tg_participant_{name}" for name in _PARTICIPANT_FIELDS]
    joins = [
        "LEFT JOIN ft_turn_creations c ON c.object_id=k.record_key AND c.ordinal=k.record_position "
        "AND ((k.record_role='ft_turn_brane_creation' AND c.object_kind='brane') OR "
        "(k.record_role='ft_turn_relation_creation' AND c.object_kind='relation'))",
        f"LEFT JOIN {events} e ON e.id=CASE WHEN k.record_role='ft_turn_lifecycle' "
        "THEN k.record_key ELSE c.id END",
        "LEFT JOIN ft_turn_brane b ON k.record_role='ft_turn_brane' AND b.id=k.record_key",
        "LEFT JOIN ft_turn_relations r ON k.record_role='ft_turn_relation' AND r.id=k.record_key",
        "LEFT JOIN ft_turn_participants p ON k.record_role='ft_turn_participant' "
        "AND p.relation_id=k.record_key AND p.ordinal=k.record_position",
    ]
    return ctes, keys, columns, joins, parameters


def read_turn_graph(connection, *, dialect, turn_id):
    sql, parameters = statement(
        (turn_graph_parts(dialect=dialect, turn_id=turn_id),),
        dialect=dialect,
        maximum_rows=MAXIMUM_GRAPH_ROWS,
    )
    if dialect in ("sqlite", "postgresql"):
        with closing(connection.execute(sql, parameters)) as cursor:
            records = cursor_records(cursor, MAXIMUM_GRAPH_ROWS + 1)
    else:
        native = import_module(f"branespace.data_layer.{dialect}.database.statements")
        records = native.rows(connection, sql, parameters)
    if len(records) > MAXIMUM_GRAPH_ROWS:
        raise ValueError("function_tool_turn_graph_exceeds_bound")
    return records


@dataclass(frozen=True, slots=True)
class TurnGraphFacts:
    brane: object
    brane_event: object
    lifecycle: tuple
    relations: tuple
    relation_events: tuple


def decode_turn_graph(records, *, dialect):
    """Decode complete bounded rows; the existing application validator owns meaning."""
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row as event
    else:
        event = import_module(f"branespace.data_layer.{dialect}.substrate.events")._event
    selected = tuple(row for row in records if row["record_role"].startswith("ft_turn_"))
    if len(selected) > MAXIMUM_GRAPH_ROWS:
        raise ValueError("function_tool_turn_graph_exceeds_bound")
    roles = {}
    seen = set()
    for row in selected:
        key = row["record_role"], row["record_key"], row["record_position"]
        if type(key[2]) is not int or key in seen:
            raise ValueError("function_tool_turn_graph_duplicate_row")
        seen.add(key)
        roles.setdefault(key[0], []).append(row)

    def group(role):
        return sorted(roles.pop("ft_turn_" + role, ()), key=lambda row: row["record_position"])

    def fields(row, prefix, names):
        return {name: row[prefix + name] for name in names}

    def events(role):
        return tuple(event(fields(row, "tg_event_", _EVENT_FIELDS)) for row in group(role))

    lifecycle = events("lifecycle")
    branes = group("brane")
    if len(branes) > 1:
        raise ValueError("function_tool_turn_brane_invalid")
    brane = Brane(**fields(branes[0], "tg_brane_", _BRANE_FIELDS)) if branes else None
    brane_events = events("brane_creation")
    if brane is not None and (
        len(brane_events) != 1 or brane_events[0].id != brane.source_event_id
    ):
        raise ValueError("function_tool_turn_creation_not_unique")
    participants = {}
    for row in group("participant"):
        participants.setdefault(row["record_key"], []).append(
            RelationParticipant(**fields(row, "tg_participant_", _PARTICIPANT_FIELDS))
        )
    creation = {}
    for row in group("relation_creation"):
        creation.setdefault(row["record_key"], []).append(
            event(fields(row, "tg_event_", _EVENT_FIELDS))
        )
    relations, relation_events = [], []
    for row in group("relation"):
        identity = row["record_key"]
        members = tuple(participants.pop(identity, ()))
        # Every admitted turn relation has at most four participants. The fifth
        # is an overflow witness, never a truncated participant set to validate.
        if len(members) > 4:
            raise ValueError("function_tool_turn_relation_participants_invalid")
        relation = Relation(**fields(row, "tg_relation_", _RELATION_FIELDS), participants=members)
        facts = creation.pop(identity, ())
        if len(facts) != 1 or facts[0].id != relation.source_event_id:
            raise ValueError("function_tool_turn_creation_not_unique")
        relations.append(relation)
        relation_events.append(facts[0])
    if roles or participants or creation or brane is None and brane_events:
        raise ValueError("function_tool_turn_graph_invalid")
    return TurnGraphFacts(
        brane,
        None if not brane_events else brane_events[0],
        lifecycle,
        tuple(relations),
        tuple(relation_events),
    )
