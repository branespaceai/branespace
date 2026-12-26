"""Shared permission evidence and ordinary grants for fixed resource acquisition.

Native permission owners retain candidate selection, index checks and payload
decoding. These parts carry raw records, never permission decisions. Excessive
or malformed exact-scope candidates fail closed instead of returning a prefix.
"""

from dataclasses import asdict

from branespace.kernel.domain.governance.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
    PERMISSION_REVOKED_EVENT_TYPE,
    PermissionGrant,
    PermissionGrantRecord,
    PermissionGrantStatus,
    parse_permission_grant_audit_payload,
    require_non_empty,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

_KEYS = ("caller_plugin_id", "capability_name", "risk_class")
_FIELDS = (*_KEYS, "granted_by", "granted_at", "status", "revoked_by", "revoked_at")
_EVENTS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_TYPES = (PERMISSION_GRANTED_EVENT_TYPE, PERMISSION_REVOKED_EVENT_TYPE)
_PREFIX = "resource_permission_"
_MAXIMUM = 100
_FAILED = "Permission grants contradict canonical authority or are unavailable."


GRANT_KEY = (
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "authority_scope_schema_id",
    "authority_scope_digest",
)
GRANT_COLUMNS = (
    *GRANT_KEY,
    "authority_scope_json",
    "status",
    "granted_by",
    "granted_at",
    "revoked_by",
    "revoked_at",
)
INDEXED_GRANT_COLUMNS = (
    *GRANT_COLUMNS,
    "coordinate_key",
    "caller_key",
    "capability_key",
    "scope_key",
)


_GRANT_EVENT_COLUMNS = ("sequence", "event_type", "source", "payload_json")


def scoped_grant_parameters(grant):
    return {
        "operation_grant_" + name: grant.risk_class.value
        if name == "risk_class"
        else getattr(grant, name)
        for name in GRANT_KEY
    }


def scoped_grant_columns(columns):
    selected = ["operation_grant." + name + " AS operation_grant_" + name for name in columns]
    selected.extend(
        "operation_grant_event." + name + " AS operation_grant_" + name
        for name in _GRANT_EVENT_COLUMNS
    )
    return selected


def scoped_grant_row(source, columns):
    names = (*columns, *_GRANT_EVENT_COLUMNS)
    row = {name: source["operation_grant_" + name] for name in names}
    if row["caller_plugin_id"] is None and row["sequence"] is None:
        return None
    if row["caller_plugin_id"] is None or row["sequence"] is None:
        raise ValueError("Scoped permission canonical evidence is incomplete.")
    return row


def scoped_grant_payload(record):
    return {
        "caller_plugin_id": record.caller_plugin_id,
        "capability_name": record.capability_name,
        "risk_class": record.risk_class.value,
        "authority_scope_schema_id": record.authority_scope_schema_id,
        "authority_scope_digest": record.authority_scope_digest,
        "authority_scope": record.authority_scope,
    }


def scoped_grant_fields(row):
    fields = (*GRANT_KEY, "granted_by", "granted_at", "status", "revoked_by", "revoked_at")
    return {name: row[name] for name in fields}


def scoped_grant_evidence(record, row):
    if row["source"] != SCOPED_PERMISSION_EVENT_SOURCE:
        raise ValueError
    expected = scoped_grant_payload(record)
    status = (
        ScopedPermissionGrantStatus.ACTIVE
        if row["event_type"] == SCOPED_PERMISSION_GRANTED_EVENT_TYPE
        else ScopedPermissionGrantStatus.REVOKED
    )
    return expected, status


def _limit(value):
    if type(value) is not int or not 1 <= value <= 100:
        raise ValueError("limit must be an integer between 1 and 100.")


def require_audit_window(after_sequence, limit):
    _limit(limit)
    if type(after_sequence) is not int or not 0 <= after_sequence < 2**63:
        raise ValueError("after_sequence must be a nonnegative ledger sequence.")


