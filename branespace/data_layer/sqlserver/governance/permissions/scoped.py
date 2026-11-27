"""Scoped grant projections and their exact canonical authority revision."""

from dataclasses import asdict

import pyodbc

from branespace.data_layer.common.transactions.fact_readers import read_retained_grant
from branespace.data_layer.common.transactions.observations import prompt_history_command
from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot, decode, encode
from branespace.data_layer.sqlserver.database.statements import ordered_text_keys
from branespace.data_layer.sqlserver.governance.permissions.projection import (
    SCOPED_KEYS,
    PermissionRows,
    coordinate_key,
)
from branespace.data_layer.sqlserver.governance.permissions.queries import (
    _event_coordinate_match,
    _field,
    current_scoped_fact,
    latest_fact,
)
from branespace.kernel.domain.governance.permissions import require_non_empty, validate_risk_class
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
    validate_scoped_grant_status,
)
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError


class SQLServerScopedPermissionGrantStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = (connection, transactions)
        self._rows = PermissionRows(connection, transactions, scoped=True)

    def list_current_grants(
        self,
        *,
        caller_plugin_id,
        capability_name,
        risk_class,
        status,
        limit,
        authority_scope_schema_id=None,
    ):
        try:
            require_non_empty("caller_plugin_id", caller_plugin_id)
            require_non_empty("capability_name", capability_name)
            if authority_scope_schema_id is not None:
                require_non_empty("authority_scope_schema_id", authority_scope_schema_id)
            risk = validate_risk_class(risk_class)
            state = validate_scoped_grant_status(status)
            if type(limit) is not int or limit < 1:
                raise ValueError
            with authority_snapshot(self._connection, self._transactions):
                query = "SELECT * FROM scoped_permission_grants WHERE scope_key=%(scope_key)s AND status=%(status)s"
                parameters = {
                    "scope_key": coordinate_key((caller_plugin_id, capability_name, risk.value)),
                    "status": state.value,
                }
                if authority_scope_schema_id is not None:
                    query += (
                        " AND (CASE WHEN CONVERT(varbinary(max),authority_scope_schema_id)=CONV"
                        "ERT(varbinary(max),%(schema_id)s) THEN 0 WHEN "
                        "authority_scope_schema_id IS NULL OR %(schema_id)s IS NULL THEN NULL "
                        "ELSE 1 END)=0"
                    )
                    parameters["schema_id"] = authority_scope_schema_id

                def order(stored):
                    self._rows.validate(stored)
                    if (
                        stored["caller_plugin_id"],
                        stored["capability_name"],
                        stored["risk_class"],
                    ) != (caller_plugin_id, capability_name, risk.value):
                        raise ValueError("scoped permission index is inconsistent.")
                    return (stored["authority_scope_schema_id"], stored["authority_scope_digest"])

                selected = ordered_text_keys(
                    self._connection, query, parameters, key=order, limit=limit
                )
                records = tuple(_record_from_row(stored) for stored in selected)
                for record in records:
                    fields = {name: getattr(record, name) for name in SCOPED_KEYS}
                    fact = latest_fact(self._connection, fields, _TYPES)
                    if fact is None:
                        raise ValueError
                    _require_canonical_record(record, fact)
                return records
        except ValueError, TypeError, KeyError, OverflowError, pyodbc.Error:
            raise ScopedPermissionGrantReadError(
                "scoped permission grant registry contains invalid data."
            ) from None

    def get_projection_set(self, *, grants):
        from branespace.data_layer.common.transactions.admission_rows import (
            read_projected_grant_set,
        )

        native = (
            type(self) is SQLServerScopedPermissionGrantStore
            and getattr(self.get, "__self__", None) is self
            and getattr(self.get, "__func__", None) is _PROJECTED_GET
            and ScopedPermissionGrant is _PROJECTED_SELECTOR
            and _record_from_row is _PROJECTED_DECODER
            and type(self._rows) is PermissionRows
            and self._rows.connection is self._connection
            and self._rows.transactions is self._transactions
            and self._rows.keys == SCOPED_KEYS
            and self._rows.table == "scoped_permission_grants"
            and all(
                getattr(reader := getattr(self._rows, name), "__self__", None) is self._rows
                and getattr(reader, "__func__", None) is original
                for name, original in _PROJECTED_ROW_READERS
            )
            and all(
                PermissionRows.get.__globals__.get(name) is original
                for name, original in _PROJECTED_ROW_HELPERS
            )
        )
        return read_projected_grant_set(
            self, grants, dialect="sqlserver", decode=_record_from_row, native_reader=native
        )

    def get_current_set_with_event_revisions(self, *, grants):
        from branespace.data_layer.common.transactions.admission_rows import read_current_grant_set

        if type(grants) is tuple and not grants:
            return ()
        try:
            native_reader = (
                type(self) is SQLServerScopedPermissionGrantStore
                and all(
                    getattr(reader := getattr(self, method), "__self__", None) is self
                    and getattr(reader, "__func__", None) is original
                    for method, original in _CURRENT_SET_READERS
                )
                and type(self._rows) is PermissionRows
                and getattr(validate := self._rows.validate, "__self__", None) is self._rows
                and getattr(validate, "__func__", None) is _SET_ROWS_VALIDATE
                and self._rows.connection is self._connection
                and self._rows.transactions is self._transactions
                and self._rows.keys == SCOPED_KEYS
                and self._rows.table == "scoped_permission_grants"
            )
            with authority_snapshot(self._connection, self._transactions):
                return read_current_grant_set(
                    self,
                    grants,
                    dialect="sqlserver",
                    native_reader=native_reader,
                )
        except ValueError, TypeError, KeyError, pyodbc.Error:
            raise ScopedPermissionGrantReadError(
                "scoped permission grant registry contains invalid data."
            ) from None

    def get_current_with_event_revision(self, **key_fields):
        key = ScopedPermissionGrant(**key_fields)
        try:
            with authority_snapshot(self._connection, self._transactions):
                return read_retained_grant(self, key, read=lambda: self._read_current_grant(key))
        except ValueError, TypeError, KeyError, pyodbc.Error:
            raise ScopedPermissionGrantReadError(
                "scoped permission grant registry contains invalid data."
            ) from None

    def _read_current_grant(self, key):
        fields = asdict(key)
        row = current_scoped_fact(self._connection, fields, _TYPES)
        if row is None:
            raise ValueError
        if row["coordinate_key"] is None and row["sequence"] is None:
            return None, None
        if row["coordinate_key"] is None or row["sequence"] is None:
            raise ValueError
        self._rows.validate(row, fields)
        record = _record_from_row(row)
        _require_canonical_record(record, row)
        return record, row["sequence"]

    def grant(
        self,
        *,
        caller_plugin_id,
        capability_name,
        risk_class,
        authority_scope_schema_id,
        authority_scope,
        authority_scope_digest,
        granted_by,
    ):
        self._transactions.require_writable(self._connection)
        record = ScopedPermissionGrantRecord(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            authority_scope_schema_id=authority_scope_schema_id,
            authority_scope=authority_scope,
            authority_scope_digest=authority_scope_digest,
            granted_by=granted_by,
            granted_at="1970-01-01T00:00:00.000Z",
        )
        key = record.to_grant()
        encoded = encode(record.authority_scope)
        with prompt_history_command(self, preserved=True, prompt_unchanged=("catalog",)):
            self._rows.grant(key, granted_by=record.granted_by, authority_scope_json=encoded)
            return self._required(key)

    def revoke(
        self,
        *,
        caller_plugin_id,
        capability_name,
        risk_class,
        authority_scope_schema_id,
        authority_scope_digest,
        revoked_by,
    ):
        self._transactions.require_writable(self._connection)
        key = ScopedPermissionGrant(
            caller_plugin_id,
            capability_name,
            risk_class,
            authority_scope_schema_id,
            authority_scope_digest,
        )
        if revoked_by is not None and (
            not isinstance(revoked_by, str) or not revoked_by or revoked_by != revoked_by.strip()
        ):
            raise ScopedPermissionValidationError("revoked_by must not be empty or padded.")
        with prompt_history_command(self, preserved=True, prompt_unchanged=("catalog",)):
            self._rows.revoke(key, revoked_by=revoked_by)
            return self._required(key)

    def get(
        self,
        *,
        caller_plugin_id,
        capability_name,
        risk_class,
        authority_scope_schema_id,
        authority_scope_digest,
    ):
        key = ScopedPermissionGrant(
            caller_plugin_id,
            capability_name,
            risk_class,
            authority_scope_schema_id,
            authority_scope_digest,
        )
        stored = self._rows.get(key)
        return None if stored is None else _record_from_row(stored)

    def _required(self, key):
        record = self.get(**asdict(key))
        if record is None:
            raise ScopedPermissionValidationError("scoped permission grant was not persisted.")
        return record


