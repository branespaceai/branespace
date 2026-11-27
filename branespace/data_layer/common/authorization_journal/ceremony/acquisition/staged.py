"""Bounded direct ceremony reads for MySQL and SQL Server.

The caller owns one coherent snapshot across all stages. Intermediate rows are
locators only; the existing pure record, state and graph checks decide validity.
"""

import re
from collections import Counter
from collections.abc import Mapping

from branespace.data_layer.common.authorization_journal.ceremony.acquisition.current import (
    _MAX_OPERATIONS as _MAX_ROOTS,
)
from branespace.data_layer.common.authorization_journal.ceremony.acquisition.current import (
    _MAX_ROWS as _MAX,
)
from branespace.data_layer.common.authorization_journal.ceremony.acquisition.current import (
    _json_field,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    CUSTODY_OBSERVED,
    CUSTODY_RESERVED,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    digest,
    identity,
)

_NAMES = dict(
    zip(
        schema.COLUMNS,
        (
            "head",
            "operations",
            "approvals",
            "effects",
            "custody",
            "validations",
            "quarantines",
            "disconnects",
        ),
        strict=True,
    )
)
_ALIASES = {f"p{i}": table for i, table in enumerate(schema.COLUMNS)}
_FIRST = {"state", "target", "root_target", "tail", "event", *_ALIASES}
_SECOND = {"event", "g0", "g1", "g2", "g3", "g4"}
_EVENT = ("id", "sequence", "event_type", "actor_id", "source", "payload_json", "created_at")


def _definitions(ctes):
    result = {}
    for text in ctes:
        match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*) AS(?: MATERIALIZED)? \((.*)\)", text, re.S)
        if match is None or match[1] in result:
            raise AuthorizationCeremonyUnavailable
        result[match[1]] = match[2]
    return result


def _prune(definitions, keys, joins):
    # These are closed adapter-generated fragments, never request-supplied SQL.
    needed = set()

    def visit(sql):
        for name in re.findall(r"\b(?:FROM|JOIN)\s+([A-Za-z_][A-Za-z0-9_]*)", sql, re.I):
            if name in definitions and name not in needed:
                needed.add(name)
                visit(definitions[name])

    visit(" ".join((*keys, *joins)))
    return tuple(f"{name} AS ({body})" for name, body in definitions.items() if name in needed)


def _role(key):
    match = re.match(r"SELECT '([a-z0-9_]+)' AS record_role", key)
    if match is None:
        raise AuthorizationCeremonyUnavailable
    return match[1]


def _checked(records, allowed):
    records = tuple(records)
    if len(records) > _MAX:
        raise AuthorizationCeremonyUnavailable
    seen = set()
    for row in records:
        if not isinstance(row, Mapping):
            raise AuthorizationCeremonyUnavailable
        role, key, position = (
            row.get(name) for name in ("record_role", "record_key", "record_position")
        )
        if type(role) is not str or role not in allowed or type(key) is not str:
            raise AuthorizationCeremonyUnavailable
        coordinate = role, key, position
        if role not in {"g3", "g4"} and position is not None:
            raise AuthorizationCeremonyUnavailable
        if role in {"g3", "g4"} and type(position) is not int:
            raise AuthorizationCeremonyUnavailable
        if coordinate in seen:
            raise AuthorizationCeremonyUnavailable
        seen.add(coordinate)
    return records


def _first(records):
    records = _checked(records, _FIRST)
    marker = [row for row in records if row["record_role"] == "state"]
    if len(marker) != 1 or marker[0]["record_key"] != "1":
        raise AuthorizationCeremonyUnavailable
    for field in ("marker_singleton", "marker_version", "marker_complete"):
        if type(marker[0].get(field)) is not int or marker[0][field] != 1:
            raise AuthorizationCeremonyUnavailable
    for row in records:
        role, key = row["record_role"], row["record_key"]
        if role == "state":
            continue
        if role in _ALIASES:
            table = _ALIASES[role]
            if row.get(role + "_" + schema.PRIMARY_KEYS[table]) != key:
                raise AuthorizationCeremonyUnavailable
            (digest if table == schema.VALIDATION else identity)(key)
        else:
            identity(key)
            if role in {"event", "tail"} and row.get("event_id") != key:
                raise AuthorizationCeremonyUnavailable
    return records


