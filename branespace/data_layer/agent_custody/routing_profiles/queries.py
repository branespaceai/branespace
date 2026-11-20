"""One bounded current routing acquisition, independent of superseded history.

Pages verify the indexed current inventory maintained by canonical append. The
two-sided head/root selection exposes either missing coordinate. It is not an
independent audit against coordinated out-of-band deletion of both old rows;
exact identity reads and explicit full inventory maintenance detect that loss.
"""

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDocument,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    ROUTING_PROFILE_EVENT_SOURCE,
    RoutingProfileDocument,
    RoutingProfileRecord,
)

ROOT = (
    tuple(n for n in RoutingProfileRecord.__dataclass_fields__ if n != "document")
    + tuple(
        n
        for n in RoutingProfileDocument.__dataclass_fields__
        if n not in {"candidates", "fallback_alias"}
    )
    + ("source_event_id",)
)
HEAD = ("profile_id", "status", "creation_event_id", "current_event_id")
CANDIDATE = (
    "profile_id",
    "position",
    "alias",
    "model_revision",
    "sequential_revision",
    "description",
)
MODEL = (
    "revision",
    "preset_id",
    "source_event_id",
    *AgentRunCompositionPresetDocument.__dataclass_fields__,
)
AGENT = ("revision", "preset_id", "source_event_id")
EVENT = ("id", "sequence", "event_type", "actor_id", "source", "created_at", "payload_json")


def bind(dialect, name):
    return f":{name}" if dialect in {"sqlite", "oracle"} else f"%({name})s"


def coordinate(dialect, alias="e"):
    if dialect == "sqlite":
        return f"json_extract({alias}.payload_json,'$.profile_id')"
    if dialect == "postgresql":
        return f"({alias}.payload_json::jsonb->>'profile_id') COLLATE \"C\""
    return f"{alias}.routing_profile_id"


def bounded(sql, limit, dialect):
    if dialect == "oracle":
        return sql + f" FETCH FIRST {limit} ROWS ONLY"
    if dialect == "sqlserver":
        return sql + f" OFFSET 0 ROWS FETCH NEXT {limit} ROWS ONLY"
    return sql + f" LIMIT {limit}"


