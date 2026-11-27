"""Complete replay-local canonical dependencies, acquired in bounded SQL batches.

The existing journal owns the snapshot/writer. No rows or decisions escape this
single reconstruction, and live grant checks keep their original reader.
"""

from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
    operation_reservation,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.publications import (
    PUBLICATION_EVENTS,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    refresh_grant_key,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    EFFECT_EVENT_FIELDS,
    EFFECT_RESERVED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    replay_operation_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    parse_protocol_json,
)

_KEYS = 128
_ROWS = 2048
_GRANT_FIELDS = (
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "authority_scope_schema_id",
    "authority_scope_digest",
)


def require_single_identity(operation, rows, event):
    """The original all-reservations validator, shared with unbatched callers."""
    value = operation.payload
    for row in rows:
        fact = event(row)
        if (fact.source, fact.actor_id) != (
            OPERATION_EVENT_SOURCE,
            "ai.branespace.core.connections"
            if fact.payload.get("operation_kind") == "refresh"
            else "local.node.operator",
        ):
            raise AuthorizationCeremonyUnavailable
        old = replay_operation_event(
            None,
            OPERATION_RESERVED_EVENT,
            parse_protocol_json(row["payload_json"].encode(), maximum_bytes=16384),
        ).record.payload
        if (
            old["authorization_profile_id"] == value["authorization_profile_id"]
            and old["authorization_id"] != value["authorization_id"]
        ):
            raise AuthorizationCeremonyConflict


def _text(dialect, field):
    # These are closed canonical-event selectors, never caller-supplied SQL paths.
    if field not in {"effect_id", "connection_id", "operation_record.connection_id"}:
        raise AuthorizationCeremonyUnavailable
    if dialect == "postgresql":
        path = "{" + field.replace(".", ",") + "}"
        return f"(payload_json::jsonb#>>'{path}') COLLATE \"C\""
    if dialect == "mysql":
        value = (
            f"CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.{field}')) "
            f"COLLATE utf8mb4_0900_bin='STRING' THEN "
            f"JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.{field}')) COLLATE utf8mb4_0900_bin END"
        )
        return f"(CASE WHEN CHAR_LENGTH({value})<=4000 THEN {value} END)"
    if dialect == "oracle":
        return f"JSON_VALUE(payload_json,'$.{field}.stringOnly()' RETURNING VARCHAR2(4000))"
    if dialect == "sqlserver":
        path, _, name = field.rpartition(".")
        parent = "$" + ("." + path if path else "")
        value = (
            f"([__core__].core_json_scalar(payload_json,N'{parent}',N'{name}',N'1') "
            "COLLATE Latin1_General_100_BIN2_UTF8)"
        )
        return f"(CASE WHEN LEN({value}+N'#')-1<=4000 THEN {value} END)"
    return f"json_extract(payload_json,'$.{field}')"


def _grant_field(dialect, name):
    if dialect == "postgresql":
        return f"(e.payload_json::jsonb->>'{name}') COLLATE \"C\""
    if dialect == "mysql":
        from branespace.data_layer.mysql.governance.permissions.queries import _field
    elif dialect == "oracle":
        from branespace.data_layer.oracle.governance.permissions.queries import _field
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.governance.permissions.queries import _field
    else:
        return f"json_extract(e.payload_json,'$.{name}')"
    return _field(name, "e.")


def _bounded(sql, count, dialect):
    if dialect in ("sqlite", "postgresql", "mysql"):
        return sql + f" LIMIT {count}"
    if dialect == "oracle":
        return sql + f" FETCH FIRST {count} ROWS ONLY"
    return sql + f" OFFSET 0 ROWS FETCH NEXT {count} ROWS ONLY"


