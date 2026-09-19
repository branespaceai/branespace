from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.governance.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from tests.support.substrate.command_idempotency import (
    EXPIRES_AT,
    NOW,
    table_columns,
)


class CommandIdempotencySchemaMigrationTests(unittest.TestCase):
    def test_profile_namespace_migration_backfills_legacy_rows_as_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "branespace.sqlite3"
            migrations = load_migrations()
            profile_namespace_migration_index = next(
                index for index, migration in enumerate(migrations) if migration.version == "0010"
            )

            scope = CommandIdempotencyScope(
                command_name="kernel.agent_runs.invoke",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope="app_home:/tmp/branespace",
            )
            legacy_digest = command_idempotency_request_digest(
                scope=scope,
                payload={"value": 1},
            )
            with closing(connect_database(db_path)) as connection:
                run_migrations(
                    connection,
                    migrations[:profile_namespace_migration_index],
                )
                self.assertNotIn("profile_namespace", table_columns(connection))
                connection.execute(
                    """
                    INSERT INTO command_idempotency (
                        command_name,
                        command_origin,
                        authority_scope,
                        idempotency_key,
                        request_digest,
                        state,
                        created_at,
                        updated_at,
                        expires_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        scope.command_name,
                        scope.command_origin,
                        scope.authority_scope,
                        "request-1",
                        legacy_digest,
                        CommandIdempotencyRecordState.IN_PROGRESS.value,
                        NOW,
                        NOW,
                        EXPIRES_AT,
                    ),
                )

                run_migrations(connection, migrations)

                raw_row = connection.execute(
                    """
                    SELECT profile_namespace, request_digest
                    FROM command_idempotency
                    """
                ).fetchone()
                record = SQLiteCommandIdempotencyRegistry(connection).get(
                    scope=scope,
                    idempotency_key="request-1",
                )

        self.assertIsNotNone(raw_row)
        assert raw_row is not None
        self.assertEqual(raw_row["profile_namespace"], "")
        self.assertEqual(raw_row["request_digest"], legacy_digest)
        self.assertIsNotNone(record)
        assert record is not None
        self.assertIsNone(record.scope.profile_namespace)
        self.assertEqual(record.request_digest, legacy_digest)


if __name__ == "__main__":
    unittest.main()
