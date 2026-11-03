"""Native exact CLOB key queries; bounded selection never truncates authority."""

from branespace.data_layer.oracle.database.statements import row
from branespace.data_layer.oracle.governance.permissions.projection import coordinate_key


def _field(name, alias=""):
    # Names are closed permission-coordinate constants supplied by this adapter.
    return f"JSON_VALUE({alias}payload_json, '$.{name}.stringOnly()' RETURNING CLOB)"


def _latest_fact_statement(fields, types, before_sequence):
    binds = {f"type{i}": value for i, value in enumerate(types)}
    predicates = [f"event_type IN ({', '.join(':' + name for name in binds)})"]
    if before_sequence is not None:
        predicates.append("sequence < :before_sequence")
        binds["before_sequence"] = before_sequence
    predicates += [f"DBMS_LOB.COMPARE({_field(name)}, :{name})=0" for name in fields]
    return (
        "SELECT * FROM events WHERE "
        + " AND ".join(predicates)
        + " ORDER BY sequence DESC FETCH FIRST 1 ROW ONLY"
    ), binds | fields


def latest_fact(connection, fields, types, *, before_sequence=None):
    statement, parameters = _latest_fact_statement(fields, types, before_sequence)
    return row(connection, statement, parameters, clob_parameters=tuple(fields))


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
        "FROM (SELECT 1 AS singleton FROM DUAL) k "
        "LEFT JOIN scoped_permission_grants g ON g.coordinate_key=:projection_key "
        "LEFT JOIN current_fact e ON 1=1",
        parameters,
        clob_parameters=tuple(fields),
    )
