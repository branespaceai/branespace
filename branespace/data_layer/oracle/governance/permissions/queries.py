"""Native exact CLOB key queries; bounded selection never truncates authority."""

from contextlib import closing

from oracledb import DB_TYPE_CLOB

from branespace.data_layer.oracle.database.statements import iter_rows, row
from branespace.data_layer.oracle.governance.permissions.projection import KEYS, coordinate_key


def _field(name, alias=""):
    # Names are closed permission-coordinate constants supplied by this adapter.
    return f"JSON_VALUE({alias}payload_json, '$.{name}.stringOnly()' RETURNING CLOB)"


def latest_fact(connection, fields, types, *, before_sequence=None):
    binds = {f"type{i}": value for i, value in enumerate(types)}
    predicates = [f"event_type IN ({', '.join(':' + name for name in binds)})"]
    if before_sequence is not None:
        predicates.append("sequence < :before_sequence")
        binds["before_sequence"] = before_sequence
    predicates += [f"DBMS_LOB.COMPARE({_field(name)}, :{name})=0" for name in fields]
    return row(
        connection,
        "SELECT * FROM events WHERE "
        + " AND ".join(predicates)
        + " ORDER BY sequence DESC FETCH FIRST 1 ROW ONLY",
        binds | fields,
        clob_parameters=tuple(fields),
    )


def _sort_key(key):
    # Keep malformed/missing coordinates as candidates, after valid text keys.
    return tuple((value is None, value or "") for value in key)


def inventory(store, filters, status, limit, types):
    selected = {}

    def consider(key):
        if key in selected:
            return
        selected[key] = None
        if limit is not None and len(selected) > limit:
            del selected[max(selected, key=_sort_key)]

    conditions, parameters = [], {}
    for name, value in filters.items():
        index = {"caller_plugin_id": "caller_key", "capability_name": "capability_key"}[name]
        conditions.append(f"{index}=:{index}")
        parameters[index] = coordinate_key((value,))
    if status is not None:
        conditions.append("status=:status")
        parameters["status"] = status
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with closing(
        iter_rows(store._connection, "SELECT * FROM permission_grants" + where, parameters)
    ) as records:
        for record in records:
            store._rows.validate(record)
            if any(record[name] != value for name, value in filters.items()):
                raise ValueError("permission scope index is inconsistent.")
            consider(tuple(record[name] for name in KEYS))
    # Include canonical-only coordinates so missing projections cannot disappear.
    # CLOBs cannot be partitioned or ordered; compare complete values in the
    # anti-join and retain at most the requested number of exact keys in Python.
    equal = " AND ".join(
        f"(DBMS_LOB.COMPARE({_field(name, 'n.')}, {_field(name, 'e.')})=0 OR "
        f"({_field(name, 'n.')} IS NULL AND {_field(name, 'e.')} IS NULL))"
        for name in KEYS
    )
    query = "SELECT " + ", ".join(f"{_field(name, 'e.')} AS {name}" for name in KEYS)
    query += " FROM events e WHERE e.event_type IN (:granted, :revoked) AND NOT EXISTS ("
    query += (
        "SELECT 1 FROM events n WHERE n.event_type IN (:granted, :revoked) AND n.sequence>e.sequence AND "
        + equal
        + ")"
    )
    parameters = {"granted": types[0], "revoked": types[1]}
    # Exact text filters precede selection, including strings exceeding scalar bind limits.
    for name, value in filters.items():
        query += f" AND DBMS_LOB.COMPARE({_field(name, 'e.')}, :{name})=0"
        parameters[name] = store._connection.createlob(DB_TYPE_CLOB, value)
    if status is not None:
        query += " AND e.event_type=:selected_type"
        parameters["selected_type"] = types[0] if status == "active" else types[1]
    with closing(iter_rows(store._connection, query, parameters)) as records:
        for record in records:
            consider(tuple(record[name] for name in KEYS))
    return tuple(sorted(selected, key=_sort_key))