def _record_from_row(row):
    fields = (
        "caller_plugin_id",
        "capability_name",
        "risk_class",
        "authority_scope_schema_id",
        "authority_scope_digest",
        "granted_by",
        "granted_at",
        "status",
        "revoked_by",
        "revoked_at",
    )
    return ScopedPermissionGrantRecord(
        **{name: row[name] for name in fields}, authority_scope=decode(row["authority_scope_json"])
    )


def _require_canonical_record(record, row):
    if row["source"] != SCOPED_PERMISSION_EVENT_SOURCE:
        raise ValueError
    expected = {
        "caller_plugin_id": record.caller_plugin_id,
        "capability_name": record.capability_name,
        "risk_class": record.risk_class.value,
        "authority_scope_schema_id": record.authority_scope_schema_id,
        "authority_scope_digest": record.authority_scope_digest,
        "authority_scope": record.authority_scope,
    }
    status = (
        ScopedPermissionGrantStatus.ACTIVE
        if row["event_type"] == SCOPED_PERMISSION_GRANTED_EVENT_TYPE
        else ScopedPermissionGrantStatus.REVOKED
    )
    if decode(row["payload_json"]) != expected or record.status is not status:
        raise ValueError


_TYPES = (SCOPED_PERMISSION_GRANTED_EVENT_TYPE, SCOPED_PERMISSION_REVOKED_EVENT_TYPE)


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
    "coordinate_key",
    "caller_key",
    "capability_key",
    "scope_key",
)


