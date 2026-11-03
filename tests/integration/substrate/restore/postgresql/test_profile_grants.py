"""Committed PostgreSQL grant generations under native maintenance custody."""

from unittest.mock import patch

from psycopg import sql

from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.runtime import privileges
from branespace.data_layer.postgresql.runtime.namespace import _PROTECTED_TABLES
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class PostgreSQLProfileGrantTests(PostgreSQLRestoreFixture):
    def head(self):
        with open_connection(self.operator, readonly=True) as connection:
            return connection.execute("SELECT * FROM core_schema_current").fetchone()

    def provision(self):
        with (
            open_connection(self.operator) as connection,
            self.namespace._lock(connection, "barrier"),
        ):
            privileges.grant_runtime_access(
                connection, self.runtime, protected_tables=_PROTECTED_TABLES
            )

    def test_profile_is_nonready_before_dispatch_and_published_after_runtime_verification(self):
        before = self.head()
        dispatch = privileges._grant_runtime_access
        observed = []

        def grants(*args, **kwargs):
            observed.append(self.head())
            return dispatch(*args, **kwargs)

        with patch.object(privileges, "_grant_runtime_access", side_effect=grants):
            self.provision()
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0]["complete"], 0)
        self.assertGreater(observed[0]["revision"], before["revision"])
        after = self.head()
        self.assertEqual(after["complete"], 1)
        self.assertGreater(after["revision"], observed[0]["revision"])
        self.assertEqual(after["source_event_id"], before["source_event_id"])

    def test_failed_grant_dispatch_retains_nonready_until_explicit_verified_repair(self):
        with (
            patch.object(privileges, "_grant_runtime_access", side_effect=OSError("fixture")),
            self.assertRaises(OSError),
        ):
            self.provision()
        failed = self.head()
        self.assertEqual(failed["complete"], 0)
        self.provision()
        self.assertEqual(self.head()["complete"], 1)
        self.assertGreater(self.head()["revision"], failed["revision"])

    def test_excess_runtime_authority_cannot_publish_ready_generation(self):
        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("GRANT CREATE ON SCHEMA {} TO {}").format(
                    sql.Identifier(self.runtime.namespace), sql.Identifier(self.runtime.user)
                )
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.provision()
        self.assertEqual(self.head()["complete"], 0)
        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("REVOKE CREATE ON SCHEMA {} FROM {}").format(
                    sql.Identifier(self.runtime.namespace), sql.Identifier(self.runtime.user)
                )
            )
        self.provision()
        self.assertEqual(self.head()["complete"], 1)

    def test_active_caller_transaction_is_not_committed_or_invalidated(self):
        before = self.head()
        with open_connection(self.operator) as connection, connection.transaction():
            with self.assertRaisesRegex(CoreStorageUnavailable, "idle maintenance"):
                privileges.grant_runtime_access(connection, self.runtime)
            self.assertEqual(self.head(), before)
            self.assertEqual(connection.execute("SELECT 1 AS alive").fetchone()["alive"], 1)
