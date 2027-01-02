"""Native exact CLOB key queries; bounded selection never truncates authority."""

from branespace.data_layer.oracle.database.statements import row
from branespace.data_layer.oracle.governance.permissions.projection import (
    KEYS,
    SCOPED_KEYS,
    coordinate_key,
)
from branespace.kernel.domain.governance.permissions import RiskClass


def _field(name, alias=""):
    # Names are closed permission-coordinate constants supplied by this adapter.
    return f"JSON_VALUE({alias}payload_json, '$.{name}.stringOnly()' RETURNING CLOB)"


def _event_coordinate_match(fields, *, prefix=""):
    """Candidate index only; callers retain every full typed key comparison."""
    if set(fields) == set(SCOPED_KEYS):
        names = SCOPED_KEYS
    elif set(fields) == set(KEYS):
        names = KEYS
    else:
        return "1=1"
    values = [":" + prefix + name for name in names]
    values += ["TO_CLOB('permission-key-v1')"] * (5 - len(values))
    fields = [_field(name) for name in names]
    kinds = ("scoped_granted", "scoped_revoked") if names == SCOPED_KEYS else ("granted", "revoked")
    guard = "event_type IN (" + ",".join("'kernel.permission." + kind + "'" for kind in kinds)
    guard += ") AND " + " AND ".join(field + " IS NOT NULL" for field in fields)
    fields += ["TO_CLOB('permission-key-v1')"] * (5 - len(fields))
    coordinate = "CASE WHEN " + guard + " THEN scoped_fact_coordinate(" + ",".join(fields) + ") END"
    return "(" + coordinate + ")=scoped_fact_coordinate(" + ",".join(values) + ")"


def _event_key_predicates(fields, *, prefix="", before=False):
    # Oracle may scan both event types for every key. Test the selective digest
    # before comparing the shared caller and schema. Keep all full CLOB checks.
    def exact(name):
        return f"DBMS_LOB.COMPARE({_field(name)}, :{prefix}{name})=0"

    digest = "authority_scope_digest"
    if digest in fields:
        yield exact(digest)
    yield _event_coordinate_match(fields, prefix=prefix)
    if before:
        yield "sequence < :before_sequence"
    for name in fields:
        if name != digest:
            yield exact(name)


def _latest_fact_statement(fields, types, before_sequence):
    # Domain keys retain the validated enum. Bind its exact text value so a
    # short risk label does not acquire an escaping temporary CLOB locator.
    if type(fields.get("risk_class")) is RiskClass:
        fields = fields | {"risk_class": fields["risk_class"].value}
    binds = {f"type{i}": value for i, value in enumerate(types)}
    predicates = [f"event_type IN ({', '.join(':' + name for name in binds)})"]
    predicates.extend(_event_key_predicates(fields, before=before_sequence is not None))
    if before_sequence is not None:
        binds["before_sequence"] = before_sequence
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