def current_grant_query_parts(grant, *, known_head=None):
    """Exact canonical grant payload, suppressed only by same-snapshot heads."""
    if type(grant) is not ScopedPermissionGrant:
        raise ValueError("Scoped permission selector is invalid.")
    if known_head is not None and (
        type(known_head) is not tuple
        or len(known_head) != 2
        or any(type(value) is not int or value < -1 for value in known_head)
    ):
        raise ValueError("Retained scoped permission revisions are invalid.")
    parameters = (
        {}
        if known_head is None
        else dict(retention_known_grant=known_head[0], retention_known_invalid=known_head[1])
    )
    cold = (
        "NOT EXISTS (SELECT 1 FROM retention_grant_head h CROSS JOIN retention_invalid_head i "
        "WHERE h.revision=%(retention_known_grant)s AND i.revision=%(retention_known_invalid)s)"
        if known_head is not None
        else None
    )
    ctes, keys, columns, joins = [], [], [], []
    parameters.update(
        {
            "operation_grant_" + name: (
                grant.risk_class.value if name == "risk_class" else getattr(grant, name)
            )
            for name in GRANT_KEY
        }
    )
    parameters.update(
        operation_granted=SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
        operation_revoked=SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
        operation_projection_key=coordinate_key(
            parameters["operation_grant_" + name] for name in GRANT_KEY
        ),
    )
    event_query = (
        "SELECT sequence,event_type,source,payload_json FROM events "
        "WHERE event_type IN (%(operation_granted)s,%(operation_revoked)s) AND "
        + _event_coordinate_match(GRANT_KEY, prefix="operation_grant_")
        + " AND "
        + " AND ".join(
            "CONVERT(varbinary(max),"
            + _field(name)
            + ")=CONVERT(varbinary(max),%(operation_grant_"
            + name
            + ")s)"
            for name in GRANT_KEY
        )
        + " ORDER BY sequence DESC"
    )
    if cold:
        # A detached CTE can sort/decode canonical events before a late head
        # filter discards them. Correlate the bounded payload lookup with the
        # semantic key: no grant key exists when its exact heads are unchanged.
        event_join = (
            "OUTER APPLY ("
            + event_query.replace("SELECT ", "SELECT TOP (1) ", 1).replace(
                "WHERE ", "WHERE k.record_role='operation_grant' AND " + cold + " AND ", 1
            )
            + ") operation_grant_event"
        )
        keys.append("SELECT 'operation_grant','1',NULL WHERE " + cold)
    else:
        ctes.append(
            "operation_grant_event AS (" + event_query + " OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY)"
        )
        keys.append("SELECT 'operation_grant','1',NULL")
        event_join = "LEFT JOIN operation_grant_event ON k.record_role='operation_grant'"
    columns.extend(
        "operation_grant." + name + " AS operation_grant_" + name for name in GRANT_COLUMNS
    )
    columns.extend(
        "operation_grant_event." + name + " AS operation_grant_" + name
        for name in ("sequence", "event_type", "source", "payload_json")
    )
    joins.extend(
        (
            "LEFT JOIN scoped_permission_grants operation_grant ON k.record_role='operation_grant' "
            "AND operation_grant.coordinate_key=%(operation_projection_key)s"
            + (" AND " + cold if cold else ""),
            event_join,
        )
    )
    return ctes, keys, columns, joins, parameters


