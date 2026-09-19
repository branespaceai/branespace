from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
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


class ScopedPermissionGrantSQLiteTests(unittest.TestCase):
    def test_scoped_grant_round_trip_and_revoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteScopedPermissionGrantStore(connection)
                granted = store.grant(
                    caller_plugin_id="core.chat",
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id="model.infer.authority_scope.v1",
                    authority_scope=SCOPE,
                    authority_scope_digest=DIGEST,
                    granted_by="user",
                )
                revoked = store.revoke(
                    caller_plugin_id="core.chat",
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id="model.infer.authority_scope.v1",
                    authority_scope_digest=DIGEST,
                    revoked_by="user",
                )
                retained = store.list_grants()
                active = store.list_active_grants()

        self.assertEqual(granted.authority_scope_digest, DIGEST)
        self.assertIs(revoked.status, ScopedPermissionGrantStatus.REVOKED)
        self.assertEqual(len(retained), 1)
        self.assertEqual(active, ())

    def test_read_scoped_grants_filters_by_scope_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteScopedPermissionGrantStore(connection).grant(
                    caller_plugin_id="core.chat",
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id="model.infer.authority_scope.v1",
                    authority_scope=SCOPE,
                    authority_scope_digest=DIGEST,
                    granted_by="user",
                )

            records = read_scoped_permission_grants(
                database_path(app_home),
                caller_plugin_id="core.chat",
                capability_name="model.infer",
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope_digest=DIGEST,
                status=ScopedPermissionGrantStatus.ACTIVE,
            )

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].caller_plugin_id, "core.chat")

    def test_exact_grant_snapshot_preserves_input_order_and_missing_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteScopedPermissionGrantStore(connection).grant(
                    caller_plugin_id="core.chat",
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id="model.infer.authority_scope.v1",
                    authority_scope=SCOPE,
                    authority_scope_digest=DIGEST,
                    granted_by="user",
                )

            records = read_scoped_permission_grant_snapshot(
                database_path(app_home),
                grants=(
                    ScopedPermissionGrant(
                        caller_plugin_id="core.chat",
                        capability_name="model.infer",
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id="model.infer.authority_scope.v1",
                        authority_scope_digest=DIGEST,
                    ),
                    ScopedPermissionGrant(
                        caller_plugin_id="core.missing",
                        capability_name="model.infer",
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id="model.infer.authority_scope.v1",
                        authority_scope_digest=DIGEST,
                    ),
                ),
            )

        self.assertIsNotNone(records[0])
        self.assertIsNone(records[1])

    def test_scoped_grant_schema_rejects_invalid_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with (
                closing(connect_database(database_path(app_home))) as connection,
                self.assertRaises(sqlite3.IntegrityError),
            ):
                connection.execute(
                    """
                    INSERT INTO scoped_permission_grants (
                        caller_plugin_id,
                        capability_name,
                        risk_class,
                        authority_scope_schema_id,
                        authority_scope_json,
                        authority_scope_digest,
                        granted_by,
                        status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "core.chat",
                        "model.infer",
                        "high",
                        "model.infer.authority_scope.v1",
                        "{}",
                        "sha256:" + "g" * 64,
                        "user",
                        "active",
                    ),
                )

    def test_scoped_grant_schema_rejects_non_object_scope_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with (
                closing(connect_database(database_path(app_home))) as connection,
                self.assertRaises(sqlite3.IntegrityError),
            ):
                connection.execute(
                    """
                    INSERT INTO scoped_permission_grants (
                        caller_plugin_id,
                        capability_name,
                        risk_class,
                        authority_scope_schema_id,
                        authority_scope_json,
                        authority_scope_digest,
                        granted_by,
                        status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "core.chat",
                        "model.infer",
                        "high",
                        "model.infer.authority_scope.v1",
                        "[]",
                        DIGEST,
                        "user",
                        "active",
                    ),
                )


if __name__ == "__main__":
    unittest.main()
