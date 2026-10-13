from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    decode_json,
    encode_canonical_json,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.governance.permissions import (
    PermissionValidationError,
    RiskClass,
    validate_risk_class,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
    scoped_authority_scope_digest,
    validate_scope_digest,
    validate_scoped_grant_status,
)
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError

SCOPED_PERMISSION_GRANTS_TABLE = "scoped_permission_grants"


SCOPED_PERMISSION_GRANT_READ_FAILED_REASON = "scoped permission grant registry could not be read."
SCOPED_PERMISSION_GRANT_INVALID_REASON = "scoped permission grant registry contains invalid data."


class SQLiteScopedPermissionGrantStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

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
        """Select bounded candidates and reconcile their facts in one query."""
        try:
            _require_non_empty("caller_plugin_id", caller_plugin_id)
            _require_non_empty("capability_name", capability_name)
            if authority_scope_schema_id is not None:
                _require_non_empty("authority_scope_schema_id", authority_scope_schema_id)
            risk = validate_risk_class(risk_class)
            state = validate_scoped_grant_status(status)
            if type(limit) is not int or limit < 1:
                raise ValueError
            with (
                nullcontext()
                if self._connection.in_transaction
                else sqlite_read_snapshot(self._connection)
            ):
                rows = self._connection.execute(
                    """
                    WITH candidates AS MATERIALIZED (
                        SELECT * FROM scoped_permission_grants
                        WHERE caller_plugin_id = ? AND capability_name = ?
                          AND risk_class = ? AND status = ?
                          AND (? IS NULL OR authority_scope_schema_id = ?)
                        ORDER BY authority_scope_schema_id, authority_scope_digest LIMIT ?
                    )
                    SELECT g.*, e.sequence, e.event_type, e.source, e.payload_json
                    FROM candidates AS g LEFT JOIN events AS e ON e.sequence = (
                        SELECT sequence FROM events
                        WHERE event_type IN (?, ?)
                          AND json_extract(payload_json, '$.caller_plugin_id') = g.caller_plugin_id
                          AND json_extract(payload_json, '$.capability_name') = g.capability_name
                          AND json_extract(payload_json, '$.risk_class') = g.risk_class
                          AND json_extract(payload_json, '$.authority_scope_schema_id') = g.authority_scope_schema_id
                          AND json_extract(payload_json, '$.authority_scope_digest') = g.authority_scope_digest
                        ORDER BY sequence DESC LIMIT 1
                    )
                    ORDER BY g.authority_scope_schema_id, g.authority_scope_digest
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
                records = tuple(record_from_row(row) for row in rows)
                for record, row in zip(records, rows, strict=True):
                    _require_canonical_record(record, row)
                return records
        except ValueError, TypeError, KeyError, OverflowError, sqlite3.Error:
            raise ScopedPermissionGrantReadError(SCOPED_PERMISSION_GRANT_INVALID_REASON) from None

    def get_current_with_event_revision(
        self,
        *,
        caller_plugin_id,
        capability_name,
        risk_class,
        authority_scope_schema_id,
        authority_scope_digest,
    ) -> tuple[ScopedPermissionGrantRecord | None, int | None]:
        """Require projection and latest canonical fact to agree in one snapshot.

        The event sequence also distinguishes revoke/regrant cycles with equal
        timestamps. This read establishes no authority beyond that exact key.
        """
        grant = ScopedPermissionGrant(
            caller_plugin_id,
            capability_name,
            risk_class,
            authority_scope_schema_id,
            authority_scope_digest,
        )
        owns_snapshot = not self._connection.in_transaction
        try:
            if owns_snapshot:
                self._connection.execute("BEGIN")
            record = self.get(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
            )
            row = self._connection.execute(
                """
                SELECT sequence, event_type, source, payload_json FROM events
                WHERE event_type IN (?, ?)
                    AND json_extract(payload_json, '$.caller_plugin_id') = ?
                    AND json_extract(payload_json, '$.capability_name') = ?
                    AND json_extract(payload_json, '$.risk_class') = ?
                    AND json_extract(payload_json, '$.authority_scope_schema_id') = ?
                    AND json_extract(payload_json, '$.authority_scope_digest') = ?
                ORDER BY sequence DESC LIMIT 1
                """,
                (
                    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
                    grant.caller_plugin_id,
                    grant.capability_name,
                    grant.risk_class.value,
                    grant.authority_scope_schema_id,
                    grant.authority_scope_digest,
                ),
            ).fetchone()
            if row is None and record is None:
                return None, None
            if row is None or record is None:
                raise ValueError
            _require_canonical_record(record, row)
            return record, row["sequence"]
        except ValueError, TypeError, KeyError, sqlite3.Error:
            raise ScopedPermissionGrantReadError(SCOPED_PERMISSION_GRANT_INVALID_REASON) from None
        finally:
            if owns_snapshot and self._connection.in_transaction:
                self._connection.execute("ROLLBACK")

    def grant(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope: Mapping[str, Any],
        authority_scope_digest: str,
        granted_by: str | None,
    ) -> ScopedPermissionGrantRecord:
        grant = ScopedPermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            authority_scope_schema_id=authority_scope_schema_id,
            authority_scope_digest=authority_scope_digest,
        )
        if authority_scope_digest != scoped_authority_scope_digest(authority_scope):
            raise ScopedPermissionValidationError(
                "authority_scope_digest does not match authority_scope."
            )
        if granted_by is not None:
            _require_non_empty("granted_by", granted_by)
        authority_scope_json = encode_canonical_json(authority_scope)

        self._connection.execute(
            """
            INSERT INTO scoped_permission_grants (
                caller_plugin_id,
                capability_name,
                risk_class,
                authority_scope_schema_id,
                authority_scope_json,
                authority_scope_digest,
                granted_by,
                status,
                revoked_by,
                revoked_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'active', NULL, NULL)
            ON CONFLICT(
                caller_plugin_id,
                capability_name,
                risk_class,
                authority_scope_schema_id,
                authority_scope_digest
            )
            DO UPDATE SET
                authority_scope_json = excluded.authority_scope_json,
                granted_by = excluded.granted_by,
                granted_at = CASE
                    WHEN strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                        = scoped_permission_grants.granted_at
                    THEN strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '+0.001 seconds')
                    ELSE strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                END,
                status = 'active',
                revoked_by = NULL,
                revoked_at = NULL
            WHERE scoped_permission_grants.status = 'revoked'
            """,
            (
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
                grant.authority_scope_schema_id,
                authority_scope_json,
                grant.authority_scope_digest,
                granted_by,
            ),
        )
        record = self.get(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            authority_scope_schema_id=grant.authority_scope_schema_id,
            authority_scope_digest=grant.authority_scope_digest,
        )
        if record is None:
            raise ScopedPermissionValidationError(
                f"scoped permission grant was not persisted: {grant.caller_plugin_id} "
                f"{grant.capability_name} {grant.risk_class.value} "
                f"{grant.authority_scope_schema_id} {grant.authority_scope_digest}."
            )
        return record

    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope_digest: str,
        revoked_by: str | None,
    ) -> ScopedPermissionGrantRecord:
        grant = ScopedPermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            authority_scope_schema_id=authority_scope_schema_id,
            authority_scope_digest=authority_scope_digest,
        )
        if revoked_by is not None:
            _require_non_empty("revoked_by", revoked_by)
        self._connection.execute(
            """
            UPDATE scoped_permission_grants
            SET
                status = 'revoked',
                revoked_by = ?,
                revoked_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE caller_plugin_id = ?
                AND capability_name = ?
                AND risk_class = ?
                AND authority_scope_schema_id = ?
                AND authority_scope_digest = ?
                AND status = 'active'
            """,
            (
                revoked_by,
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
                grant.authority_scope_schema_id,
                grant.authority_scope_digest,
            ),
        )
        record = self.get(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            authority_scope_schema_id=grant.authority_scope_schema_id,
            authority_scope_digest=grant.authority_scope_digest,
        )
        if record is None:
            raise ScopedPermissionValidationError(
                f"scoped permission grant was not revoked: {grant.caller_plugin_id} "
                f"{grant.capability_name} {grant.risk_class.value} "
                f"{grant.authority_scope_schema_id} {grant.authority_scope_digest}."
            )
        return record

    def get(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope_digest: str,
    ) -> ScopedPermissionGrantRecord | None:
        grant = ScopedPermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            authority_scope_schema_id=authority_scope_schema_id,
            authority_scope_digest=authority_scope_digest,
        )
        row = self._connection.execute(
            """
            SELECT
                caller_plugin_id,
                capability_name,
                risk_class,
                authority_scope_schema_id,
                authority_scope_json,
                authority_scope_digest,
                granted_by,
                granted_at,
                status,
                revoked_by,
                revoked_at
            FROM scoped_permission_grants
            WHERE caller_plugin_id = ?
                AND capability_name = ?
                AND risk_class = ?
                AND authority_scope_schema_id = ?
                AND authority_scope_digest = ?
            """,
            (
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
                grant.authority_scope_schema_id,
                grant.authority_scope_digest,
            ),
        ).fetchone()
        return None if row is None else record_from_row(row)

    def list_grants(self) -> tuple[ScopedPermissionGrantRecord, ...]:
        rows = self._connection.execute(
            """
            SELECT
                caller_plugin_id,
                capability_name,
                risk_class,
                authority_scope_schema_id,
                authority_scope_json,
                authority_scope_digest,
                granted_by,
                granted_at,
                status,
                revoked_by,
                revoked_at
            FROM scoped_permission_grants
            ORDER BY
                caller_plugin_id,
                capability_name,
                risk_class,
                authority_scope_schema_id,
                authority_scope_digest
            """
        ).fetchall()
        return tuple(record_from_row(row) for row in rows)

    def list_active_grants(self) -> tuple[ScopedPermissionGrantRecord, ...]:
        rows = self._connection.execute(
            """
            SELECT
                caller_plugin_id,
                capability_name,
                risk_class,
                authority_scope_schema_id,
                authority_scope_json,
                authority_scope_digest,
                granted_by,
                granted_at,
                status,
                revoked_by,
                revoked_at
            FROM scoped_permission_grants
            WHERE status = 'active'
            ORDER BY
                caller_plugin_id,
                capability_name,
                risk_class,
                authority_scope_schema_id,
                authority_scope_digest
            """
        ).fetchall()
        return tuple(record_from_row(row) for row in rows)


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
    expected_status = (
        ScopedPermissionGrantStatus.ACTIVE
        if row["event_type"] == SCOPED_PERMISSION_GRANTED_EVENT_TYPE
        else ScopedPermissionGrantStatus.REVOKED
    )
    if decode_json(row["payload_json"]) != expected or record.status is not expected_status:
        raise ValueError


def read_scoped_permission_grants(
    database_path: Path,
    *,
    caller_plugin_id: str | None = None,
    capability_name: str | None = None,
    risk_class: RiskClass | None = None,
    authority_scope_schema_id: str | None = None,
    authority_scope_digest: str | None = None,
    status: ScopedPermissionGrantStatus | None = None,
    limit: int | None = None,
) -> tuple[ScopedPermissionGrantRecord, ...]:
    try:
        normalized_caller_plugin_id = validate_optional_filter(
            "caller_plugin_id",
            caller_plugin_id,
        )
        normalized_capability_name = validate_optional_filter(
            "capability_name",
            capability_name,
        )
        normalized_risk_class = validate_optional_risk_class(risk_class)
        normalized_authority_scope_schema_id = validate_optional_filter(
            "authority_scope_schema_id",
            authority_scope_schema_id,
        )
        normalized_authority_scope_digest = validate_optional_scope_digest(
            authority_scope_digest,
        )
        normalized_status = validate_optional_status(status)
        normalized_limit = validate_optional_limit(limit)
        connection = connect_readonly_database(database_path)
        try:
            return query_scoped_permission_grants(
                connection,
                caller_plugin_id=normalized_caller_plugin_id,
                capability_name=normalized_capability_name,
                risk_class=normalized_risk_class,
                authority_scope_schema_id=normalized_authority_scope_schema_id,
                authority_scope_digest=normalized_authority_scope_digest,
                status=normalized_status,
                limit=normalized_limit,
            )
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise ScopedPermissionGrantReadError(SCOPED_PERMISSION_GRANT_READ_FAILED_REASON) from exc
    except (JsonCodecError, ScopedPermissionValidationError) as exc:
        raise ScopedPermissionGrantReadError(SCOPED_PERMISSION_GRANT_INVALID_REASON) from exc


def read_scoped_permission_grant_snapshot(
    database_path: Path,
    *,
    grants: Sequence[ScopedPermissionGrant],
) -> tuple[ScopedPermissionGrantRecord | None, ...]:
    """Read exact scoped grants from one SQLite snapshot in input order."""

    try:
        connection = connect_readonly_database(database_path)
        try:
            connection.execute("BEGIN")
            store = SQLiteScopedPermissionGrantStore(connection)
            records = tuple(
                store.get(
                    caller_plugin_id=grant.caller_plugin_id,
                    capability_name=grant.capability_name,
                    risk_class=grant.risk_class,
                    authority_scope_schema_id=grant.authority_scope_schema_id,
                    authority_scope_digest=grant.authority_scope_digest,
                )
                for grant in grants
            )
            connection.execute("ROLLBACK")
            return records
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise ScopedPermissionGrantReadError(SCOPED_PERMISSION_GRANT_READ_FAILED_REASON) from exc
    except (JsonCodecError, PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise ScopedPermissionGrantReadError(SCOPED_PERMISSION_GRANT_INVALID_REASON) from exc


def query_scoped_permission_grants(
    connection: sqlite3.Connection,
    *,
    caller_plugin_id: str | None,
    capability_name: str | None,
    risk_class: RiskClass | None,
    authority_scope_schema_id: str | None,
    authority_scope_digest: str | None,
    status: ScopedPermissionGrantStatus | None,
    limit: int | None,
) -> tuple[ScopedPermissionGrantRecord, ...]:
    clauses: list[str] = []
    parameters: list[str | int] = []
    if caller_plugin_id is not None:
        clauses.append("caller_plugin_id = ?")
        parameters.append(caller_plugin_id)
    if capability_name is not None:
        clauses.append("capability_name = ?")
        parameters.append(capability_name)
    if risk_class is not None:
        clauses.append("risk_class = ?")
        parameters.append(risk_class.value)
    if authority_scope_schema_id is not None:
        clauses.append("authority_scope_schema_id = ?")
        parameters.append(authority_scope_schema_id)
    if authority_scope_digest is not None:
        clauses.append("authority_scope_digest = ?")
        parameters.append(authority_scope_digest)
    if status is not None:
        clauses.append("status = ?")
        parameters.append(status.value)

    statement = """
        SELECT
            caller_plugin_id,
            capability_name,
            risk_class,
            authority_scope_schema_id,
            authority_scope_json,
            authority_scope_digest,
            granted_by,
            granted_at,
            status,
            revoked_by,
            revoked_at
        FROM scoped_permission_grants
    """
    if clauses:
        statement += " WHERE " + " AND ".join(clauses)
    statement += """
        ORDER BY
            caller_plugin_id,
            capability_name,
            risk_class,
            authority_scope_schema_id,
            authority_scope_digest
    """
    if limit is not None:
        statement += " LIMIT ?"
        parameters.append(limit)

    rows = connection.execute(statement, tuple(parameters)).fetchall()
    return tuple(record_from_row(row) for row in rows)


def record_from_row(row: sqlite3.Row) -> ScopedPermissionGrantRecord:
    return ScopedPermissionGrantRecord(
        caller_plugin_id=row["caller_plugin_id"],
        capability_name=row["capability_name"],
        risk_class=row["risk_class"],
        authority_scope_schema_id=row["authority_scope_schema_id"],
        authority_scope=decode_json(row["authority_scope_json"]),
        authority_scope_digest=row["authority_scope_digest"],
        granted_by=row["granted_by"],
        granted_at=row["granted_at"],
        status=row["status"],
        revoked_by=row["revoked_by"],
        revoked_at=row["revoked_at"],
    )


def validate_optional_filter(field_name: str, value: str | None) -> str | None:
    if value is None:
        return None
    _require_non_empty(field_name, value)
    return value


def validate_optional_limit(value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ScopedPermissionValidationError("limit must be an integer.")
    if value < 1:
        raise ScopedPermissionValidationError("limit must be positive.")
    return value


def validate_optional_risk_class(value: RiskClass | None) -> RiskClass | None:
    if value is None:
        return None
    try:
        return validate_risk_class(value)
    except PermissionValidationError as exc:
        raise ScopedPermissionValidationError(str(exc)) from exc


def validate_optional_scope_digest(value: str | None) -> str | None:
    if value is None:
        return None
    return validate_scope_digest(value)


def validate_optional_status(
    value: ScopedPermissionGrantStatus | None,
) -> ScopedPermissionGrantStatus | None:
    if value is None:
        return None
    return validate_scoped_grant_status(value)


def _require_non_empty(field_name: str, value: str) -> None:
    if not isinstance(value, str):
        raise ScopedPermissionValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise ScopedPermissionValidationError(f"{field_name} must not be empty or padded.")