def _literal(name, columns, rows, parameters, bind, dialect):
    # No FROM clause even for the empty case: an empty marker/root must not
    # reopen a physical table under every downstream CTE reference.
    branches = []
    for number, values in enumerate(rows):
        fields = []
        for index, (column, value) in enumerate(zip(columns, values, strict=True)):
            if value is not None and type(value) is not str:
                raise AuthorizationCeremonyUnavailable
            parameter = f"mysql_ceremony_{name}_{number}_{index}"
            if parameter in parameters:
                raise AuthorizationCeremonyUnavailable
            parameters[parameter] = value
            value_sql = bind(parameter)
            if dialect == "sqlserver":
                # Explicit type/collation also covers all-NULL locator columns.
                value_sql = f"CAST({value_sql} AS NVARCHAR(256)) COLLATE Latin1_General_100_BIN2"
            fields.append(f"{value_sql} AS {column}")
        branches.append("SELECT " + ",".join(fields))
    if not branches:
        branches.append(
            "SELECT "
            + ",".join(
                f"CAST(NULL AS {'NVARCHAR' if dialect == 'sqlserver' else 'CHAR'}(256)) AS {column}"
                for column in columns
            )
            + " WHERE 1=0"
        )
    return " UNION ALL ".join(branches)


def _evidence_parts(part, first_records, bind, dialect):
    first = _first(first_records)
    ctes, keys, columns, joins, original = part
    definitions, parameters = _definitions(ctes), dict(original)
    for role, table in _ALIASES.items():
        names = tuple(
            dict.fromkeys(
                (
                    schema.PRIMARY_KEYS[table],
                    *schema.EVENT_COLUMNS[table],
                    *(("connection_id",) if table == schema.HEAD else ()),
                )
            )
        )
        values = [
            tuple(row[role + "_" + column] for column in names)
            for row in first
            if row["record_role"] == role
        ]
        definitions[_NAMES[table]] = _literal(
            _NAMES[table], names, values, parameters, bind, dialect
        )
    if "root_keys" in definitions:
        root_values = [(row["record_key"],) for row in first if row["record_role"] == "event"]
        definitions["root_keys"] = _literal(
            "root_keys", ("id",), root_values, parameters, bind, dialect
        )
    selected = tuple(key for key in keys if _role(key) in _SECOND)
    fields = tuple(
        column
        for column in columns
        if column.startswith("k.") or column.startswith("e.") or re.match(r"g[0-9]+\.", column)
    )
    attached = tuple(
        join
        for join in joins
        if join.startswith("LEFT JOIN events e ") or re.search(r"\bg[0-9]+\b", join)
    )
    return _prune(definitions, selected, attached), selected, fields, attached, parameters


def _assemble(first_records, second_records):
    first, second = _first(first_records), _checked(second_records, _SECOND)
    second_events = {row["record_key"]: row for row in second if row["record_role"] == "event"}
    for row in first:
        if row["record_role"] == "event":
            repeated = second_events.get(row["record_key"])
            if repeated is None or any(
                row.get("event_" + key) != repeated.get("event_" + key) for key in _EVENT
            ):
                raise AuthorizationCeremonyUnavailable
    result = tuple(row for row in first if row["record_role"] != "event") + second
    return _checked(result, _FIRST | _SECOND)


# Two owned custody rows and one prior row per root, plus exact current,
# explicit and canonical-tail custody keys. One more row proves overflow.
_CUSTODY_SENTINEL = _MAX_ROOTS * 3 + 3 + 1
# One overflow row per finite family; none may be truncated into a valid proof.
_ROLE_SENTINELS = {
    "p1": 11,
    "p2": 21,
    "p3": 41,
    "p4": _CUSTODY_SENTINEL,
    "p5": 12,
    "p6": 11,
    "p7": 11,
}
_ROOT_FIELDS = (
    "initial_operation_id",
    "latest_operation_id",
    "binding_operation_id",
    "lease_operation_id",
    "lifecycle_operation_id",
    "current_disconnect_operation_id",
)


