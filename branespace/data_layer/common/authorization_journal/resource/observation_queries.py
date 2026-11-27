"""Finite direct-resource, default and recipient witnesses for one OAuth phase.

Normalized rows locate candidate facts in the active snapshot. Ceremony and
input decoders confirm each locator against its canonical record, including
canonical-only root candidates.
"""

import hashlib

from branespace.data_layer.common.authorization_journal.ceremony.acquisition.current import (
    default_connection_query_parts,
)
from branespace.data_layer.common.authorization_journal.resource.direct_invocations import (
    replay_direct_resource_invocation,
)
from branespace.data_layer.common.authorization_journal.source.inputs import InputRoots
from branespace.kernel.domain.substrate.connections import (
    ConnectionDefaultRecord,
    validate_connection_type_id,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    digest,
    identity,
)

_EVENT = ("id", "sequence", "event_type", "actor_id", "source", "payload_json", "created_at")
_DEFAULT = ("connection_type_id", "connection_id", "set_at")


def _constant(sql, dialect):
    return sql + (" FROM dual" if dialect == "oracle" else "")


def _bounded(sql, count, dialect):
    if dialect == "sqlserver":
        return sql.replace("SELECT ", f"SELECT TOP ({count}) ", 1)
    return sql + (f" FETCH FIRST {count} ROWS ONLY" if dialect == "oracle" else f" LIMIT {count}")


def default_parts(connection_type_id, *, bind, dialect):
    validate_connection_type_id(connection_type_id)
    native = dialect in {"oracle", "mysql", "sqlserver"}
    parameter = (
        hashlib.sha256(connection_type_id.encode("utf-8")).digest()
        if native
        else connection_type_id
    )
    return (
        ("resource_default_key AS (" + _constant("SELECT '1' AS record_key", dialect) + ")",),
        (
            "SELECT 'resource_default' AS record_role,record_key,NULL AS record_position "
            "FROM resource_default_key",
        ),
        tuple("resource_default." + name + " AS resource_default_" + name for name in _DEFAULT),
        (
            "LEFT JOIN connection_defaults resource_default ON k.record_role='resource_default' AND "
            "resource_default."
            + ("type_key" if native else "connection_type_id")
            + "="
            + bind("resource_connection_type"),
        ),
        {"resource_connection_type": parameter},
    )


def decode_default(records, connection_type_id):
    selected = tuple(row for row in records if row["record_role"] == "resource_default")
    if len(selected) != 1:
        raise AuthorizationCeremonyUnavailable
    row = selected[0]
    value = ConnectionDefaultRecord(**{name: row["resource_default_" + name] for name in _DEFAULT})
    if value.connection_type_id != connection_type_id:
        raise AuthorizationCeremonyUnavailable
    return value


def _invocation_selector(dialect):
    # Preserve the existing direct journal's selector, including non-resource
    # traces with the same invocation ID. The OAuth-only generated column would
    # hide such a collision and is not an equivalent replacement.
    if dialect == "sqlite":
        return "json_extract(payload_json, '$.invocation_id')"
    if dialect == "postgresql":
        return "(payload_json::jsonb->>'invocation_id') COLLATE \"C\""
    if dialect == "oracle":
        return "JSON_VALUE(payload_json, '$.invocation_id.stringOnly()' RETURNING VARCHAR2(4000))"
    if dialect == "mysql":
        # JSON_TYPE has its own utf8mb4_bin collation. Give both JSON
        # expressions the adapter's exact collation before comparing/unioning.
        return (
            "CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json,'$.invocation_id')) "
            "COLLATE utf8mb4_0900_bin)='STRING' "
            "AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.invocation_id')) "
            "COLLATE utf8mb4_0900_bin))<=4000 "
            "THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.invocation_id')) "
            "COLLATE utf8mb4_0900_bin) END"
        )
    if dialect == "sqlserver":
        value = "[__core__].core_json_scalar(payload_json,N'$',N'invocation_id',N'1')"
        return (
            f"CASE WHEN LEN(({value})+N'#')-1<=4000 THEN "
            f"({value}) COLLATE Latin1_General_100_BIN2_UTF8 END"
        )
    raise AuthorizationCeremonyUnavailable


def resource_parts(invocation_id, binding_digest, *, bind, dialect):
    identity(invocation_id)
    digest(binding_digest)
    return _resource_parts(invocation_id, binding_digest, bind=bind, dialect=dialect)


def binding_resource_parts(invocation_id, *, bind, dialect):
    """Cold recipient coordinates are supplied by the canonical-validated binding."""
    identity(invocation_id)
    return _resource_parts(invocation_id, None, bind=bind, dialect=dialect)


def _resource_parts(invocation_id, binding_digest, *, bind, dialect):
    direct = _bounded(
        "SELECT id FROM events WHERE event_type='kernel.capability.invocation.traced' AND "
        + _invocation_selector(dialect)
        + "="
        + bind("resource_invocation")
        + " ORDER BY sequence",
        4,
        dialect,
    )
    rejected = _bounded(
        "SELECT binding_digest FROM oauth_recipient_rejections WHERE binding_digest="
        + (
            bind("resource_binding")
            if binding_digest is not None
            else "(SELECT binding_digest FROM resource_input_roots)"
        ),
        1,
        dialect,
    )
    return (
        ("resource_direct_keys AS (" + direct + ")", "resource_denial AS (" + rejected + ")"),
        (
            "SELECT 'resource_direct' AS record_role,id AS record_key,NULL AS record_position "
            "FROM resource_direct_keys",
            _constant(
                "SELECT 'resource_recipient' AS record_role,'1' AS record_key,NULL AS record_position",
                dialect,
            ),
        ),
        (
            *("resource_direct." + name + " AS resource_direct_" + name for name in _EVENT),
            "resource_denial.binding_digest AS resource_rejected_binding",
        ),
        (
            "LEFT JOIN events resource_direct ON k.record_role='resource_direct' AND resource_direct.id=k.record_key",
            "LEFT JOIN resource_denial ON k.record_role='resource_recipient'",
        ),
        {"resource_invocation": invocation_id}
        | ({} if binding_digest is None else {"resource_binding": binding_digest}),
    )


def decode_resource(records, *, invocation_id, event):
    denial = tuple(row for row in records if row["record_role"] == "resource_recipient")
    if len(denial) != 1 or denial[0]["resource_rejected_binding"] is not None:
        raise AuthorizationCeremonyUnavailable
    events = []
    for row in records:
        if row["record_role"] != "resource_direct":
            continue
        value = event({name: row["resource_direct_" + name] for name in _EVENT})
        if row["record_key"] != value.id or value.payload.get("invocation_id") != invocation_id:
            raise AuthorizationCeremonyUnavailable
        events.append(value)
    if len({value.id for value in events}) != len(events):
        raise AuthorizationCeremonyUnavailable
    return replay_direct_resource_invocation(
        tuple(sorted(events, key=lambda value: value.sequence))
    )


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
