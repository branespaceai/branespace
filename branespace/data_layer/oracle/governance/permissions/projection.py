"""Exact full-text permission coordinates with bounded native lookup indexes."""

import hashlib
from dataclasses import asdict
from datetime import datetime, timedelta

from branespace.data_layer.oracle.database.records import project
from branespace.data_layer.oracle.database.snapshots import encode
from branespace.data_layer.oracle.database.statements import row

KEYS = ("caller_plugin_id", "capability_name", "risk_class")
SCOPED_KEYS = (*KEYS, "authority_scope_schema_id", "authority_scope_digest")
FIELDS = (*KEYS, "granted_by", "granted_at", "status", "revoked_by", "revoked_at")
UTC_NOW = "TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.FF3\"Z\"')"


def coordinate_key(values):
    return hashlib.sha256(encode(list(values)).encode("utf-8")).digest()


class PermissionRows:
    def __init__(self, connection, transactions, *, scoped=False):
        self.connection, self.transactions = connection, transactions
        self.table = "scoped_permission_grants" if scoped else "permission_grants"
        self.keys = SCOPED_KEYS if scoped else KEYS

    def get(self, key):
        coordinate = asdict(key)
        stored = row(
            self.connection,
            f"SELECT * FROM {self.table} WHERE coordinate_key=:key",
            {"key": coordinate_key(coordinate.values())},
        )
        if stored is not None:
            self.validate(stored, coordinate)
        return stored

    def validate(self, stored, coordinate=None):
        actual = {name: stored[name] for name in self.keys}
        if coordinate is not None and actual != coordinate:
            raise ValueError("permission coordinate index is inconsistent.")
        indexes = {
            "coordinate_key": coordinate_key(actual.values()),
            "caller_key": coordinate_key((stored["caller_plugin_id"],)),
            "capability_key": coordinate_key((stored["capability_name"],)),
            "scope_key": coordinate_key(stored[name] for name in KEYS),
        }
        if any(stored[name] != value for name, value in indexes.items()):
            raise ValueError("permission lookup index is inconsistent.")

    def grant(self, key, *, granted_by, authority_scope_json=None):
        self.transactions.require_writable(self.connection)
        current = self.get(key)
        if current is not None and current["status"] == "active":
            return
        now = row(self.connection, f"SELECT {UTC_NOW} AS now FROM dual")["now"]
        if current is not None and current["granted_at"] == now:
            now = (
                (datetime.fromisoformat(now) + timedelta(milliseconds=1))
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z")
            )
        values = asdict(key) | {
            "granted_by": granted_by,
            "granted_at": now,
            "status": "active",
            "revoked_by": None,
            "revoked_at": None,
        }
        if authority_scope_json is not None:
            values["authority_scope_json"] = authority_scope_json
        self._write(key, values)

    def revoke(self, key, *, revoked_by):
        self.transactions.require_writable(self.connection)
        current = self.get(key)
        if current is None or current["status"] != "active":
            return
        current.update(
            status="revoked",
            revoked_by=revoked_by,
            revoked_at=row(self.connection, f"SELECT {UTC_NOW} AS now FROM dual")["now"],
        )
        self._write(key, current)

    def _write(self, key, values):
        values = values | {
            "coordinate_key": coordinate_key(asdict(key).values()),
            "caller_key": coordinate_key((key.caller_plugin_id,)),
            "capability_key": coordinate_key((key.capability_name,)),
            "scope_key": coordinate_key(
                (key.caller_plugin_id, key.capability_name, key.risk_class.value)
            ),
        }
        project(self.connection, self.transactions, self.table, values, keys=("coordinate_key",))