class HistoryDependencies:
    def __init__(self, journal, facts, *, read, event, bind, dialect, decode):
        self._journal, self._read, self._event = journal, read, event
        self._bind, self._dialect, self._decode = bind, dialect, decode
        operations, effects, connections, refresh = set(), set(), set(), {}
        for fact in facts:
            value = fact.payload
            for name, target in (("operation_id", operations), ("effect_id", effects)):
                key = value.get(name)
                if type(key) is str:
                    target.add(key)
            record = value.get("operation_record", value)
            key = record.get("connection_id") if hasattr(record, "get") else None
            if type(key) is str:
                connections.add(key)
            invocation = value.get("invocation_record")
            if hasattr(invocation, "get") and "grant_event_revision" in invocation:
                refresh[value.get("operation_id")] = invocation
        self._operations = self._first_rows(operations, "oauth_ceremony_subject_id", 1)
        self._effects = self._first_rows(
            effects, _text(dialect, "effect_id"), 2, event_type=EFFECT_RESERVED_EVENT
        )
        self._identities = self._identity_rows(connections)
        requests = {}
        for fact in facts:
            invocation = refresh.get(fact.payload.get("operation_id"))
            if invocation is not None and fact.event_type in (
                *EFFECT_EVENT_FIELDS,
                *PUBLICATION_EVENTS,
            ):
                key = refresh_grant_key(invocation["authority_scope"])
                coordinate = tuple(key[name] for name in _GRANT_FIELDS)
                requests[(coordinate, fact.sequence)] = key
        self._grants = self._grant_rows(requests)

    def _select(self, sql, parameters, maximum):
        return self._read(_bounded(sql, maximum, self._dialect), parameters, maximum)

    def _predicate(self, values, parameters, prefix="key"):
        names = tuple(f"{prefix}_{i}" for i in range(len(values)))
        parameters.update(zip(names, values, strict=True))
        return "(" + ",".join(self._bind(name) for name in names) + ")"

    def _first_rows(self, identities, field, count, *, event_type=None):
        result = {key: [] for key in identities}
        identities = tuple(sorted(identities))
        for offset in range(0, len(identities), _KEYS):
            keys = identities[offset : offset + _KEYS]
            parameters = {}
            predicate = field + " IN " + self._predicate(keys, parameters)
            if event_type is not None:
                parameters["kind"] = event_type
                predicate += " AND event_type=" + self._bind("kind")
            sql = (
                "SELECT * FROM (SELECT e.*, " + field + " AS dependency_key, "
                "ROW_NUMBER() OVER (PARTITION BY " + field + " ORDER BY sequence) "
                "AS dependency_position FROM events e WHERE "
                + predicate
                + ") matched WHERE dependency_position<="
                + str(count)
                + " ORDER BY sequence"
            )
            for row in self._select(sql, parameters, count * len(keys)):
                result[row["dependency_key"]].append(row)
        return result

    def _identity_rows(self, identities):
        result = {key: [] for key in identities}
        identities = tuple(sorted(identities))
        first = _text(self._dialect, "connection_id")
        second = _text(self._dialect, "operation_record.connection_id")
        for offset in range(0, len(identities), _KEYS):
            keys = identities[offset : offset + _KEYS]
            parameters = {"kind": OPERATION_RESERVED_EVENT}
            selected = self._predicate(keys, parameters)
            sql = (
                f"SELECT e.*, {first} AS direct_connection, {second} AS nested_connection "
                "FROM events e WHERE event_type="
                + self._bind("kind")
                + f" AND ({first} IN {selected} OR {second} IN {selected})"
            )
            after = 0
            while True:
                rows = self._select(
                    sql + " AND sequence>" + self._bind("after") + " ORDER BY sequence",
                    parameters | {"after": after},
                    _ROWS,
                )
                for row in rows:
                    for key in {row["direct_connection"], row["nested_connection"]} & set(keys):
                        result[key].append(row)
                if len(rows) < _ROWS:
                    break
                after = rows[-1]["sequence"]
        return result

    def _grant_rows(self, requests):
        result = {request: None for request in requests}
        items = tuple(requests)
        for offset in range(0, len(items), _KEYS):
            selected = items[offset : offset + _KEYS]
            parameters, arms = {}, []
            for index, (coordinate, cutoff) in enumerate(selected):
                values = (index, cutoff, *coordinate)
                names = ("ordinal", "cutoff", *_GRANT_FIELDS)
                columns = []
                for name, value in zip(names, values, strict=True):
                    key = f"request_{index}_{name}"
                    parameters[key] = value
                    columns.append(self._bind(key) + " AS " + name)
                arms.append(
                    "SELECT "
                    + ",".join(columns)
                    + (" FROM dual" if self._dialect == "oracle" else "")
                )
            predicates = [
                "e.sequence<r.cutoff",
                "e.event_type IN (" + self._bind("granted") + "," + self._bind("revoked") + ")",
            ]
            parameters.update(
                granted=SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                revoked=SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
            )
            for name in _GRANT_FIELDS:
                field = _grant_field(self._dialect, name)
                if self._dialect == "oracle":
                    predicates.append(f"DBMS_LOB.COMPARE({field},TO_CLOB(r.{name}))=0")
                elif self._dialect == "mysql":
                    predicates.append(f"STRCMP({field},r.{name})=0")
                else:
                    predicates.append(f"{field}=r.{name}")
            sql = (
                "SELECT r.ordinal,e.* FROM ("
                + " UNION ALL ".join(arms)
                + ") r JOIN events e ON e.sequence="
                "(SELECT MAX(e.sequence) FROM events e WHERE "
                + " AND ".join(predicates)
                + ") ORDER BY r.ordinal"
            )
            for row in self._select(sql, parameters, len(selected)):
                result[selected[row["ordinal"]]] = row
        return result

    def _reservation(self, operation_id):
        if operation_id not in self._operations:
            return self._journal._reservation(operation_id)
        rows = self._operations[operation_id]
        return operation_reservation(None if not rows else self._event(rows[0]), operation_id)

    def _effect_reservation_ids(self, effect_id):
        if effect_id not in self._effects:
            return self._journal._effect_reservation_ids(effect_id)
        return tuple(row["id"] for row in self._effects[effect_id])

    def _require_single_identity(self, operation):
        key = operation.payload["connection_id"]
        if key not in self._identities:
            return self._journal._require_single_identity(operation)
        require_single_identity(operation, self._identities[key], self._event)

    def _require_refresh_grant(self, *, authority, revision=None, before_sequence=None):
        key = refresh_grant_key(authority)
        request = (tuple(key[name] for name in _GRANT_FIELDS), before_sequence)
        if before_sequence is None or request not in self._grants:
            return self._journal._require_refresh_grant(
                authority=authority, revision=revision, before_sequence=before_sequence
            )
        row = self._grants[request]
        if (
            row is None
            or row["sequence"] != revision
            or row["event_type"] != SCOPED_PERMISSION_GRANTED_EVENT_TYPE
            or row["source"] != SCOPED_PERMISSION_EVENT_SOURCE
            or self._decode(row["payload_json"]) != dict(key, authority_scope=authority)
        ):
            raise AuthorizationCeremonyConflict
        return revision
