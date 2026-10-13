"""Scoped grant projections and their exact canonical authority revision."""

from dataclasses import asdict

import pyodbc

from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot, decode, encode
from branespace.data_layer.sqlserver.database.statements import ordered_text_keys
from branespace.data_layer.sqlserver.governance.permissions.projection import (
    SCOPED_KEYS,
    PermissionRows,
    coordinate_key,
)
from branespace.data_layer.sqlserver.governance.permissions.queries import latest_fact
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

    def get_current_with_event_revision(self, **key_fields):
        key = ScopedPermissionGrant(**key_fields)
        try:
            with authority_snapshot(self._connection, self._transactions):
                record = self.get(**asdict(key))
                fact = latest_fact(self._connection, asdict(key), _TYPES)
                if fact is None and record is None:
                    return (None, None)
                if fact is None or record is None:
                    raise ValueError
                _require_canonical_record(record, fact)
                return (record, fact["sequence"])
        except ValueError, TypeError, KeyError, pyodbc.Error:
            raise ScopedPermissionGrantReadError(
                "scoped permission grant registry contains invalid data."
            ) from None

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
        self._rows.grant(
            key, granted_by=record.granted_by, authority_scope_json=encode(record.authority_scope)
        )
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