def _limit(sql, limit, dialect):
    if dialect == "sqlserver":
        return sql.replace("SELECT ", f"SELECT TOP ({limit}) ", 1)
    if dialect not in ("mysql", "sqlite"):
        raise AuthorizationCeremonyUnavailable
    return sql + f" LIMIT {limit}"


def _branch(columns, role, key, source, payload, *, position="NULL"):
    fields = [f"'{role}' AS record_role", f"{key} AS record_key", f"{position} AS record_position"]
    for column in columns:
        if column.startswith("k."):
            continue
        expression, sep, name = column.rpartition(" AS ")
        if not sep:
            raise AuthorizationCeremonyUnavailable
        alias = expression.split(".", 1)[0]
        value = (
            expression.replace(alias + ".", payload[alias] + ".", 1) if alias in payload else "NULL"
        )
        fields.append(value + " AS " + name)
    return "SELECT " + ",".join(fields) + " FROM " + source


def _sql(ctes, branches, dialect):
    body = " UNION ALL ".join(
        "SELECT * FROM (" + branch + ") AS direct_branch_" + str(i)
        for i, branch in enumerate(branches)
    )
    return ("WITH " + ",".join(ctes) + " " if ctes else "") + _limit(
        "SELECT * FROM (" + body + ") AS direct_rows", _MAX + 1, dialect
    )


def _root(part, bind, dialect):
    ctes, keys, columns, joins, parameters = part
    definitions = _definitions(ctes)
    branches = [
        _branch(columns, "state", "'1'", "projection_state s", {"s": "s"}),
        _branch(columns, "target", "t.authorization_id", "target t", {}),
        _branch(columns, "p0", "h.authorization_id", "head h", {"p0": "h"}),
        _branch(columns, "p5", "v.validation_digest", "current_validation v", {"p5": "v"}),
        _branch(columns, "tail", "e.id", "canonical_tail t JOIN events e ON e.id=t.id", {"e": "e"}),
    ]
    if "root_keys" in definitions:
        branches.append(
            _branch(columns, "event", "e.id", "root_keys t JOIN events e ON e.id=t.id", {"e": "e"})
        )
        branches.append(
            _branch(
                columns, "root_target", "r.oauth_ceremony_authorization_id", "root_events r", {}
            )
            + " WHERE r.oauth_ceremony_authorization_id IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM target t WHERE t.authorization_id=r.oauth_ceremony_authorization_id)"
        )
    if "effect_id" in parameters:
        branches.append(
            _branch(columns, "p3", "r.effect_id", schema.EFFECT + " r", {"p3": "r"})
            + " WHERE r.effect_id="
            + bind("effect_id")
        )
    return _sql(_prune(definitions, branches, ()), branches, dialect), dict(parameters)