def decode_current_grant_records(records, grant):
    """Validate detached exact projection and canonical occurrence together."""
    if type(grant) is not ScopedPermissionGrant or len(records) != 1:
        raise ValueError("Scoped permission facts are missing or ambiguous.")
    row = records[0]
    if row["record_role"] != "operation_grant" or row["record_key"] != "1":
        raise ValueError("Scoped permission facts have an unexpected selector.")
    names = (*GRANT_COLUMNS, "sequence", "event_type", "source", "payload_json")
    stored = {name: row["operation_grant_" + name] for name in names}
    if stored["caller_plugin_id"] is None and stored["sequence"] is None:
        return None, None
    if stored["caller_plugin_id"] is None or stored["sequence"] is None:
        raise ValueError("Scoped permission canonical evidence is incomplete.")
    PermissionRows(None, None, scoped=True).validate(stored, asdict(grant))
    record = _record_from_row(stored)
    _require_canonical_record(record, stored)
    if (
        any(getattr(record, name) != getattr(grant, name) for name in GRANT_KEY)
        or type(stored["sequence"]) is not int
        or stored["sequence"] <= 0
    ):
        raise ValueError("Scoped permission evidence belongs to another exact key.")
    return record, stored["sequence"]


_PROJECTED_GET = SQLServerScopedPermissionGrantStore.get
_PROJECTED_DECODER = _record_from_row
_PROJECTED_SELECTOR = ScopedPermissionGrant
_PROJECTED_ROW_READERS = (("get", PermissionRows.get), ("validate", PermissionRows.validate))
_PROJECTED_ROW_HELPERS = tuple(
    (name, PermissionRows.get.__globals__[name]) for name in ("row", "coordinate_key")
)

_CURRENT_SET_READERS = tuple(
    (method, getattr(SQLServerScopedPermissionGrantStore, method))
    for method in (
        "get_current_with_event_revision",
        "_read_current_grant",
    )
)
_SET_ROWS_VALIDATE = PermissionRows.validate
