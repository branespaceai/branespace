"""Native transactional projection and runtime privilege proof on disposable PostgreSQL."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.relevance.performance.message_cardinality import verify_native_projection
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class PostgreSQLMessageCardinalityTests(PostgreSQLRestoreFixture):
    def insert_message(self, connection):
        event = connection.execute("SELECT MAX(sequence) AS sequence FROM events").fetchone()[
            "sequence"
        ]
        connection.execute(
            "INSERT INTO conversation_relevance_messages(message_id,conversation_id,turn_id,"
            "content_object_id,role,eligible,source_event_sequence,changed_event_sequence) "
            "VALUES(%s,%s,%s,%s,'user',TRUE,%s,%s)",
            (*(str(uuid4()) for _ in range(4)), event, event),
        ).close()

    def counter(self, connection):
        return connection.execute(
            "SELECT eligible_count,projection_revision FROM conversation_relevance_state"
        ).fetchone()

    def test_two_committed_writers_preserve_old_snapshot_and_exact_final_count(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        ready = Barrier(2)

        def write():
            with open_connection(self.runtime) as connection, connection.transaction():
                ready.wait(timeout=5)
                self.insert_message(connection)

        with open_connection(self.runtime) as observer:
            observer.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY").close()
            before = self.counter(observer)
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(write) for _ in range(2)]
                for future in futures:
                    future.result(timeout=10)
            self.assertEqual(self.counter(observer), before)
            observer.rollback()
            after = self.counter(observer)
            self.assertEqual(after["eligible_count"], before["eligible_count"] + 2)
            self.assertEqual(after["projection_revision"], before["projection_revision"] + 2)
            self.assertEqual(
                observer.execute(
                    "SELECT COUNT(*) AS eligible_count FROM conversation_relevance_messages WHERE eligible=TRUE"
                ).fetchone()["eligible_count"],
                after["eligible_count"],
            )

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_TEST_POSTGRES_CONTAINER"), "owned native utilities required"
    )
    def test_native_archive_replacement_retains_counter_and_restores_trigger_authority(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from branespace.data_layer.postgresql.runtime.privileges import require_runtime_privileges
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )

        with open_connection(self.runtime) as connection, connection.transaction():
            for _ in range(3):
                self.insert_message(connection)
            before = self.counter(connection)
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = directory / "counter.dump"
        tools = DockerPostgreSQLTools(self.operator)
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, tools, self.operator, path)
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with open_connection(self.runtime) as connection, connection.transaction():
            self.insert_message(connection)
            self.assertEqual(
                self.counter(connection)["eligible_count"], before["eligible_count"] + 1
            )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
            self.assertEqual(self.counter(connection), before)
            with connection.transaction():
                self.insert_message(connection)
            self.assertEqual(
                self.counter(connection),
                {
                    "eligible_count": before["eligible_count"] + 1,
                    "projection_revision": before["projection_revision"] + 1,
                },
            )

    def test_native_projection_and_effective_privilege_drift(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.runtime.privileges import require_runtime_privileges

        verify_native_projection(
            self,
            dialect="postgresql",
            runtime=lambda: open_connection(self.runtime),
            operator=lambda: open_connection(self.operator),
        )
        cases = (
            (sql.SQL("EXECUTE ON FUNCTION maintain_message_source_state()"), sql.SQL("PUBLIC")),
            (
                sql.SQL("EXECUTE ON FUNCTION maintain_message_source_state()"),
                sql.Identifier(self.role),
            ),
            (
                sql.SQL("UPDATE(eligible_count) ON conversation_relevance_state"),
                sql.Identifier(self.role),
            ),
        )
        for privilege, grantee in cases:
            with open_connection(self.operator) as connection:
                connection.execute(sql.SQL("GRANT {} TO {}").format(privilege, grantee)).close()
            try:
                with (
                    open_connection(self.runtime) as connection,
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    require_runtime_privileges(connection, self.runtime)
            finally:
                with open_connection(self.operator) as connection:
                    connection.execute(
                        sql.SQL("REVOKE {} FROM {}").format(privilege, grantee)
                    ).close()
            with open_connection(self.runtime) as connection:
                require_runtime_privileges(connection, self.runtime)
                # Revoking caller EXECUTE does not block the owner-installed trigger.
                connection.execute("BEGIN").close()
                connection.execute(
                    "UPDATE conversation_relevance_messages SET eligible=eligible"
                ).close()
                connection.rollback()

    def test_prior_schema_rows_are_backfilled_before_first_runtime_read(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )

        previous = replace(self.operator, namespace="counter_previous_" + uuid4().hex)
        all_migrations = load_migrations()
        index = next(
            i for i, item in enumerate(all_migrations) if item.name == "message_source_state"
        )
        migrations = all_migrations[: index + 1]
        with open_connection(previous, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(previous.namespace))
            ).close()
        try:
            with open_connection(previous) as connection:
                # These are the initializer-owned headers required by the prior
                # migration chain; no current schema or receipt is rewritten.
                connection.execute(
                    "CREATE TABLE core_schema_migrations(version TEXT PRIMARY KEY,"
                    "name TEXT NOT NULL,checksum TEXT NOT NULL)"
                ).close()
                connection.execute(
                    "CREATE TABLE core_storage_identity(singleton INTEGER PRIMARY KEY,history_id TEXT NOT NULL)"
                ).close()
                connection.execute(
                    "INSERT INTO core_storage_identity VALUES(1,%s)", (str(uuid4()),)
                ).close()
                run_forward_migrations(connection, migrations=migrations[:-1])
                event = connection.execute(
                    "INSERT INTO events(id,event_type,source,payload_json) "
                    "VALUES(%s,'fixture.counter','fixture','{}') RETURNING sequence",
                    (str(uuid4()),),
                ).fetchone()["sequence"]
                for eligible in (True, False, True):
                    connection.execute(
                        "INSERT INTO conversation_relevance_messages(message_id,conversation_id,"
                        "turn_id,content_object_id,role,eligible,source_event_sequence,"
                        "changed_event_sequence) VALUES(%s,%s,%s,%s,'user',%s,%s,%s)",
                        (*(str(uuid4()) for _ in range(4)), eligible, event, event),
                    ).close()
                self.assertEqual(run_forward_migrations(connection, migrations=migrations), 1)
                self.assertEqual(
                    connection.execute(
                        "SELECT eligible_count,projection_revision FROM conversation_relevance_state"
                    ).fetchone(),
                    {"eligible_count": 2, "projection_revision": 0},
                )
        finally:
            with open_connection(previous, namespace_required=False) as connection:
                connection.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(previous.namespace))
                ).close()


class PostgreSQLSessionTitlePageTests(PostgreSQLRestoreFixture):
    def test_first_submission_page_preserves_native_content_and_bounds(self):
        from tests.support.agents.runs.session_service import verify_native_session_title_page

        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        verify_native_session_title_page(self, self.provider(history), home)