def query(*, dialect, profile_id=None, limit=1, after_profile_id=None, include_deleted=False, joined=False):
    def b(name):
        return bind(dialect, name)

    params = {"source": ROUTING_PROFILE_EVENT_SOURCE}
    ctes = []
    if profile_id is not None:
        params["profile_id"] = profile_id
        # Cast keeps native UNION key types consistent, including Oracle bind inference.
        scalar = {"oracle": "VARCHAR2(39)", "mysql": "CHAR(39)"}.get(dialect, "VARCHAR(39)")
        ctes.append(
            f"selected AS (SELECT CAST({b('profile_id')} AS {scalar}) profile_id"
            + (" FROM dual" if dialect == "oracle" else "")
            + ")"
        )
    else:
        predicate = "1=1"
        if after_profile_id is not None:
            params["after"] = after_profile_id
            predicate = f"profile_id>{b('after')}"
        if not include_deleted:
            predicate += " AND status='active'"
        for alias, table in (
            ("head_page", "routing_profile_heads"),
            ("root_page", "routing_profiles"),
        ):
            ctes.append(
                alias
                + " AS ("
                + bounded(
                    f"SELECT profile_id FROM {table} WHERE {predicate} ORDER BY profile_id",
                    limit,
                    dialect,
                )
                + ")"
            )
        ctes.append(
            "page_ids AS (SELECT profile_id FROM head_page UNION SELECT profile_id FROM root_page)"
        )
        ctes.append(
            "selected AS ("
            + bounded("SELECT profile_id FROM page_ids ORDER BY profile_id", limit, dialect)
            + ")"
        )
    # The closed literal admits the existing SQLite/PostgreSQL partial index.
    # SQLite's MAX optimization otherwise favors source/sequence and can scan
    # unrelated profiles backwards. Force the selective covering coordinate.
    profile_events = (
        "events e INDEXED BY routing_profile_events" if dialect == "sqlite" else "events e"
    )
    # SQLite expression indexes have no column affinity. Unary + on the bound
    # text root preserves its value while allowing equality on the JSON index
    # coordinate, rather than a source-only scan with an affinity conversion.
    selected_identity = "+s.profile_id" if dialect == "sqlite" else "s.profile_id"
    match = f"e.source='{ROUTING_PROFILE_EVENT_SOURCE}' AND {coordinate(dialect)}={selected_identity}"
    ctes += [
        "tails AS (SELECT s.profile_id,(SELECT MAX(e.sequence) FROM "
        + profile_events
        + " WHERE "
        + match
        + ") last_sequence FROM selected s)",
        "previous AS (SELECT s.profile_id,s.last_sequence,(SELECT MAX(e.sequence) FROM "
        + profile_events
        + " WHERE "
        + match
        + " AND e.sequence<s.last_sequence) previous_sequence FROM tails s)",
        "candidates AS (SELECT c.* FROM routing_profile_candidates c JOIN selected s ON s.profile_id=c.profile_id)",
        "models AS (SELECT DISTINCT model_revision revision FROM candidates WHERE model_revision IS NOT NULL)",
        "agents AS (SELECT DISTINCT sequential_revision revision FROM candidates "
        "WHERE sequential_revision IS NOT NULL)",
        f"global_tail AS (SELECT MAX(sequence) last_sequence FROM events WHERE source={b('source')})",
        f"global_previous AS (SELECT MAX(sequence) previous_sequence FROM events WHERE source={b('source')} "
        "AND sequence<(SELECT last_sequence FROM global_tail))",
    ]
    keys = [
        "SELECT 'root' record_role,profile_id record_key,0 record_position FROM selected",
        "SELECT 'candidate',profile_id,position FROM candidates",
        "SELECT 'model',revision,0 FROM models",
        "SELECT 'agent',revision,0 FROM agents",
        "SELECT 'event',e.id,0 FROM events e JOIN previous p "
        "ON e.sequence=p.last_sequence OR e.sequence=p.previous_sequence",
        "SELECT 'event',h.creation_event_id,0 FROM routing_profile_heads h "
        "JOIN selected s ON s.profile_id=h.profile_id",
        "SELECT 'event',h.current_event_id,0 FROM routing_profile_heads h JOIN selected s ON s.profile_id=h.profile_id",
        "SELECT 'event',r.source_event_id,0 FROM routing_profiles r JOIN selected s ON s.profile_id=r.profile_id",
        "SELECT 'event',m.source_event_id,0 FROM captured_model_profile_revisions m "
        "JOIN models p ON p.revision=m.revision",
        "SELECT 'event',a.source_event_id,0 FROM captured_sequential_profile_revisions a "
        "JOIN agents p ON p.revision=a.revision",
        "SELECT 'event',e.id,0 FROM events e JOIN global_tail g ON e.sequence=g.last_sequence",
        "SELECT 'event',e.id,0 FROM events e JOIN global_previous g ON e.sequence=g.previous_sequence",
        "SELECT 'control','1',0" + (" FROM dual" if dialect == "oracle" else ""),
    ]
    ctes.append("routing_keys AS (" + " UNION ".join(keys) + ")")
    fields = ["k.record_role", "k.record_key", "k.record_position"]
    for alias, names in (
        ("r", ROOT),
        ("h", HEAD),
        ("c", CANDIDATE),
        ("m", MODEL),
        ("a", AGENT),
        ("e", EVENT),
    ):
        fields += [f"{alias}.{name} AS {alias}_{name}" for name in names]
    fields += [
        "f.alias AS fallback_alias",
        "p.last_sequence AS target_last_sequence",
        "p.previous_sequence AS target_previous_sequence",
        "st.format_version AS format_version",
        "st.complete AS complete",
        "g.last_event_id AS global_event_id",
        "g.last_sequence AS global_sequence",
        "gt.last_sequence AS canonical_global_sequence",
        "gp.previous_sequence AS canonical_global_previous_sequence",
    ]
    joins = [
        "LEFT JOIN routing_profiles r ON k.record_role='root' AND r.profile_id=k.record_key",
        "LEFT JOIN routing_profile_heads h ON k.record_role='root' AND h.profile_id=k.record_key",
        "LEFT JOIN routing_profile_fallbacks f ON k.record_role='root' AND f.profile_id=k.record_key",
        "LEFT JOIN previous p ON k.record_role='root' AND p.profile_id=k.record_key",
        "LEFT JOIN routing_profile_candidates c ON k.record_role='candidate' "
        "AND c.profile_id=k.record_key AND c.position=k.record_position",
        "LEFT JOIN captured_model_profile_revisions m ON k.record_role='model' AND m.revision=k.record_key",
        "LEFT JOIN captured_sequential_profile_revisions a ON k.record_role='agent' AND a.revision=k.record_key",
        "LEFT JOIN events e ON k.record_role='event' AND e.id=k.record_key",
        "LEFT JOIN routing_profile_projection_state st ON k.record_role='control' AND st.singleton=1",
        "LEFT JOIN routing_profile_global g ON k.record_role='control' AND g.singleton=1",
        "LEFT JOIN global_tail gt ON k.record_role='control'",
        "LEFT JOIN global_previous gp ON k.record_role='control'",
    ]
    if joined:
        if profile_id is None or limit != 1:
            raise ValueError("A joined routing read requires one profile.")
        roles = ("root", "candidate", "model", "agent", "event", "control")
        qualified_keys = [
            f"SELECT 'rp_{role}' AS record_role,record_key,record_position FROM routing_keys "
            f"WHERE record_role='{role}'" for role in roles
        ]
        def qualified_join(clause):
            for role in roles:
                clause = clause.replace(f"k.record_role='{role}'", f"k.record_role='rp_{role}'")
            return clause
        columns = tuple(field.rsplit(" AS ", 1) for field in fields[3:])
        part = (ctes, qualified_keys, [f"{expr} AS rp_{name}" for expr, name in columns],
                [qualified_join(clause) for clause in joins], params)
        return part, tuple(name for _, name in columns), 10 + 4 + 32 * 3
    # Payloads are joined only after the scalar-key UNION: no native CLOB set operation.
    statement = (
        "WITH " + ",".join(ctes) + " SELECT " + ",".join(fields) + " FROM routing_keys k " + " ".join(joins)
    )
    return statement, params, 10 + limit * (4 + 32 * 3)


def split(rows, *, event):
    result = {name: {} for name in ("root", "candidate", "model", "agent", "event", "control")}
    for row in rows:
        role = row["record_role"]
        if role not in result:
            raise ValueError("Invalid routing current record role.")
        key = (
            (row["record_key"], row["record_position"])
            if role == "candidate"
            else row["record_key"]
        )
        if key in result[role]:
            raise ValueError("Duplicate routing current record.")
        if role == "event":
            value = {name: row["e_" + name] for name in EVENT}
            if value["id"] != key:
                raise ValueError("Routing canonical witness is missing.")
            result[role][key] = event(value)
        else:
            result[role][key] = row
    return result
