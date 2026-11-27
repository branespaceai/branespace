"""Native all-writer dependency heads, protections and rollback evidence."""

import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from threading import Barrier
from uuid import uuid4

from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.data_layer.postgresql.governance.permissions.fact_revisions import (
    _COORDINATE,
    fact_revision_query_parts,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

_KEYS = (
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "authority_scope_schema_id",
    "authority_scope_digest",
)
_MATCH = " AND ".join(name + "=%s" for name in _KEYS)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class PostgreSQLFactRevisionTests(PostgreSQLRestoreFixture):
    def setUp(self):
        import psycopg
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.runtime.privileges import require_runtime_privileges

        self.driver, self.sql = psycopg, sql
        self.open_connection = open_connection
        self.require_runtime_privileges = require_runtime_privileges
        super().setUp()

    def key(self, name=None):
        return ScopedPermissionGrant(
            name or "fixture." + uuid4().hex,
            "fixture.effect",
            "low",
            "fixture.scope.v1",
            "sha256:" + "a" * 64,
        )

    def test_committed_clock_covers_fixed_tables_cross_process_projection_and_rollback(self):
        import subprocess
        import sys

        from branespace.data_layer.postgresql.transactions.change_tracking import (
            CLOCK_TABLE,
            decode_revision,
            revision_query_parts,
        )

        query, parameters = statement(
            (revision_query_parts(),), dialect="postgresql", maximum_rows=1
        )

        def revision(connection):
            return decode_revision(connection.execute(query, parameters).fetchall())

        with (
            self.open_connection(self.operator) as writer,
            self.open_connection(self.runtime) as reader,
        ):
            missing = writer.execute(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname=current_schema() AND c.relkind='r' "
                "AND c.relname NOT IN (%s,'managed_namespace_history','managed_migration_steps') "
                "AND NOT EXISTS(SELECT 1 FROM pg_trigger t WHERE t.tgrelid=c.oid "
                "AND t.tgname='core_storage_changed' AND NOT t.tgisinternal)",
                (CLOCK_TABLE,),
            ).fetchall()
            self.assertEqual(missing, [])
            before = revision(reader)
            with writer.transaction():
                writer.execute("SAVEPOINT fixture_clock")
                writer.execute(
                    "UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'"
                )
                self.assertGreater(revision(writer), before)
                self.assertEqual(revision(reader), before)
                writer.execute("ROLLBACK TO fixture_clock")
                self.assertEqual(revision(writer), before)
            self.assertEqual(revision(reader), before)
            writer.execute(
                "INSERT INTO native_stat_metrics VALUES('fixture.clock','Clock','items','integer')"
            )
            self.assertGreater(revision(reader), before)
            before = revision(reader)
            writer.execute("DELETE FROM native_stat_metrics WHERE metric_id='fixture.clock'")
            self.assertGreater(revision(reader), before)
            before = revision(reader)
            code = (
                "import os,sys; from pathlib import Path; import psycopg; from psycopg import sql; "
                "s=dict(line.split('=',1) for line in "
                "Path(os.environ['BRANESPACE_TEST_POSTGRES_ENV']).read_text().splitlines() if '=' in line); "
                "c=psycopg.connect(host='127.0.0.1',port=int(os.environ['BRANESPACE_TEST_POSTGRES_PORT']),"
                "dbname=s['POSTGRES_DB'],user=s['POSTGRES_USER'],password=s['POSTGRES_PASSWORD'],autocommit=True); "
                "c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(sys.argv[1]))); "
                "c.execute(\"UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'\"); c.close()"
            )
            subprocess.run(
                [sys.executable, "-c", code, self.operator.namespace], check=True, timeout=10
            )
            self.assertGreater(revision(reader), before)

    def test_committed_clock_tampering_missing_row_and_overflow_fail_closed(self):
        from branespace.data_layer.postgresql.transactions.change_tracking import (
            CLOCK_TABLE,
            MAX_REVISION,
        )

        with self.open_connection(self.runtime) as runtime:
            for source in (
                f"UPDATE {CLOCK_TABLE} SET revision=0",
                f"DELETE FROM {CLOCK_TABLE}",
                f"INSERT INTO {CLOCK_TABLE} VALUES(1,0)",
            ):
                with self.assertRaises(self.driver.errors.InsufficientPrivilege):
                    runtime.execute(source)
        with self.open_connection(self.operator) as operator:
            operator.execute(f"UPDATE {CLOCK_TABLE} SET revision=%s", (MAX_REVISION,))
            with self.assertRaises(self.driver.errors.CheckViolation):
                operator.execute(
                    "UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'"
                )
            self.assertEqual(
                operator.execute(f"SELECT revision FROM {CLOCK_TABLE}").fetchone()["revision"],
                MAX_REVISION,
            )
            operator.execute(f"DELETE FROM {CLOCK_TABLE}")
            with self.assertRaises(self.driver.errors.CheckViolation):
                operator.execute(
                    "DELETE FROM native_stat_metrics WHERE metric_id='ai.tokens.input'"
                )

    def test_pre_clock_dynamic_layout_refuses_migration_without_rewriting_receipts(self):
        from branespace.data_layer.postgresql.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )

        previous = replace(self.operator, namespace="clock_previous_" + uuid4().hex)
        migrations = load_migrations()
        with self.open_connection(previous, namespace_required=False) as connection:
            connection.execute(
                self.sql.SQL("CREATE SCHEMA {}").format(self.sql.Identifier(previous.namespace))
            )
        try:
            with self.open_connection(previous) as connection:
                connection.execute(
                    "CREATE TABLE core_schema_migrations(version TEXT PRIMARY KEY,"
                    "name TEXT NOT NULL,checksum TEXT NOT NULL)"
                )
                connection.execute(
                    "CREATE TABLE core_storage_identity(singleton INTEGER PRIMARY KEY,history_id TEXT NOT NULL)"
                )
                connection.execute(
                    "INSERT INTO core_storage_identity VALUES(1,%s)", (str(uuid4()),)
                )
                run_forward_migrations(connection, migrations=migrations[:-1])
                connection.execute("CREATE TABLE bmo_fixture(canonical_receipt TEXT NOT NULL)")
                connection.execute("INSERT INTO bmo_fixture VALUES('original layout receipt')")
                before = connection.execute(
                    "SELECT * FROM core_schema_migrations ORDER BY version"
                ).fetchall()
                with self.assertRaisesRegex(
                    self.driver.errors.ObjectNotInPrerequisiteState, "fresh dynamic layouts"
                ):
                    run_forward_migrations(connection, migrations=migrations)
                self.assertEqual(
                    connection.execute("SELECT canonical_receipt FROM bmo_fixture").fetchone()[
                        "canonical_receipt"
                    ],
                    "original layout receipt",
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT * FROM core_schema_migrations ORDER BY version"
                    ).fetchall(),
                    before,
                )
                self.assertIsNone(
                    connection.execute(
                        "SELECT to_regclass('postgresql_storage_changes') AS name"
                    ).fetchone()["name"]
                )
        finally:
            with self.open_connection(previous, namespace_required=False) as connection:
                connection.execute(
                    self.sql.SQL("DROP SCHEMA {} CASCADE").format(
                        self.sql.Identifier(previous.namespace)
                    )
                )

    def values(self, key):
        return tuple(
            key.risk_class.value if name == "risk_class" else getattr(key, name) for name in _KEYS
        )

    def heads(self, connection, key=None):
        query, parameters = statement(
            (fact_revision_query_parts(identity=True, grant=key),),
            dialect="postgresql",
            maximum_rows=2,
        )
        return {row["record_role"]: row for row in connection.execute(query, parameters).fetchall()}

    def grant_revision(self, connection, key):
        row = self.heads(connection, key)["retention_grant"]
        if row["retention_grant_revision"] is not None:
            self.assertEqual(
                tuple(row["retention_grant_" + name] for name in _KEYS), self.values(key)
            )
        return row["retention_grant_revision"]

    def event(self, connection, payload, kind="kernel.permission.scoped_granted", source="fixture"):
        identifier = str(uuid4())
        connection.execute(
            "INSERT INTO events(id,event_type,source,payload_json) VALUES(%s,%s,%s,%s)",
            (identifier, kind, source, json.dumps(payload)),
        ).close()
        return identifier

    def projection(self, connection, key):
        connection.execute(
            "INSERT INTO scoped_permission_grants(" + ",".join(_KEYS) + ",authority_scope_json) "
            "VALUES(%s,%s,%s,%s,%s,'{}')",
            self.values(key),
        ).close()

    def local_identity(self):
        with self.provider().session() as session, session.transaction() as scope:
            return initialize_local_identity_in_session(session, scope=scope)

    def test_exact_grant_keys_tombstones_malformed_events_and_long_strings(self):
        first, other = self.key(), self.key()
        with self.open_connection(self.runtime) as connection:
            self.assertIsNone(self.grant_revision(connection, first))
            self.event(connection, asdict(first))
            self.assertEqual(self.grant_revision(connection, first), 1)
            self.projection(connection, first)
            self.assertEqual(self.grant_revision(connection, first), 2)
            self.event(connection, asdict(other))
            self.assertEqual(self.grant_revision(connection, first), 2)
            connection.execute(
                "UPDATE scoped_permission_grants SET granted_by='changed' WHERE " + _MATCH,
                self.values(first),
            ).close()
            self.assertEqual(self.grant_revision(connection, first), 3)
            changed = replace(first, caller_plugin_id="fixture.changed." + uuid4().hex)
            connection.execute(
                "UPDATE scoped_permission_grants SET caller_plugin_id=%s WHERE " + _MATCH,
                (changed.caller_plugin_id, *self.values(first)),
            ).close()
            self.assertEqual(self.grant_revision(connection, first), 4)
            self.assertEqual(self.grant_revision(connection, changed), 1)
            connection.execute(
                "DELETE FROM scoped_permission_grants WHERE " + _MATCH, self.values(changed)
            ).close()
            tombstone = self.grant_revision(connection, changed)
            self.projection(connection, changed)
            self.assertEqual(self.grant_revision(connection, changed), tombstone + 1)
            before = self.heads(connection, first)["retention_grant"]
            self.event(connection, asdict(first) | {"caller_plugin_id": 42})
            after = self.heads(connection, first)["retention_grant"]
            self.assertEqual(after["retention_grant_revision"], before["retention_grant_revision"])
            self.assertEqual(
                after["retention_invalid_revision"], before["retention_invalid_revision"] + 1
            )
            # Wrong-source and malformed-long canonical payloads remain admitted
            # events; full decoders, not trigger truncation, decide their meaning.
            long = self.key("fixture." + "ż" * 5000)
            self.event(connection, asdict(long), source="wrong.source")
            self.assertEqual(self.grant_revision(connection, long), 1)
            self.event(connection, asdict(long), source="another.source")
            self.assertEqual(self.grant_revision(connection, long), 2)

    def test_raw_duplicate_selectors_mark_invalid_without_collapsing_exact_keys(self):
        key = self.key()
        base = asdict(key)
        with self.open_connection(self.runtime) as connection:
            self.event(connection, base)
            revision = self.grant_revision(connection, key)

            def insert_text(text):
                connection.execute(
                    "INSERT INTO events(id,event_type,actor_id,source,payload_json) "
                    "VALUES(%s,%s,%s,%s,%s)",
                    (str(uuid4()), "kernel.permission.scoped_granted", "fixture", "fixture", text),
                ).close()

            def invalid_revision():
                return self.heads(connection, key)["retention_grant"]["retention_invalid_revision"]

            for field in _KEYS:
                for duplicate_first in (False, True):
                    with self.subTest(field=field, duplicate_first=duplicate_first):
                        original = json.dumps(base, ensure_ascii=False)
                        duplicate = json.dumps(field) + ':"fixture.ambiguous"'
                        payload = (
                            "{" + duplicate + "," + original[1:]
                            if duplicate_first
                            else original[:-1] + "," + duplicate + "}"
                        )
                        before = invalid_revision()
                        insert_text(payload)
                        self.assertEqual(invalid_revision(), before + 1)
                        self.assertEqual(self.grant_revision(connection, key), revision)

            # JSON field extraction must not unwrap an array or coerce a scalar.
            for malformed in ([base["caller_plugin_id"]], {}, None, 42, True):
                before = invalid_revision()
                insert_text(json.dumps(base | {"caller_plugin_id": malformed}))
                self.assertEqual(invalid_revision(), before + 1)
                self.assertEqual(self.grant_revision(connection, key), revision)
            with self.assertRaises(self.driver.Error):
                insert_text(json.dumps([base]))  # Existing event-object constraint.

            # Trigger coordinates deliberately admit every JSON string. Domain
            # decoders retain authority to reject empty or otherwise invalid keys.
            for field in _KEYS:
                empty = base | {field: ""}
                before = invalid_revision()
                self.event(connection, empty)
                stored = connection.execute(
                    "SELECT revision FROM scoped_grant_fact_state WHERE " + _MATCH,
                    tuple(empty[name] for name in _KEYS),
                ).fetchone()
                self.assertEqual(stored["revision"], 1)
                self.assertEqual(invalid_revision(), before)
            unicode = self.key("fixture.ż" + "🙂" * 2000)
            before = invalid_revision()
            insert_text(json.dumps(asdict(unicode), ensure_ascii=False))
            self.assertEqual(self.grant_revision(connection, unicode), 1)
            self.assertEqual(invalid_revision(), before)

    def test_identity_dependency_matrix_excludes_ordinary_position_three_edges(self):
        identity = self.local_identity()
        with self.open_connection(self.runtime) as connection:

            def revision():
                return self.heads(connection)["retention_identity"]["retention_identity_revision"]

            before = revision()
            self.event(connection, {}, kind="fixture.unrelated")
            relation = str(uuid4())
            connection.execute(
                "INSERT INTO relations(id,relation_type,source_event_id) VALUES(%s,%s,%s)",
                (relation, "kernel.identity.owns_private_space.v1", identity.source_event_id),
            ).close()
            connection.execute(
                "INSERT INTO relation_participants VALUES(%s,3,'space','brane',%s)",
                (relation, identity.private_space_id),
            ).close()
            self.assertEqual(revision(), before)
            mutations = (
                ("UPDATE local_identity_bindings SET source_event_id=source_event_id", ()),
                ("UPDATE branes SET created_at=created_at WHERE id=%s", (identity.principal_id,)),
                (
                    "UPDATE branes SET brane_type=brane_type WHERE id=%s",
                    (identity.private_space_id,),
                ),
                ("UPDATE relations SET weight=2 WHERE id=%s", (identity.ownership_relation_id,)),
                (
                    "UPDATE relation_participants SET role='changed' WHERE relation_id=%s AND position=1",
                    (identity.ownership_relation_id,),
                ),
                (
                    "UPDATE relation_participants SET position=2 WHERE relation_id=%s AND position=3",
                    (relation,),
                ),
            )
            for query, parameters in mutations:
                with self.subTest(query=query), connection.transaction():
                    connection.execute(query, parameters).close()
                    self.assertGreater(revision(), before)
                    raise self.driver.Rollback()
                self.assertEqual(revision(), before)
            # Participant-first candidate: a non-owner relation receives its
            # space edge, then changing relation type introduces a second owner.
            second = str(uuid4())
            connection.execute(
                "INSERT INTO relations(id,relation_type,source_event_id) VALUES(%s,'fixture.other',%s)",
                (second, identity.source_event_id),
            ).close()
            connection.execute(
                "INSERT INTO relation_participants VALUES(%s,2,'space','brane',%s)",
                (second, identity.private_space_id),
            ).close()
            self.assertEqual(revision(), before)
            with connection.transaction():
                connection.execute(
                    "UPDATE relations SET relation_type='kernel.identity.owns_private_space.v1' WHERE id=%s",
                    (second,),
                ).close()
                current = revision()
                self.assertGreater(current, before)
                # Deleting a candidate parent must invalidate before FK cascade
                # removes the edge needed to recognize its old meaning.
                connection.execute("DELETE FROM relations WHERE id=%s", (second,)).close()
                self.assertGreater(revision(), current)
                raise self.driver.Rollback()
            self.assertEqual(revision(), before)
            self.event(
                connection, {}, kind="kernel.identity.local_initialized.v1", source="wrong.source"
            )
            self.assertGreater(revision(), before)

    def test_native_protection_missing_head_collision_and_overflow_fail_closed(self):
        key = self.key()
        with self.open_connection(self.runtime) as connection:
            self.event(connection, asdict(key))
            self.projection(connection, key)
            for table in (
                "local_identity_fact_state",
                "scoped_grant_fact_state",
                "scoped_grant_invalid_state",
            ):
                with (
                    self.subTest(table=table),
                    self.assertRaises(self.driver.Error),
                    connection.transaction(),
                ):
                    connection.execute("UPDATE " + table + " SET revision=revision+1").close()
            for routine in (
                "maintain_identity_fact_revision",
                "maintain_scoped_grant_fact_revision",
            ):
                with (
                    self.subTest(routine=routine),
                    self.assertRaises(self.driver.Error),
                    connection.transaction(),
                ):
                    connection.execute("SELECT " + routine + "()").close()
        with self.open_connection(self.operator) as operator:
            operator.execute(
                "DELETE FROM scoped_grant_fact_state WHERE " + _MATCH, self.values(key)
            ).close()
        with self.open_connection(self.runtime) as connection:
            for operation in ("update", "event"):
                with (
                    self.subTest(operation=operation),
                    self.assertRaises(self.driver.Error),
                    connection.transaction(),
                ):
                    if operation == "update":
                        connection.execute(
                            "UPDATE scoped_permission_grants SET granted_by='lost' WHERE " + _MATCH,
                            self.values(key),
                        ).close()
                    else:
                        self.event(connection, asdict(key))
            self.assertIsNone(self.grant_revision(connection, key))
            self.assertIsNone(
                connection.execute(
                    "SELECT granted_by FROM scoped_permission_grants WHERE " + _MATCH,
                    self.values(key),
                ).fetchone()["granted_by"]
            )
        other, colliding = self.key(), self.key()
        with self.open_connection(self.runtime) as connection:
            self.event(connection, asdict(other))
        with self.open_connection(self.operator) as operator:
            params = fact_revision_query_parts(grant=colliding)[4]
            coordinate = operator.execute("SELECT " + _COORDINATE + " AS value", params).fetchone()[
                "value"
            ]
            operator.execute(
                "UPDATE scoped_grant_fact_state SET coordinate_key=%s WHERE " + _MATCH,
                (coordinate, *self.values(other)),
            ).close()
        with self.open_connection(self.runtime) as connection:
            with self.assertRaises(self.driver.Error), connection.transaction():
                self.event(connection, asdict(colliding))
            # The query returns full contradictory fields rather than hiding a
            # hash collision as an absent head; the shared decoder rejects it.
            row = self.heads(connection, colliding)["retention_grant"]
            self.assertEqual(row["retention_grant_caller_plugin_id"], other.caller_plugin_id)
        with self.open_connection(self.operator) as operator:
            operator.execute(
                "UPDATE scoped_grant_invalid_state SET revision=9223372036854775807"
            ).close()
        with (
            self.open_connection(self.runtime) as connection,
            self.assertRaises(self.driver.Error),
            connection.transaction(),
        ):
            self.event(connection, {"caller_plugin_id": 42})
        with self.open_connection(self.operator) as operator:
            operator.execute("DELETE FROM scoped_grant_invalid_state").close()
        with (
            self.open_connection(self.runtime) as connection,
            self.assertRaises(self.driver.Error),
            connection.transaction(),
        ):
            self.event(connection, asdict(self.key()))
        with self.open_connection(self.operator) as operator:
            operator.execute("DELETE FROM local_identity_fact_state").close()
        with self.open_connection(self.runtime) as connection:
            with self.assertRaises(self.driver.Error), connection.transaction():
                self.event(connection, {}, kind="kernel.identity.local_initialized.v1")
            self.assertIsNone(
                self.heads(connection)["retention_identity"]["retention_identity_revision"]
            )

    def test_savepoint_rollback_old_snapshot_and_two_independent_writers(self):
        key = self.key()
        with self.open_connection(self.runtime) as connection:
            self.event(connection, asdict(key))
            start = self.grant_revision(connection, key)
            connection.execute("BEGIN").close()
            self.event(connection, asdict(key))
            connection.execute("SAVEPOINT retained_facts").close()
            self.event(connection, asdict(key))
            connection.execute("ROLLBACK TO SAVEPOINT retained_facts").close()
            self.assertEqual(self.grant_revision(connection, key), start + 1)
            connection.rollback()
            self.assertEqual(self.grant_revision(connection, key), start)
        ready = Barrier(2)

        def write():
            with self.open_connection(self.runtime) as connection, connection.transaction():
                ready.wait(timeout=5)
                self.event(connection, asdict(key))

        with self.open_connection(self.runtime) as observer:
            observer.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY").close()
            before = self.grant_revision(observer, key)
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(write) for _ in range(2)]
                for future in futures:
                    future.result(timeout=10)
            self.assertEqual(self.grant_revision(observer, key), before)
            observer.rollback()
            self.assertEqual(self.grant_revision(observer, key), before + 2)

    def test_widened_function_and_column_grants_are_rejected(self):
        for privilege in (
            self.sql.SQL("EXECUTE ON FUNCTION maintain_identity_fact_revision()"),
            self.sql.SQL("EXECUTE ON FUNCTION maintain_scoped_grant_fact_revision()"),
            self.sql.SQL("UPDATE(revision) ON scoped_grant_fact_state"),
            self.sql.SQL("INSERT(revision) ON scoped_grant_invalid_state"),
        ):
            with self.subTest(privilege=str(privilege)):
                with self.open_connection(self.operator) as connection:
                    connection.execute(
                        self.sql.SQL("GRANT {} TO {}").format(
                            privilege, self.sql.Identifier(self.role)
                        )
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
                                privilege, self.sql.Identifier(self.role)
                            )
                        ).close()
                with self.open_connection(self.runtime) as connection:
                    self.require_runtime_privileges(connection, self.runtime)
                    self.event(connection, asdict(self.key()))

    def test_prior_schema_backfill_preserves_exact_projection_and_event_keys(self):
        from branespace.data_layer.postgresql.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )

        previous = replace(self.operator, namespace="facts_previous_" + uuid4().hex)
        all_migrations = load_migrations()
        index = next(
            i for i, item in enumerate(all_migrations) if item.name == "retained_fact_revisions"
        )
        migrations = all_migrations[: index + 1]
        with self.open_connection(previous, namespace_required=False) as connection:
            connection.execute(
                self.sql.SQL("CREATE SCHEMA {}").format(self.sql.Identifier(previous.namespace))
            ).close()
        first, long = self.key(), self.key("fixture." + "ż" * 5000)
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
                run_forward_migrations(connection, migrations=migrations[:-1])
                self.projection(connection, first)
                self.event(connection, asdict(first))
                self.event(connection, asdict(long), source="wrong.source")
                self.event(connection, asdict(first) | {"caller_plugin_id": None})
                self.assertEqual(run_forward_migrations(connection, migrations=migrations), 1)
                self.assertEqual(self.grant_revision(connection, first), 0)
                self.assertEqual(self.grant_revision(connection, long), 0)
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) AS total FROM scoped_grant_fact_state"
                    ).fetchone()["total"],
                    2,
                )
                self.event(connection, asdict(long))
                self.assertEqual(self.grant_revision(connection, long), 1)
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
    def test_native_archive_replacement_preserves_heads_and_trigger_authority(self):
        import tempfile
        from pathlib import Path

        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )

        identity = self.local_identity()
        key = self.key()
        with self.open_connection(self.runtime) as connection:
            self.event(connection, asdict(key))
            before = self.heads(connection, key)
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "facts.dump"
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
            self.event(connection, asdict(key))
            connection.execute(
                "UPDATE branes SET created_at=created_at WHERE id=%s", (identity.principal_id,)
            ).close()
            self.assertNotEqual(self.heads(connection, key), before)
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
            self.assertEqual(self.heads(connection, key), before)
            with connection.transaction():
                self.event(connection, asdict(key))
                connection.execute(
                    "UPDATE branes SET created_at=created_at WHERE id=%s",
                    (identity.private_space_id,),
                ).close()
                after = self.heads(connection, key)
                self.assertGreater(
                    after["retention_identity"]["retention_identity_revision"],
                    before["retention_identity"]["retention_identity_revision"],
                )
                self.assertGreater(
                    after["retention_grant"]["retention_grant_revision"],
                    before["retention_grant"]["retention_grant_revision"],
                )
                raise self.driver.Rollback()
            self.assertEqual(self.heads(connection, key), before)
