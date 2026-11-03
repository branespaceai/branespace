"""Native settings heads cover every source writer and survive archive replacement."""

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from uuid import uuid4

from branespace.kernel.domain.extensions.plugin_settings import PLUGIN_SETTINGS_DOCUMENT_KEY
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

_SOURCE_MATCH = "scope_type=%s AND scope_id=%s AND key=%s"
_HEAD_MATCH = "scope_type=%s AND scope_id=%s AND setting_key=%s"


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class PostgreSQLSettingsFactTests(PostgreSQLRestoreFixture):
    def setUp(self):
        import psycopg
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.runtime.privileges import require_runtime_privileges

        self.driver, self.sql = psycopg, sql
        self.open_connection = open_connection
        self.require_runtime_privileges = require_runtime_privileges
        super().setUp()

    def key(self, *, scope="plugin", setting=PLUGIN_SETTINGS_DOCUMENT_KEY):
        return scope, "fixture.settings.p" + uuid4().hex, setting

    def value(self, ordinal=1):
        return json.dumps(
            {
                "revision": str(uuid4()),
                "plugin_version": "1.0.0",
                "manifest_digest": "sha256:" + "a" * 64,
                "settings": {"ordinal": ordinal},
            }
        )

    def insert(self, connection, key, *, value=None):
        connection.execute(
            "INSERT INTO settings(scope_type,scope_id,key,value_json) VALUES(%s,%s,%s,%s)",
            (*key, self.value() if value is None else value),
        ).close()

    def revision(self, connection, key):
        rows = connection.execute(
            "SELECT revision FROM settings_fact_state WHERE " + _HEAD_MATCH, key
        ).fetchall()
        self.assertLessEqual(len(rows), 1)
        return None if not rows else rows[0]["revision"]

    def source(self, connection, key):
        return connection.execute(
            "SELECT value_json FROM settings WHERE " + _SOURCE_MATCH, key
        ).fetchone()

    def test_exact_coordinates_absence_tombstones_relocation_and_malformed_payload(self):
        first, other = self.key(), self.key()
        generic = self.key(scope="fixture", setting="unrelated.document")
        with self.open_connection(self.runtime) as connection:
            self.assertIsNone(self.revision(connection, first))
            self.assertIsNone(self.source(connection, first))
            self.insert(connection, first)
            initial = self.revision(connection, first)
            self.assertEqual(initial, 1)
            self.insert(connection, generic, value="{}")
            self.assertEqual(self.revision(connection, first), initial)
            self.assertEqual(self.revision(connection, generic), 1)
            connection.execute(
                "UPDATE settings SET scope_id=%s WHERE " + _SOURCE_MATCH,
                (other[1], *first),
            ).close()
            self.assertEqual(self.revision(connection, first), initial + 1)
            self.assertEqual(self.revision(connection, other), 1)
            self.assertIsNone(self.source(connection, first))
            connection.execute(
                "UPDATE settings SET value_json='{}' WHERE " + _SOURCE_MATCH, other
            ).close()
            self.assertEqual(self.revision(connection, other), 2)
        # The all-writer head records malformed source content; the existing
        # typed decoder must still reject it, rather than return retained absence.
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            with self.assertRaises(ValueError):
                session.settings.get(plugin_id=other[1])
            self.assertIsNone(session.settings.get(plugin_id=first[1]))
        with self.open_connection(self.runtime) as connection:
            connection.execute("DELETE FROM settings WHERE " + _SOURCE_MATCH, other).close()
            tombstone = self.revision(connection, other)
            self.assertEqual(tombstone, 3)
            self.assertIsNone(self.source(connection, other))
            self.insert(connection, other)
            self.assertEqual(self.revision(connection, other), tombstone + 1)
            self.assertEqual(self.revision(connection, first), initial + 1)

    def test_missing_required_head_and_overflow_reject_source_mutation_without_repair(self):
        missing, overflow = self.key(), self.key()
        with self.open_connection(self.runtime) as connection:
            self.insert(connection, missing)
            self.insert(connection, overflow)
            before = {key: self.source(connection, key) for key in (missing, overflow)}
        with self.open_connection(self.operator) as connection:
            connection.execute(
                "DELETE FROM settings_fact_state WHERE " + _HEAD_MATCH, missing
            ).close()
            connection.execute(
                "UPDATE settings_fact_state SET revision=9223372036854775807 WHERE " + _HEAD_MATCH,
                overflow,
            ).close()
        with self.open_connection(self.runtime) as connection:
            for key in (missing, overflow):
                operations = (
                    ("UPDATE settings SET value_json='{}' WHERE " + _SOURCE_MATCH, key),
                    ("DELETE FROM settings WHERE " + _SOURCE_MATCH, key),
                    (
                        "INSERT INTO settings(scope_type,scope_id,key,value_json) "
                        "VALUES(%s,%s,%s,'{}') ON CONFLICT(scope_type,scope_id,key) "
                        "DO UPDATE SET value_json=excluded.value_json",
                        key,
                    ),
                )
                for query, parameters in operations:
                    with (
                        self.subTest(key=key, operation=query.split()[0]),
                        self.assertRaises(self.driver.Error),
                        connection.transaction(),
                    ):
                        connection.execute(query, parameters).close()
                    self.assertEqual(self.source(connection, key), before[key])
            self.assertIsNone(self.revision(connection, missing))
            self.assertEqual(self.revision(connection, overflow), 2**63 - 1)
            fresh = self.key()
            self.insert(connection, fresh)
            self.assertEqual(self.revision(connection, fresh), 1)

    def test_runtime_head_writes_and_widened_routine_or_column_grants_are_rejected(self):
        key = self.key()
        with self.open_connection(self.runtime) as connection:
            self.insert(connection, key)
            before = self.revision(connection, key)
            operations = (
                "UPDATE settings_fact_state SET revision=revision+1",
                "DELETE FROM settings_fact_state",
                "INSERT INTO settings_fact_state VALUES('fixture','forbidden','key',1)",
                "TRUNCATE settings_fact_state",
                "SELECT maintain_settings_fact_revision()",
            )
            for query in operations:
                with (
                    self.subTest(query=query),
                    self.assertRaises(self.driver.Error),
                    connection.transaction(),
                ):
                    connection.execute(query).close()
            self.assertEqual(self.revision(connection, key), before)
            self.assertFalse(
                connection.execute(
                    "SELECT has_function_privilege(current_user,"
                    "'maintain_settings_fact_revision()','EXECUTE') AS allowed"
                ).fetchone()["allowed"]
            )
        grants = (
            ("EXECUTE ON FUNCTION maintain_settings_fact_revision()", self.sql.SQL("PUBLIC")),
            (
                "EXECUTE ON FUNCTION maintain_settings_fact_revision()",
                self.sql.Identifier(self.role),
            ),
            ("UPDATE(revision) ON settings_fact_state", self.sql.Identifier(self.role)),
            ("INSERT(revision) ON settings_fact_state", self.sql.Identifier(self.role)),
        )
        for privilege, grantee in grants:
            with self.subTest(privilege=privilege, grantee=str(grantee)):
                with self.open_connection(self.operator) as connection:
                    connection.execute(
                        self.sql.SQL("GRANT {} TO {}").format(self.sql.SQL(privilege), grantee)
                    ).close()
                try:
                    with (
                        self.open_connection(self.runtime) as connection,
                        self.assertRaises(CoreStorageUnavailable),
                    ):
                        self.require_runtime_privileges(connection, self.runtime)
                finally:
                    with self.open_connection(self.operator) as connection:
                        connection.execute(
                            self.sql.SQL("REVOKE {} FROM {}").format(
                                self.sql.SQL(privilege), grantee
                            )
                        ).close()
                with self.open_connection(self.runtime) as connection:
                    self.require_runtime_privileges(connection, self.runtime)
                    before = self.revision(connection, key)
                    connection.execute(
                        "UPDATE settings SET value_json=value_json WHERE " + _SOURCE_MATCH, key
                    ).close()
                    self.assertEqual(self.revision(connection, key), before + 1)

    def test_savepoint_full_rollback_old_snapshot_and_two_committed_writers(self):
        key = self.key()
        update = "UPDATE settings SET value_json=value_json WHERE " + _SOURCE_MATCH
        with self.open_connection(self.runtime) as connection:
            self.insert(connection, key)
            before = self.revision(connection, key)
            connection.execute("BEGIN").close()
            connection.execute(update, key).close()
            connection.execute("SAVEPOINT settings_fact").close()
            connection.execute(update, key).close()
            connection.execute("ROLLBACK TO SAVEPOINT settings_fact").close()
            self.assertEqual(self.revision(connection, key), before + 1)
            connection.rollback()
            self.assertEqual(self.revision(connection, key), before)
        ready = Barrier(2)

        def write():
            with self.open_connection(self.runtime) as connection, connection.transaction():
                ready.wait(timeout=5)
                connection.execute(update, key).close()

        with self.open_connection(self.runtime) as observer:
            observer.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY").close()
            before = self.revision(observer, key)
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(write) for _ in range(2)]
                for future in futures:
                    future.result(timeout=10)
            self.assertEqual(self.revision(observer, key), before)
            observer.rollback()
            self.assertEqual(self.revision(observer, key), before + 2)

    def test_prior_0023_schema_backfills_every_physical_coordinate(self):
        from branespace.data_layer.postgresql.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )

        previous = replace(self.operator, namespace="settings_previous_" + uuid4().hex)
        migrations = load_migrations()
        index = next(i for i, item in enumerate(migrations) if item.name == "settings_fact_state")
        self.assertEqual(migrations[index - 1].version, "0023")
        selected = migrations[: index + 1]
        keys = (self.key(), self.key(scope="fixture", setting="malformed.document"))
        with self.open_connection(previous, namespace_required=False) as connection:
            connection.execute(
                self.sql.SQL("CREATE SCHEMA {}").format(self.sql.Identifier(previous.namespace))
            ).close()
        try:
            with self.open_connection(previous) as connection:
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
                run_forward_migrations(connection, migrations=selected[:-1])
                for key in keys:
                    self.insert(connection, key, value="{}")
                before = [self.source(connection, key) for key in keys]
                self.assertEqual(run_forward_migrations(connection, migrations=selected), 1)
                self.assertEqual([self.revision(connection, key) for key in keys], [0, 0])
                self.assertEqual([self.source(connection, key) for key in keys], before)
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) AS total FROM settings_fact_state"
                    ).fetchone()["total"],
                    len(keys),
                )
                connection.execute("DELETE FROM settings WHERE " + _SOURCE_MATCH, keys[0]).close()
                self.assertEqual(self.revision(connection, keys[0]), 1)
        finally:
            with self.open_connection(previous, namespace_required=False) as connection:
                connection.execute(
                    self.sql.SQL("DROP SCHEMA {} CASCADE").format(
                        self.sql.Identifier(previous.namespace)
                    )
                ).close()

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_TEST_POSTGRES_CONTAINER"), "owned native utilities required"
    )
    def test_native_archive_replacement_preserves_heads_tombstones_and_trigger_authority(self):
        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )

        live, tombstone = self.key(), self.key()
        keys = live, tombstone
        with self.open_connection(self.runtime) as connection:
            for key in keys:
                self.insert(connection, key)
            connection.execute("DELETE FROM settings WHERE " + _SOURCE_MATCH, tombstone).close()
            before = [
                (self.revision(connection, key), self.source(connection, key)) for key in keys
            ]
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "settings.dump"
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
        with self.open_connection(self.runtime) as connection:
            connection.execute(
                "UPDATE settings SET value_json='{}' WHERE " + _SOURCE_MATCH, live
            ).close()
            self.insert(connection, tombstone)
            self.assertNotEqual(
                [(self.revision(connection, key), self.source(connection, key)) for key in keys],
                before,
            )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with self.open_connection(self.runtime) as connection:
            self.require_runtime_privileges(connection, self.runtime)
            self.assertEqual(
                [(self.revision(connection, key), self.source(connection, key)) for key in keys],
                before,
            )
            with self.assertRaises(self.driver.Error), connection.transaction():
                connection.execute("UPDATE settings_fact_state SET revision=0").close()
            connection.execute(
                "UPDATE settings SET value_json=value_json WHERE " + _SOURCE_MATCH, live
            ).close()
            self.insert(connection, tombstone)
            self.assertEqual(self.revision(connection, live), before[0][0] + 1)
            self.assertEqual(self.revision(connection, tombstone), before[1][0] + 1)

    def test_native_preparation_payload_batch_preserves_bounded_filtering(self):
        from tests.unit.substrate.storage.resources.test_preparation_reader import (
            verify_native_preparation_batch,
        )

        verify_native_preparation_batch(self, self.provider())