def canonical_grant_event(event, key):
    payload = parse_permission_grant_audit_payload(event.payload)
    if (
        event.source != PERMISSION_EVENT_SOURCE
        or event.event_type not in _TYPES
        or (key is not None and payload != asdict(key))
    ):
        raise PermissionGrantReadError(_FAILED)
    return event


def current_grant_status(record, event):
    expected = (
        PermissionGrantStatus.ACTIVE
        if event.event_type == PERMISSION_GRANTED_EVENT_TYPE
        else PermissionGrantStatus.REVOKED
    )
    if record.status is not expected:
        raise PermissionGrantReadError(_FAILED)
    return expected


def checked_grant_record(record, event, grant, expected):
    if (
        record.granted_by != grant.actor_id
        or grant.sequence > event.sequence
        or (expected is PermissionGrantStatus.REVOKED and record.revoked_by != event.actor_id)
    ):
        raise PermissionGrantReadError(_FAILED)
    return record


def _native(dialect):
    if dialect == "mysql":
        from branespace.data_layer.mysql.governance.permissions import batch, reads
    elif dialect == "oracle":
        from branespace.data_layer.oracle.governance.permissions import batch, reads
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.governance.permissions import batch, reads
    else:
        raise ValueError("Unsupported native permission owner.")
    return batch, reads


def _basic(filters, bind, dialect):
    def field(name):
        if dialect == "sqlite":
            return f"json_extract(payload_json,'$.{name}')"
        return f"(payload_json::jsonb->>'{name}') COLLATE \"C\""

    projection = " AND ".join(name + "=" + bind(name) for name in filters)
    canonical = " AND ".join(field(name) + "=" + bind(name) for name in filters)
    ctes = (
        "permission_facts AS (SELECT sequence,id,event_type,actor_id,source,payload_json,created_at,"
        + ",".join(field(name) + " AS " + name for name in _KEYS)
        + " FROM events WHERE event_type IN ("
        + bind("granted")
        + ","
        + bind("revoked")
        + ") AND "
        + canonical
        + "), permission_ranked AS (SELECT *,ROW_NUMBER() OVER ("
        "PARTITION BY caller_plugin_id,capability_name,risk_class ORDER BY sequence DESC) "
        "AS ordinal FROM permission_facts), permission_selected AS ("
        "SELECT caller_plugin_id,capability_name,risk_class FROM permission_grants WHERE "
        + projection
        + " AND status='active' UNION SELECT caller_plugin_id,capability_name,"
        "risk_class FROM permission_ranked WHERE ordinal=1 AND event_type=" + bind("granted") + ")"
    )
    columns = ["k." + name for name in _KEYS]
    columns += ["p." + name + " AS p_" + name for name in _FIELDS]
    columns += [
        alias + "." + name + " AS " + alias + "_" + name for alias in ("e", "g") for name in _EVENTS
    ]
    joins = " FROM permission_selected k LEFT JOIN permission_grants p ON " + " AND ".join(
        "p." + name + "=k." + name for name in _KEYS
    )
    joins += " LEFT JOIN permission_ranked e ON e.ordinal=1 AND " + " AND ".join(
        "e." + name + "=k." + name for name in _KEYS
    )
    joins += " LEFT JOIN permission_facts g ON e.event_type=" + bind("revoked")
    joins += (
        " AND g.sequence=(SELECT MAX(gf.sequence) FROM permission_facts gf WHERE gf.event_type="
    )
    joins += bind("granted") + " AND " + " AND ".join("gf." + name + "=k." + name for name in _KEYS)
    joins += ")"
    return ctes, tuple(columns), joins, filters | dict(granted=_TYPES[0], revoked=_TYPES[1])


