"""Scoped grant projections and their exact canonical authority revision."""

from dataclasses import asdict

import psycopg

from branespace.data_layer.postgresql.governance.composition.reads import (
    UTC_NOW,
    authority_snapshot,
    decode,
    encode,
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

_KEY_PREDICATE = """caller_plugin_id = %s AND capability_name = %s AND risk_class = %s
    AND authority_scope_schema_id = %s AND authority_scope_digest = %s"""


class PostgreSQLScopedPermissionGrantStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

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
        """One bounded relational read, including each latest canonical fact."""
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
                rows = self._connection.execute(
                    """
                    WITH candidates AS MATERIALIZED (
                        SELECT * FROM scoped_permission_grants
                        WHERE caller_plugin_id COLLATE "C" = %s
                          AND capability_name COLLATE "C" = %s
                          AND risk_class = %s AND status = %s
                          AND (%s::text IS NULL OR authority_scope_schema_id COLLATE "C" = %s)
                        ORDER BY authority_scope_schema_id COLLATE "C", authority_scope_digest COLLATE "C"
                        LIMIT %s
                    )
                    SELECT g.*, e.sequence, e.event_type, e.source, e.payload_json
                    FROM candidates AS g LEFT JOIN LATERAL (
                        SELECT sequence, event_type, source, payload_json FROM events
                        WHERE event_type IN (%s, %s)
                          AND (payload_json::jsonb->>'caller_plugin_id') COLLATE "C" = g.caller_plugin_id
                          AND (payload_json::jsonb->>'capability_name') COLLATE "C" = g.capability_name
                          AND (payload_json::jsonb->>'risk_class') COLLATE "C" = g.risk_class
                          AND (payload_json::jsonb->>'authority_scope_schema_id') COLLATE "C"
                              = g.authority_scope_schema_id
                          AND (payload_json::jsonb->>'authority_scope_digest') COLLATE "C" = g.authority_scope_digest
                        ORDER BY sequence DESC LIMIT 1
                    ) AS e ON TRUE
                    ORDER BY g.authority_scope_schema_id COLLATE "C", g.authority_scope_digest COLLATE "C"
                    """,
                    (
                        caller_plugin_id,
                        capability_name,
                        risk.value,
                        state.value,
                        authority_scope_schema_id,
                        authority_scope_schema_id,
                        limit,
                        SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                        SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
                    ),
                ).fetchall()
                records = tuple(_record_from_row(row) for row in rows)
                for record, row in zip(records, rows, strict=True):
                    _require_canonical_record(record, row)
                return records
        except ValueError, TypeError, KeyError, OverflowError, psycopg.Error:
            raise ScopedPermissionGrantReadError(
                "scoped permission grant registry contains invalid data."
            ) from None

    def get_current_with_event_revision(self, **key_fields):
        key = ScopedPermissionGrant(**key_fields)
        try:
            with authority_snapshot(self._connection, self._transactions):
                record = self.get(**asdict(key))
                row = self._connection.execute(
                    """SELECT sequence, event_type, source, payload_json FROM events
                    WHERE event_type IN (%s, %s)
                      AND (payload_json::jsonb->>'caller_plugin_id') COLLATE "C" = %s
                      AND (payload_json::jsonb->>'capability_name') COLLATE "C" = %s
                      AND (payload_json::jsonb->>'risk_class') COLLATE "C" = %s
                      AND (payload_json::jsonb->>'authority_scope_schema_id') COLLATE "C" = %s
                      AND (payload_json::jsonb->>'authority_scope_digest') COLLATE "C" = %s
                    ORDER BY sequence DESC LIMIT 1""",
                    (
                        SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                        SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
                        *_parameters(key),
                    ),
                ).fetchone()
                if row is None and record is None:
                    return None, None
                if row is None or record is None:
                    raise ValueError
                _require_canonical_record(record, row)
                return record, row["sequence"]
        except ValueError, TypeError, KeyError, psycopg.Error:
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
        self._connection.execute(
            f"""INSERT INTO scoped_permission_grants
                (caller_plugin_id, capability_name, risk_class, authority_scope_schema_id,
                 authority_scope_digest, authority_scope_json, granted_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (caller_plugin_id, capability_name, risk_class,
                    authority_scope_schema_id, authority_scope_digest) DO UPDATE SET
                    authority_scope_json = excluded.authority_scope_json,
                    granted_by = excluded.granted_by,
                    granted_at = CASE WHEN {UTC_NOW} = scoped_permission_grants.granted_at
                        THEN to_char(scoped_permission_grants.granted_at::timestamptz
                            AT TIME ZONE 'UTC' + interval '1 millisecond',
                            'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"') ELSE {UTC_NOW} END,
                    status = 'active', revoked_by = NULL, revoked_at = NULL
                WHERE scoped_permission_grants.status = 'revoked'""",
            (*_parameters(key), encode(record.authority_scope), record.granted_by),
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
        self._connection.execute(
            f"""UPDATE scoped_permission_grants SET status = 'revoked', revoked_by = %s,
                revoked_at = {UTC_NOW} WHERE {_KEY_PREDICATE} AND status = 'active'""",
            (revoked_by, *_parameters(key)),
        )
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
        row = self._connection.execute(
            f"SELECT * FROM scoped_permission_grants WHERE {_KEY_PREDICATE}", _parameters(key)
        ).fetchone()
        if row is None:
            return None
        return _record_from_row(row)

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


def _parameters(key):
    return (
        key.caller_plugin_id,
        key.capability_name,
        key.risk_class.value,
        key.authority_scope_schema_id,
        key.authority_scope_digest,
    )
