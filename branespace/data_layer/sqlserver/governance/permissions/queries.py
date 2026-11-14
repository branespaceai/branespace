"""Native exact text-key queries; bounded selection never truncates authority."""

from branespace.data_layer.sqlserver.database.statements import row
from branespace.data_layer.sqlserver.governance.permissions.projection import (
    KEYS,
    SCOPED_KEYS,
    coordinate_key,
)


def _field(name, alias=""):
    # Names are closed permission-coordinate constants supplied by this adapter.
    return (
        f"([__core__].core_json_scalar("
        f"{alias}"
        f"payload_json,N'$',N'"
        f"{name}"
        f"',N'1') COLLATE Latin1_General_100_BIN2_UTF8)"
    )



def _event_coordinate_match(fields, *, prefix=""):
    """Candidate index only; callers retain every full typed key comparison."""
    if set(fields) == set(SCOPED_KEYS):
        names, column = SCOPED_KEYS, "scoped_permission_coordinate"
    elif set(fields) == set(KEYS):
        names, column = KEYS, "permission_coordinate"
    else:
        return "1=1"
    values = ["%(" + prefix + name + ")s" for name in names]
    values += ["N'permission-key-v1'"] * (5 - len(values))
    return column + "=[__core__].core_scoped_grant_coordinate(" + ",".join(values) + ")"


def _latest_fact_statement(fields, types, before_sequence):
    binds = {f"type{i}": value for i, value in enumerate(types)}
    predicates = [f"event_type IN ({', '.join(f'%({name})s' for name in binds)})"]
    predicates.append(_event_coordinate_match(fields))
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
    return (
        "SELECT * FROM events WHERE "
        + " AND ".join(predicates)
        + " ORDER BY sequence DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
    ), binds | fields


def latest_fact(connection, fields, types, *, before_sequence=None):
    statement, parameters = _latest_fact_statement(fields, types, before_sequence)
    return row(connection, statement, parameters)


def current_scoped_fact(connection, fields, types):
    """Read the exact projection and latest canonical fact in one statement.

    The scalar anchor preserves canonical-only and projection-only mismatches.
    Both sides remain independently selected by their full existing key rules.
    """
    statement, parameters = _latest_fact_statement(fields, types, None)
    parameters["projection_key"] = coordinate_key(fields.values())
    return row(
        connection,
        "WITH current_fact AS (" + statement + ") "
        "SELECT g.*, e.sequence, e.event_type, e.source, e.payload_json "
        "FROM (SELECT 1 AS singleton) k "
        "LEFT JOIN scoped_permission_grants g ON g.coordinate_key=%(projection_key)s "
        "LEFT JOIN current_fact e ON 1=1",
        parameters,
    )
