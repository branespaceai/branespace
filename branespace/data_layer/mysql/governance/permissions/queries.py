"""Native exact CLOB key queries; bounded selection never truncates authority."""

from branespace.data_layer.mysql.database.statements import row
from branespace.data_layer.mysql.governance.permissions.projection import (
    KEYS,
    SCOPED_KEYS,
    coordinate_key,
)


def _field(name, alias=""):
    # Names are closed permission-coordinate constants supplied by this adapter.
    return (
        f"(CASE WHEN (JSON_TYPE(JSON_EXTRACT("
        f"{alias}"
        f"payload_json, '$."
        f"{name}"
        f"')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT("
        f"{alias}"
        f"payload_json, '$."
        f"{name}"
        f"')) COLLATE utf8mb4_0900_bin) END)"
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
    framed = ",".join("OCTET_LENGTH(" + value + "),':'," + value for value in values)
    return column + "=UNHEX(SHA2(CONCAT(" + framed + "),256))"


def _latest_fact_statement(fields, types, before_sequence):
    binds = {f"type{i}": value for i, value in enumerate(types)}
    predicates = [f"event_type IN ({', '.join(f'%({name})s' for name in binds)})"]
    predicates.append(_event_coordinate_match(fields))
    if before_sequence is not None:
        predicates.append("sequence < %(before_sequence)s")
        binds["before_sequence"] = before_sequence
    predicates += [f"STRCMP({_field(name)},%({name})s)=0" for name in fields]
    return (
        "SELECT * FROM events WHERE " + " AND ".join(predicates) + " ORDER BY sequence DESC LIMIT 1"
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
