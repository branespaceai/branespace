"""Native SQLServer capability-grant projections, mutated by the kernel owner."""

from dataclasses import asdict

from branespace.data_layer.sqlserver.governance.permissions.projection import FIELDS, PermissionRows
from branespace.data_layer.sqlserver.governance.permissions.reads import (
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


class SQLServerPermissionGrantStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = (connection, transactions)
        self._rows = PermissionRows(connection, transactions)

    def grant(self, *, caller_plugin_id, capability_name, risk_class, granted_by):
        self._transactions.require_writable(self._connection)
        key = PermissionGrant(caller_plugin_id, capability_name, risk_class)
        if granted_by is not None:
            require_non_empty("granted_by", granted_by)
        self._rows.grant(key, granted_by=granted_by)
        return self._required(key)

    def revoke(self, *, caller_plugin_id, capability_name, risk_class, revoked_by):
        self._transactions.require_writable(self._connection)
        key = PermissionGrant(caller_plugin_id, capability_name, risk_class)
        if revoked_by is not None:
            require_non_empty("revoked_by", revoked_by)
        self._rows.revoke(key, revoked_by=revoked_by)
        return self._required(key)

    def get(self, *, caller_plugin_id, capability_name, risk_class):
        return get_current_grant(
            self,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
        )

    def _get_projection(self, *, caller_plugin_id, capability_name, risk_class):
        stored = self._rows.get(PermissionGrant(caller_plugin_id, capability_name, risk_class))
        return (
            None
            if stored is None
            else PermissionGrantRecord(**{name: stored[name] for name in FIELDS})
        )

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