def query_parts(caller_plugin_id, capability_name, *, bind, dialect):
    filters = dict(caller_plugin_id=caller_plugin_id, capability_name=capability_name)
    for name, value in filters.items():
        require_non_empty(name, value)

    def parameter(name):
        return bind(_PREFIX + name)

    if dialect in ("sqlite", "postgresql"):
        ctes, columns, joins, values = _basic(filters, parameter, dialect)
        order = ",".join("k." + name for name in _KEYS)
    else:
        batch, _ = _native(dialect)
        ctes, columns, joins, values = batch.candidate_definition(
            filters, "active", _TYPES, bind=parameter
        )
        order = "c.candidate_kind,c.projection_key,c.latest_id"
    names = tuple(
        column.rpartition(" AS ")[2] if " AS " in column else column.rpartition(".")[2]
        for column in columns
    )
    selected = (
        (f"SELECT TOP ({_MAXIMUM + 1}) " if dialect == "sqlserver" else "SELECT ")
        + "ROW_NUMBER() OVER (ORDER BY "
        + order
        + ") AS permission_ordinal,"
        + ",".join(columns)
        + joins
    )
    if dialect != "sqlserver":
        selected += (
            f" FETCH FIRST {_MAXIMUM + 1} ROWS ONLY"
            if dialect == "oracle"
            else f" LIMIT {_MAXIMUM + 1}"
        )
    materialized = " MATERIALIZED" if dialect in ("sqlite", "postgresql") else ""
    # MySQL ROW_NUMBER is unsigned. A shared UNION with signed event/graph
    # positions would otherwise promote every owner's ordinal to DECIMAL.
    position = "CAST(permission_ordinal AS SIGNED)" if dialect == "mysql" else "permission_ordinal"
    return (
        (ctes, "permission_rows AS" + materialized + " (" + selected + ")"),
        (
            "SELECT 'permission_facts' AS record_role,'1' AS record_key,"
            + position
            + " AS record_position FROM permission_rows",
        ),
        tuple("permission_rows." + name + " AS " + _PREFIX + name for name in names),
        (
            "LEFT JOIN permission_rows ON k.record_role='permission_facts' "
            "AND permission_rows.permission_ordinal=k.record_position",
        ),
        {_PREFIX + name: value for name, value in values.items()},
    )


def decode_records(records, store, caller_plugin_id, capability_name, *, dialect):
    try:
        if len(records) > _MAXIMUM:
            raise ValueError
        positions, decoded = set(), []
        for record in records:
            position = record["record_position"]
            if (
                record["record_role"] != "permission_facts"
                or record["record_key"] != "1"
                or type(position) is not int
                or not 1 <= position <= _MAXIMUM
                or position in positions
            ):
                raise ValueError
            positions.add(position)
            decoded.append(
                {
                    name.removeprefix(_PREFIX): value
                    for name, value in record.items()
                    if name.startswith(_PREFIX)
                }
            )
        if dialect in ("sqlite", "postgresql"):
            if dialect == "sqlite":
                from branespace.data_layer.sqlite.governance.permissions import current as reads
            else:
                from branespace.data_layer.postgresql.governance.permissions import reads
            result = tuple(
                sorted(
                    (reads._batch_record(row) for row in decoded),
                    key=lambda row: (
                        row.caller_plugin_id,
                        row.capability_name,
                        row.risk_class.value,
                    ),
                )
            )
        else:
            batch, reads = _native(dialect)
            result = []
            filters = dict(caller_plugin_id=caller_plugin_id, capability_name=capability_name)
            for values, facts in batch.select_candidates(store, decoded, filters, _MAXIMUM):
                key = PermissionGrant(**dict(zip(_KEYS, values, strict=True)))
                projection, latest, grant = batch.split_facts(store, values, facts)
                record = None if projection is None else PermissionGrantRecord(**projection)
                result.append(
                    reads._validate_current(record, latest, lambda grant=grant: grant, key)
                )
        if any(
            (item.caller_plugin_id, item.capability_name, item.status)
            != (caller_plugin_id, capability_name, PermissionGrantStatus.ACTIVE)
            for item in result
        ) or len({item.risk_class for item in result}) != len(result):
            raise ValueError
        return tuple(result)
    except PermissionGrantReadError:
        raise
    except ValueError, TypeError, KeyError, AttributeError:
        raise PermissionGrantReadError(
            "Permission evidence is unavailable or inconsistent."
        ) from None
