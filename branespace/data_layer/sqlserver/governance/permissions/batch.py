"""One streamed acquisition of exact candidate and canonical permission facts.

Only narrow row identities cross UNION ALL. Full text/CLOB keys remain in the
joined tables and existing exact-comparison functions; no truncation, hash-only
identity, CLOB ordering, or per-candidate query is introduced.
"""

from contextlib import closing

from branespace.data_layer.sqlserver.database.statements import iter_rows
from branespace.data_layer.sqlserver.governance.permissions.projection import (
    FIELDS,
    KEYS,
    coordinate_key,
)
from branespace.data_layer.sqlserver.governance.permissions.queries import _field

_INDEXES = ("coordinate_key", "caller_key", "capability_key", "scope_key")
_EVENT_FIELDS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")


def _bind(name):
    return "%(" + name + ")s"


def _equal(left, right):
    return f"CONVERT(varbinary(max), {left})=CONVERT(varbinary(max), {right})"


def _same_events(left, right):
    return " AND ".join(
        "("
        + _equal(_field(name, left), _field(name, right))
        + f" OR ({_field(name, left)} IS NULL AND {_field(name, right)} IS NULL))"
        for name in KEYS
    )


def _projection_event(projection, event):
    return " AND ".join(_equal(projection + name, _field(name, event)) for name in KEYS)


def _sort_key(key):
    # Keep malformed/missing coordinates after valid text, exactly as inventory did.
    return tuple((value is None, value or "") for value in key)


def candidate_definition(filters, status, types, *, bind=_bind):
    """Exact candidate CTEs, payload fields and joins shared by fixed reads."""
    parameters = {"granted": types[0], "revoked": types[1]}
    kinds = f"({bind('granted')}, {bind('revoked')})"
    # Scope the current-event input by exact coordinates before the latest-head
    # anti-join. Do not filter status here: the opposite state proves conflicts.
    event_predicates = [f"e.event_type IN {kinds}"]
    for name, value in filters.items():
        event_predicates.append(_equal(_field(name, "e."), bind(name)))
        parameters[name] = value
    query = (
        "latest_events AS (SELECT e.* FROM events e WHERE "
        + " AND ".join(event_predicates)
        + " AND NOT EXISTS ("
        f"SELECT 1 FROM events n WHERE n.event_type IN {kinds} "
        "AND n.sequence>e.sequence AND " + _same_events("n.", "e.") + ")), "
        "candidate_ids AS (SELECT 0 AS candidate_kind, p.coordinate_key AS projection_key, "
        "e.id AS latest_id FROM permission_grants p LEFT JOIN latest_events e ON "
        + _projection_event("p.", "e.")
    )
    conditions = []
    for name, value in filters.items():
        index = {"caller_plugin_id": "caller_key", "capability_name": "capability_key"}[name]
        conditions.append(f"p.{index}={bind(index)}")
        parameters[index] = coordinate_key((value,))
    if status is not None:
        conditions.append(f"p.status={bind('status')}")
        parameters["status"] = status
    projection_predicates = tuple(conditions)
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += (
        " UNION ALL SELECT 1 AS candidate_kind, NULL AS projection_key, "
        "e.id AS latest_id FROM latest_events e"
    )
    conditions = []
    if status is not None:
        conditions.append(f"e.event_type={bind('selected_type')}")
        parameters["selected_type"] = types[0] if status == "active" else types[1]
    # A matching projection candidate already carries both sides. Keep the
    # canonical branch only when that exact key was not selected there; status
    # disagreement and absent/corrupt indexed projections must remain visible.
    present = _projection_event("p.", "e.")
    if projection_predicates:
        present += " AND " + " AND ".join(projection_predicates)
    conditions.append("NOT EXISTS (SELECT 1 FROM permission_grants p WHERE " + present + ")")
    query += " WHERE " + " AND ".join(conditions)
    columns = ["c.candidate_kind"]
    columns += [f"p.{name} AS p_{name}" for name in (*FIELDS, *_INDEXES)]
    columns += [
        f"{alias}.{name} AS {alias}_{name}" for alias in ("e", "g") for name in _EVENT_FIELDS
    ]
    columns += [f"{_field(name, 'e.')} AS key_{name}" for name in KEYS]
    ctes = query + ")"
    joins = (
        " FROM candidate_ids c LEFT JOIN events e ON e.id=c.latest_id "
        "LEFT JOIN permission_grants p ON (c.candidate_kind=0 AND p.coordinate_key=c.projection_key) "
        "OR (c.candidate_kind=1 AND " + _projection_event("p.", "e.") + ") "
        f"LEFT JOIN events g ON e.event_type={bind('revoked')} AND "
        "g.sequence=(SELECT MAX(grant_event.sequence) FROM events grant_event "
        f"WHERE grant_event.event_type={bind('granted')} AND "
        + _same_events("grant_event.", "e.")
        + ")"
    )
    return ctes, tuple(columns), joins, parameters


def candidate_facts(store, filters, status, limit, types):
    ctes, columns, joins, parameters = candidate_definition(filters, status, types)
    query = "WITH " + ctes + " SELECT " + ", ".join(columns) + joins
    with closing(iter_rows(store._connection, query, parameters)) as records:
        return select_candidates(store, records, filters, limit)


def select_candidates(store, records, filters, limit):
    """Pure selection preserving full-key/index checks and canonical-only keys."""
    selected = {}
    for record in records:
        if record["candidate_kind"] == 0:
            projection = {name: record["p_" + name] for name in (*FIELDS, *_INDEXES)}
            store._rows.validate(projection)
            if any(projection[name] != value for name, value in filters.items()):
                raise ValueError("permission scope index is inconsistent.")
            key = tuple(projection[name] for name in KEYS)
        else:
            key = tuple(record["key_" + name] for name in KEYS)
        if key not in selected:
            selected[key] = record
            if limit is not None and len(selected) > limit:
                del selected[max(selected, key=_sort_key)]
    return tuple((key, selected[key]) for key in sorted(selected, key=_sort_key))


def split_facts(store, key, record):
    projection = None
    if record["p_coordinate_key"] is not None:
        projection = {name: record["p_" + name] for name in (*FIELDS, *_INDEXES)}
        store._rows.validate(projection, dict(zip(KEYS, key, strict=True)))
        projection = {name: projection[name] for name in FIELDS}

    def event(alias):
        return (
            None
            if record[alias + "_id"] is None
            else {name: record[alias + "_" + name] for name in _EVENT_FIELDS}
        )

    return projection, event("e"), event("g")
