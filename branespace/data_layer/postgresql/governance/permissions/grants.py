"""Native PostgreSQL capability-grant projections, mutated by the kernel owner."""

from dataclasses import asdict

from branespace.data_layer.postgresql.governance.composition.reads import UTC_NOW
from branespace.data_layer.postgresql.governance.permissions.reads import (
    get_current_grant,
    list_current_grants,
    read_audit_after,
)
from branespace.kernel.domain.governance.permissions import (
    PermissionGrant,
    PermissionGrantRecord,
    PermissionGrantStatus,
    PermissionValidationError,
    require_non_empty,
)


class PostgreSQLPermissionGrantStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    def grant(self, *, caller_plugin_id, capability_name, risk_class, granted_by):
        self._transactions.require_writable(self._connection)
        key = PermissionGrant(caller_plugin_id, capability_name, risk_class)
        if granted_by is not None:
            require_non_empty("granted_by", granted_by)
        self._connection.execute(
            f"""INSERT INTO permission_grants
                (caller_plugin_id, capability_name, risk_class, granted_by)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (caller_plugin_id, capability_name, risk_class) DO UPDATE SET
                    granted_by = excluded.granted_by,
                    granted_at = CASE WHEN {UTC_NOW} = permission_grants.granted_at
                        THEN to_char(permission_grants.granted_at::timestamptz AT TIME ZONE 'UTC'
                            + interval '1 millisecond', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')
                        ELSE {UTC_NOW} END,
                    status = 'active', revoked_by = NULL, revoked_at = NULL
                WHERE permission_grants.status = 'revoked'""",
            (key.caller_plugin_id, key.capability_name, key.risk_class.value, granted_by),
        )
        return self._required(key)

    def revoke(self, *, caller_plugin_id, capability_name, risk_class, revoked_by):
        self._transactions.require_writable(self._connection)
        key = PermissionGrant(caller_plugin_id, capability_name, risk_class)
        if revoked_by is not None:
            require_non_empty("revoked_by", revoked_by)
        self._connection.execute(
            f"""UPDATE permission_grants SET status = 'revoked', revoked_by = %s,
                revoked_at = {UTC_NOW}
                WHERE caller_plugin_id = %s AND capability_name = %s AND risk_class = %s
                    AND status = 'active'""",
            (revoked_by, key.caller_plugin_id, key.capability_name, key.risk_class.value),
        )
        return self._required(key)

    def get(self, *, caller_plugin_id, capability_name, risk_class):
        return get_current_grant(
            self,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
        )

    def _get_projection(self, *, caller_plugin_id, capability_name, risk_class):
        key = PermissionGrant(caller_plugin_id, capability_name, risk_class)
        row = self._connection.execute(
            """SELECT * FROM permission_grants
                WHERE caller_plugin_id = %s AND capability_name = %s AND risk_class = %s""",
            (key.caller_plugin_id, key.capability_name, key.risk_class.value),
        ).fetchone()
        return None if row is None else PermissionGrantRecord(**row)

    def list_grants(self):
        return list_current_grants(self)

    def list_active_grants(self):
        return list_current_grants(self, status=PermissionGrantStatus.ACTIVE)

    def list_filtered_grants(
        self, *, caller_plugin_id=None, capability_name=None, status=None, limit=100
    ):
        if limit is None:
            raise ValueError("limit must be an integer between 1 and 100.")
        return list_current_grants(
            self,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            status=status,
            limit=limit,
        )

    def read_audit_after(self, *, after_sequence, limit):
        return read_audit_after(self, after_sequence=after_sequence, limit=limit)

    def _required(self, key):
        record = self._get_projection(**asdict(key))
        if record is None:
            raise PermissionValidationError("permission grant was not persisted.")
        return record
