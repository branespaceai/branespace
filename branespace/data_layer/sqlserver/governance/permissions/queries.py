"""Native exact text-key queries; bounded selection never truncates authority."""

from contextlib import closing

from branespace.data_layer.sqlserver.database.statements import iter_rows, row
from branespace.data_layer.sqlserver.governance.permissions.projection import KEYS, coordinate_key


def _field(name, alias=""):
    # Names are closed permission-coordinate constants supplied by this adapter.
    return (
        f"([__core__].core_json_scalar("
        f"{alias}"
        f"payload_json,N'$',N'"
        f"{name}"
        f"',N'1') COLLATE Latin1_General_100_BIN2_UTF8)"
    )


def latest_fact(connection, fields, types, *, before_sequence=None):
    binds = {f"type{i}": value for i, value in enumerate(types)}
    predicates = [f"event_type IN ({', '.join(f'%({name})s' for name in binds)})"]
    if before_sequence is not None:
        predicates.append("sequence < %(before_sequence)s")
        binds["before_sequence"] = before_sequence
    predicates += [
        (
            f"(CASE WHEN CONVERT(varbinary(max),"
            f"{_field(name)}"
            f")=CONVERT(varbinary(max),%("
            f"{name}"
            f")s) THEN 0 WHEN "
            f"{_field(name)}"
            f" IS NULL OR %("
            f"{name}"
            f")s IS NULL THEN NULL ELSE 1 END)=0"
        )
        for name in fields
    ]
    return row(
        connection,
        (
            f"SELECT * FROM events WHERE "
            f"{' AND '.join(predicates)}"
            f" ORDER BY sequence DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
        ),
        binds | fields,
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
        conditions.append(f"{index}=%({index})s")
        parameters[index] = coordinate_key((value,))
    if status is not None:
        conditions.append("status=%(status)s")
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
        (
            f"((CASE WHEN CONVERT(varbinary(max),"
            f"{_field(name, 'n.')}"
            f")=CONVERT(varbinary(max),"
            f"{_field(name, 'e.')}"
            f") THEN 0 WHEN "
            f"{_field(name, 'n.')}"
            f" IS NULL OR "
            f"{_field(name, 'e.')}"
            f" IS NULL THEN NULL ELSE 1 END)=0 OR ("
            f"{_field(name, 'n.')}"
            f" IS NULL AND "
            f"{_field(name, 'e.')}"
            f" IS NULL))"
        )
        for name in KEYS
    )
    query = "SELECT " + ", ".join(f"{_field(name, 'e.')} AS {name}" for name in KEYS)
    query += " FROM events e WHERE e.event_type IN (%(granted)s, %(revoked)s) AND NOT EXISTS ("
    query += (
        f"SELECT 1 FROM events n WHERE n.event_type IN (%(granted)s, %(revoked)s) AND "
        f"n.sequence>e.sequence AND "
        f"{equal}"
        f")"
    )
    parameters = {"granted": types[0], "revoked": types[1]}
    # Exact text filters precede selection, including strings exceeding scalar bind limits.
    for name, value in filters.items():
        query += (
            f" AND (CASE WHEN CONVERT(varbinary(max),"
            f"{_field(name, 'e.')}"
            f")=CONVERT(varbinary(max),%("
            f"{name}"
            f")s) THEN 0 WHEN "
            f"{_field(name, 'e.')}"
            f" IS NULL OR %("
            f"{name}"
            f")s IS NULL THEN NULL ELSE 1 END)=0"
        )
        parameters[name] = value
    if status is not None:
        query += " AND e.event_type=%(selected_type)s"
        parameters["selected_type"] = types[0] if status == "active" else types[1]
    with closing(iter_rows(store._connection, query, parameters)) as records:
        for record in records:
            consider(tuple(record[name] for name in KEYS))
    return tuple(sorted(selected, key=_sort_key))
