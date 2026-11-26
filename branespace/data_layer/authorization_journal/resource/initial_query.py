"""Cold resource selectors and facts acquired inside their one coherent snapshot.

Normalized rows select finite canonical witnesses; they never authorize a read.
The existing ceremony and input decoders validate every locator against its
canonical record, including independent canonical-only root candidates.
"""

from branespace.data_layer.authorization_journal.ceremony.acquisition.current import (
    default_connection_query_parts,
)
from branespace.data_layer.authorization_journal.source.inputs import InputRoots
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)

from .observation_queries import _constant, default_parts


def default_lookup(connection_type_id, *, bind, dialect):
    part = default_parts(connection_type_id, bind=bind, dialect=dialect)
    field = "type_key" if dialect in ("mysql", "oracle", "sqlserver") else "connection_type_id"
    cte = (
        "resource_default_lookup AS (SELECT connection_id FROM connection_defaults WHERE "
        + field
        + "="
        + bind("resource_connection_type")
        + ")"
    )
    return cte, part[4]


def ceremony_parts(connection_type_id, *, profile_id, bind, dialect):
    lookup, parameters = default_lookup(connection_type_id, bind=bind, dialect=dialect)
    ctes, keys, columns, joins, values = default_connection_query_parts(
        profile_id=profile_id, bind=bind, dialect=dialect
    )
    return (lookup, *ctes), keys, columns, joins, parameters | values


def roots_parts(*, dialect):
    return (
        (
            "resource_input_roots AS (SELECT DISTINCT h.connection_id,a.registration_id,"
            "a.selection_id,h.binding_digest FROM head h JOIN approvals a "
            "ON a.operation_id=h.binding_operation_id)",
        ),
        (
            _constant(
                "SELECT 'resource_input_roots' AS record_role,'1' AS record_key,NULL AS record_position",
                dialect,
            ),
        ),
        tuple(
            "resource_input_roots." + name + " AS resource_root_" + name
            for name in ("connection_id", "registration_id", "selection_id", "binding_digest")
        ),
        ("LEFT JOIN resource_input_roots ON k.record_role='resource_input_roots'",),
        {},
    )


def require_roots(records, roots, binding):
    rows = tuple(row for row in records if row["record_role"] == "resource_input_roots")
    if len(rows) != 1 or rows[0]["record_key"] != "1" or rows[0]["record_position"] is not None:
        raise AuthorizationCeremonyUnavailable
    row = rows[0]
    selected = InputRoots(
        *(
            row["resource_root_" + name]
            for name in ("connection_id", "registration_id", "selection_id")
        )
    )
    if selected != roots or row["resource_root_binding_digest"] != binding:
        raise AuthorizationCeremonyUnavailable