def _projections(part, first, bind, dialect):
    parameters = {}
    head = next((row for row in first if row["record_role"] == "p0"), None)
    has_head = head is not None
    if head is None:
        head = {
            "p0_" + key: None
            for key in (
                *_ROOT_FIELDS,
                "current_custody_id",
                "current_validation_digest",
                "last_event_id",
                "authorization_id",
            )
        }
    roots = {head["p0_" + field] for field in _ROOT_FIELDS if head["p0_" + field] is not None}
    roots.update(row["p5_operation_id"] for row in first if row["record_role"] == "p5")
    roots.update(row["p3_operation_id"] for row in first if row["record_role"] == "p3")
    if has_head and "operation_id" in part[4]:
        roots.add(part[4]["operation_id"])
    if len(roots) > _MAX_ROOTS:
        raise AuthorizationCeremonyUnavailable

    def values(name, items):
        result = []
        items = tuple(v for v in items if v is not None)
        for value in items:
            (digest if name == "validation" else identity)(value)
        for i, value in enumerate(sorted(set(items))):
            parameter = f"direct_{name}_{i}"
            parameters[parameter] = value
            result.append(bind(parameter))
        return "(" + ",".join(result) + ")" if result else "(NULL)"

    selected = values("operation", roots)
    custody = values("custody", (head["p0_current_custody_id"], part[4].get("custody_id")))
    tail = values("tail", (head["p0_last_event_id"],))
    authorization = values("authorization", (head["p0_authorization_id"],))
    validations = values("validation", (head["p0_current_validation_digest"],))
    lifecycle = values("lifecycle", (head["p0_lifecycle_operation_id"],))
    json_field = _json_field(dialect, "validation_fact_digest").replace(
        "payload_json", "e.payload_json"
    )
    prior_validation = (
        f"SELECT {json_field} FROM {schema.OPERATION} o JOIN events e "
        f"ON e.id=o.prior_pointer_event_id WHERE o.operation_id IN {lifecycle}"
    )
    conditions = {
        schema.OPERATION: (f"r.operation_id IN {selected}", 11),
        schema.APPROVAL: (f"r.operation_id IN {selected}", 21),
        schema.EFFECT: (f"r.operation_id IN {selected}", 41),
        schema.CUSTODY: (
            f"r.operation_id IN {selected} OR r.custody_id IN {custody} OR r.custody_id IN "
            f"(SELECT prior_custody_id FROM {schema.OPERATION} WHERE operation_id IN {selected}) "
            "OR r.custody_id IN (SELECT oauth_ceremony_subject_id FROM events "
            f"WHERE id IN {tail} AND oauth_ceremony_authorization_id IN {authorization} "
            "AND event_type IN "
            f"('{CUSTODY_RESERVED}','{CUSTODY_OBSERVED}'))",
            _CUSTODY_SENTINEL,
        ),
        schema.VALIDATION: (
            f"r.operation_id IN {selected} OR r.validation_digest IN {validations} "
            f"OR r.validation_digest IN ({prior_validation})",
            12,
        ),
        schema.QUARANTINE: (f"r.operation_id IN {selected}", 11),
        schema.DISCONNECT: (f"r.operation_id IN {selected}", 11),
    }
    branches = []
    for alias, table in _ALIASES.items():
        if table == schema.HEAD:
            continue
        condition, limit = conditions[table]
        branches.append(
            _limit(
                _branch(
                    part[2], alias, "r." + schema.PRIMARY_KEYS[table], table + " r", {alias: "r"}
                )
                + " WHERE ("
                + condition
                + ") ORDER BY r."
                + schema.PRIMARY_KEYS[table],
                limit,
                dialect,
            )
        )
    return _sql((), branches, dialect), parameters


def _evidence(part, first, bind, dialect):
    ctes, keys, columns, joins, parameters = _evidence_parts(part, first, bind, dialect)
    definitions = _definitions(ctes)
    subjects = []
    for role, table in _ALIASES.items():
        if table not in (schema.OPERATION, schema.APPROVAL, schema.EFFECT, schema.CUSTODY):
            continue
        subjects.extend((row["record_key"],) for row in first if row["record_role"] == role)
    definitions["direct_subjects"] = _literal(
        "direct_subjects",
        ("subject_id",),
        tuple(dict.fromkeys(subjects)),
        parameters,
        bind,
        dialect,
    )
    if dialect == "mysql":
        definitions["paths"] = (
            "SELECT e.id FROM direct_subjects s JOIN LATERAL (SELECT id FROM events "
            "WHERE oauth_ceremony_subject_id=s.subject_id ORDER BY sequence LIMIT 8) e ON TRUE"
        )
    else:
        definitions["paths"] = (
            "SELECT e.id FROM direct_subjects s JOIN events e ON e.id IN ("
            + _limit(
                "SELECT id FROM events WHERE oauth_ceremony_subject_id=s.subject_id ORDER BY sequence",
                8,
                dialect,
            )
            + ")"
        )
    # The new constant CTE must precede its consumer in MySQL.
    definitions = {"direct_subjects": definitions.pop("direct_subjects"), **definitions}
    sources = {
        "event": (
            "e.id",
            "(SELECT id FROM evidence_keys UNION SELECT id FROM actor_events) t JOIN events e ON e.id=t.id",
            {"e": "e"},
            "NULL",
        ),
        "g0": (
            "g0.id",
            "graph_connection_keys t JOIN events g0 ON g0.id=t.id",
            {"g0": "g0"},
            "NULL",
        ),
        "g1": ("g1.id", "graph_brane_keys t JOIN branes g1 ON g1.id=t.id", {"g1": "g1"}, "NULL"),
        "g2": (
            "g2.id",
            "graph_relation_keys t JOIN relations g2 ON g2.id=t.id",
            {"g2": "g2"},
            "NULL",
        ),
        "g3": (
            "g3.relation_id",
            "graph_participant_keys t JOIN relation_participants g3 "
            "ON g3.relation_id=t.relation_id AND g3.position=t.position",
            {"g3": "g3"},
            "g3.position",
        ),
        "g4": (
            "g4.relation_id",
            "graph_adjacency_keys t JOIN relation_adjacency g4 ON g4.rowid=t.row_id AND g4.relation_id=t.relation_id",
            {"g4": "g4"},
            "g4.rowid",
        ),
    }
    branches = []
    roles = {_role(key) for key in keys}
    for role in ("event", "g0", "g1", "g2", "g3", "g4"):
        if role not in roles:
            continue
        key, source, payload, position = sources[role]
        branches.append(_branch(columns, role, key, source, payload, position=position))
    return _sql(_prune(definitions, branches, ()), branches, dialect), parameters


