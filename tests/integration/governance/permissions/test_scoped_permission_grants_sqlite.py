from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    initialize_database,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
    read_scoped_permission_grant_snapshot,
    read_scoped_permission_grants,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
    scoped_authority_scope_digest,
)

SCOPE = {"schema_version": 1, "provider": {"provider_id": "provider.default"}}
DIGEST = scoped_authority_scope_digest(SCOPE)
GRANT_KEY = dict(
    caller_plugin_id="core.chat",
    capability_name="model.infer",
    risk_class=RiskClass.HIGH,
    authority_scope_schema_id="model.infer.authority_scope.v1",
    authority_scope_digest=DIGEST,
)


class ScopedPermissionGrantSQLiteTests(unittest.TestCase):
    def setUp(self) -> None:
        tmpdir = self.enterContext(tempfile.TemporaryDirectory())
        self.path = initialize_database(ensure_home(Path(tmpdir) / ".branespace"))

    def _grant(self) -> None:
        with closing(connect_database(self.path)) as connection:
            store = SQLiteScopedPermissionGrantStore(connection)
            store.grant(**GRANT_KEY, authority_scope=SCOPE, granted_by="user")

    def test_scoped_grant_round_trip_and_revoke(self) -> None:
        with closing(connect_database(self.path)) as connection:
            store = SQLiteScopedPermissionGrantStore(connection)
            granted = store.grant(**GRANT_KEY, authority_scope=SCOPE, granted_by="user")
            revoked = store.revoke(**GRANT_KEY, revoked_by="user")
            retained = store.list_grants()
            active = store.list_active_grants()

        self.assertEqual(granted.authority_scope_digest, DIGEST)
        self.assertIs(revoked.status, ScopedPermissionGrantStatus.REVOKED)
        self.assertEqual(len(retained), 1)
        self.assertEqual(active, ())

    def test_read_scoped_grants_filters_by_scope_digest(self) -> None:
        self._grant()
        records = read_scoped_permission_grants(
            self.path,
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope_digest=DIGEST,
            status=ScopedPermissionGrantStatus.ACTIVE,
        )

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].caller_plugin_id, "core.chat")

    def test_exact_grant_snapshot_preserves_input_order_and_missing_entries(self) -> None:
        self._grant()
        records = read_scoped_permission_grant_snapshot(
            self.path,
            grants=(
                ScopedPermissionGrant(**GRANT_KEY),
                ScopedPermissionGrant(**dict(GRANT_KEY, caller_plugin_id="core.missing")),
            ),
        )

        self.assertIsNotNone(records[0])
        self.assertIsNone(records[1])

    def _assert_invalid_scope(self, scope_json: str, digest: str) -> None:
        with (
            closing(connect_database(self.path)) as connection,
            self.assertRaises(sqlite3.IntegrityError),
        ):
            connection.execute(
                """
                INSERT INTO scoped_permission_grants (
                    caller_plugin_id, capability_name, risk_class, authority_scope_schema_id,
                    authority_scope_json, authority_scope_digest, granted_by, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "core.chat",
                    "model.infer",
                    "high",
                    "model.infer.authority_scope.v1",
                    scope_json,
                    digest,
                    "user",
                    "active",
                ),
            )

    def test_scoped_grant_schema_rejects_invalid_direct_writes(self) -> None:
        self._assert_invalid_scope("{}", "sha256:" + "g" * 64)

    def test_scoped_grant_schema_rejects_non_object_scope_json(self) -> None:
        self._assert_invalid_scope("[]", DIGEST)


if __name__ == "__main__":
    unittest.main()