def _acquire_current(part, *, read, bind, dialect="mysql"):
    sql, parameters = _root(part, bind, dialect)
    initial = _first(read(sql, parameters, _MAX + 1))
    heads = [row for row in initial if row["record_role"] == "p0"]
    if not heads:
        return initial
    if len(heads) > 1:
        raise AuthorizationCeremonyUnavailable
    sql, parameters = _projections(part, initial, bind, dialect)
    projected = _checked(read(sql, parameters, _MAX + 1), set(_ALIASES) - {"p0"})
    counts = Counter(row["record_role"] for row in projected)
    if any(count >= _ROLE_SENTINELS[role] for role, count in counts.items()):
        raise AuthorizationCeremonyUnavailable
    # Root-stage validation/effect rows only locate operation roots. The direct
    # projection stage must independently recover each exact locator row.
    by_key = {(row["record_role"], row["record_key"]): row for row in projected}
    for row in initial:
        role = row["record_role"]
        if role not in ("p3", "p5"):
            continue
        repeated = by_key.get((role, row["record_key"]))
        if repeated is None or any(
            row.get(role + "_" + c) != repeated.get(role + "_" + c)
            for c in schema.COLUMNS[_ALIASES[role]]
        ):
            raise AuthorizationCeremonyUnavailable
    first = tuple(row for row in initial if row["record_role"] not in ("p3", "p5")) + projected
    _first(first)
    sql, parameters = _evidence(part, first, bind, dialect)
    second = read(sql, parameters, _MAX + 1)
    return _assemble(first, second)


def phase_roots_part(records, bind, *, dialect="mysql"):
    """Supply only the already acquired selection locators needed by the seed."""
    records = _first(tuple(row for row in records if row["record_role"] in _FIRST))
    parameters = {}
    values = [(row["p2_selection_id"],) for row in records if row["record_role"] == "p2"]
    selected = _literal("phase_approvals", ("selection_id",), values, parameters, bind, dialect)
    return ("approvals AS (" + selected + ")",), (), (), (), parameters


def resource_roots_part(records, bind, *, dialect):
    """Finite cold resource locators; the canonical decoder validates them later."""
    records = _first(tuple(row for row in records if row["record_role"] in _FIRST))
    parameters, ctes = {}, []
    for role, name, columns in (
        ("p0", "head", ("connection_id", "binding_operation_id", "binding_digest")),
        ("p2", "approvals", ("operation_id", "registration_id", "selection_id")),
    ):
        values = [
            tuple(row[role + "_" + column] for column in columns)
            for row in records
            if row["record_role"] == role
        ]
        selected = _literal("resource_" + name, columns, values, parameters, bind, dialect)
        ctes.append(name + " AS (" + selected + ")")
    return tuple(ctes), (), (), (), parameters


def acquire_current(part, *, read, bind, dialect="mysql"):
    """Read finite roots, owned rows and exact witnesses in one owned snapshot.

    Intermediate rows supply bounded locators only. The caller must apply the
    unchanged current-record, state and graph decoders before using the facts.
    """
    try:
        return _acquire_current(part, read=read, bind=bind, dialect=dialect)
    except AuthorizationCeremonyUnavailable:
        raise
    except KeyError, TypeError, ValueError, AttributeError, StopIteration:
        raise AuthorizationCeremonyUnavailable from None
