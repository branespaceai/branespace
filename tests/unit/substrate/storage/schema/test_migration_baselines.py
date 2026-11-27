"""One-time pre-release cutover: final schema, immutable baselines, forward-only growth."""

import hashlib
import importlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import (
    Migration,
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


# Captured from the completed private-history schema before consolidation, not
# derived from the candidate SQL. Future schema changes update their own tests.
SCHEMA_DIGEST = "79b7eb72e0d87ecaa4df78e5f0103f981103f58706e0eec554a7b8409a2e72c9"
SEED_DIGEST = "7872702ef95ca6afc2d177f8fc07cf0d912462cc2323ee3df904505803d4eb10"
SEED_TABLES = (
    "plugin_domain_record_corpus_revision",
    "operational_failure_projection",
    "native_stat_metrics",
    "notification_projection",
)
BASELINES = {
    "sqlite": (12, "f0ec9cc2081c680fafd745c4a0a6a991e1609c38d071b9b62466b9b233187cf2"),
    "postgresql": (7, "b12fd2291295d9c919cbc2805e46d0496b91f2a9c0d0d710d8a2264c1ba796e6"),
    "oracle": (507, "c194c6cc5291dc37e0c2e9ed1aa91149d13218024b6437e830dc9a25a2007f5a"),
    "mysql": (819, "fb177ae1056d314b8df1e0c48b0d6134daab6830f67d68449956f6109276ab1a"),
    "sqlserver": (586, "ff330b54bde9e966e78f48ecc3f1b9dd50558d43b2732c33196254878e3a9012"),
}


class FreshBaselineTests(unittest.TestCase):
    def test_refresh_permission_index_is_scoped_and_supports_current_and_historical_reads(self):
        from branespace.kernel.domain.governance.scoped_permissions import (
            SCOPED_PERMISSION_EVENT_SOURCE,
            SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
            SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
            MAINTENANCE_SCOPE_SCHEMA_ID,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.effects import (
            OAUTH_STEWARD_PLUGIN_ID,
            OAUTH_TOKEN_REFRESH,
        )

        selected = "sha256:" + "a" * 64
        payload = {
            "caller_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
            "capability_name": OAUTH_TOKEN_REFRESH.capability_name,
            "risk_class": OAUTH_TOKEN_REFRESH.risk_class,
            "authority_scope_schema_id": MAINTENANCE_SCOPE_SCHEMA_ID,
            "authority_scope_digest": selected,
        }
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.execute(
                "CREATE TABLE events (sequence INTEGER PRIMARY KEY,event_type TEXT,"
                "source TEXT,payload_json TEXT)"
            )
            migration = next(item for item in load_migrations() if item.version == "0020")
            connection.executescript(migration.sql)
            for sequence in range(1, 1001):
                connection.execute(
                    "INSERT INTO events VALUES (?,?,?,?)",
                    (
                        sequence,
                        SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                        SCOPED_PERMISSION_EVENT_SOURCE,
                        json.dumps(dict(payload, caller_plugin_id="other")),
                    ),
                )
            for sequence, kind in (
                (1001, SCOPED_PERMISSION_GRANTED_EVENT_TYPE),
                (1002, SCOPED_PERMISSION_REVOKED_EVENT_TYPE),
            ):
                connection.execute(
                    "INSERT INTO events VALUES (?,?,?,?)",
                    (sequence, kind, SCOPED_PERMISSION_EVENT_SOURCE, json.dumps(payload)),
                )
            excluded = [
                dict(payload, **{field: "other"})
                for field in payload
                if field != "authority_scope_digest"
            ]
            excluded.extend(
                (
                    dict(payload, authority_scope_digest=12),
                    dict(payload, authority_scope_digest="a" * 72),
                )
            )
            for sequence, value in enumerate(excluded, 1003):
                connection.execute(
                    "INSERT INTO events VALUES (?,?,?,?)",
                    (
                        sequence,
                        SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                        SCOPED_PERMISSION_EVENT_SOURCE,
                        json.dumps(value),
                    ),
                )
            for source, kind in (
                ("other", SCOPED_PERMISSION_GRANTED_EVENT_TYPE),
                (SCOPED_PERMISSION_EVENT_SOURCE, "other"),
            ):
                connection.execute(
                    "INSERT INTO events(event_type,source,payload_json) VALUES (?,?,?)",
                    (kind, source, json.dumps(payload)),
                )
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM events WHERE oauth_refresh_scope_digest IS NOT NULL"
                ).fetchone()[0],
                2,
            )
            for condition, parameters, expected in (
                ("oauth_refresh_scope_digest=?", (selected,), 1002),
                ("oauth_refresh_scope_digest=? AND sequence<?", (selected, 1002), 1001),
            ):
                query = (
                    "SELECT sequence FROM events WHERE "
                    + condition
                    + " ORDER BY sequence DESC LIMIT 1"
                )
                self.assertEqual(connection.execute(query, parameters).fetchone()[0], expected)
                plan = connection.execute("EXPLAIN QUERY PLAN " + query, parameters).fetchall()
                self.assertTrue(any("oauth_refresh_scope_current_idx" in row[3] for row in plan))
                self.assertFalse(any("SCAN events" in row[3] for row in plan))

    def test_oracle_event_projection_ddl_recompiles_exact_dependent_guards_in_its_receipt(self):
        from branespace.data_layer.oracle.database.migrations import load_migrations

        # Native Oracle invalidates these two cross-table dependencies without
        # USER_ERRORS rows. A following migration cannot repair them: validity
        # is checked before the current DDL receipt can become applied.
        additions = tuple(
            item
            for item in load_migrations()
            if item.name.startswith(("oauth/", "substrate/"))
            and "ALTER TABLE events ADD" in item.source
        )
        self.assertEqual(len(additions), 15)
        for item in additions:
            with self.subTest(version=item.version):
                for name in (
                    "events_order_insert",
                    "events_append_only",
                    "conversation_relevance_event",
                    "native_stat_observation_source",
                    "relevance_projection_abandonment_fact_guard",
                    "ORACLE_CHANGED_6746CFA6BDC1",
                ):
                    self.assertIn(f"EXECUTE IMMEDIATE 'ALTER TRIGGER {name} COMPILE';", item.source)
                self.assertTrue(item.source.rstrip().endswith("END;"))

    def test_oracle_plugin_lookup_ddl_recompiles_coordination_guards_in_its_receipt(self):
        import re

        from branespace.data_layer.oracle.database.migrations import load_migrations

        migrations = load_migrations()
        original, added = (
            next(
                item
                for item in migrations
                if item.version.startswith(version)
                and "ALTER TABLE relevance_host_projection_coordination ADD" in item.source
            )
            for version in ("0026.", "0033.")
        )
        pattern = r"EXECUTE IMMEDIATE 'ALTER TRIGGER ([A-Za-z0-9_]+) COMPILE';"
        required = re.findall(pattern, original.source)
        self.assertEqual(len(required), 19)
        self.assertEqual(re.findall(pattern, added.source), required)
        self.assertTrue(added.source.rstrip().endswith("END;"))

    def test_remote_source_migration_keeps_last_relation_change_after_return_to_connection(self):
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.executescript(
                "CREATE TABLE events (id TEXT PRIMARY KEY,sequence INTEGER,event_type TEXT,"
                "remote_source_id TEXT,oauth_connection_id TEXT,payload_json TEXT);"
                "CREATE TABLE agent_tool_remote_sources (source_brane_id TEXT PRIMARY KEY);"
                "INSERT INTO agent_tool_remote_sources VALUES ('source');"
            )
            for sequence, (action, target, creation) in enumerate(
                (
                    ("created", "A", "first"),
                    ("updated", "A", "first"),
                    ("updated", "B", "second"),
                    ("updated", "A", "first"),
                    ("updated", "A", "first"),
                    ("disabled", None, None),
                ),
                1,
            ):
                connection.execute(
                    "INSERT INTO events VALUES (?,?,?,?,?,?)",
                    (
                        f"event-{sequence}",
                        sequence,
                        "kernel.agent_tool.remote_source." + action,
                        "source",
                        None,
                        json.dumps(
                            {"connection_id": target, "connection_created_event_id": creation}
                        ),
                    ),
                )
            migration = next(item for item in load_migrations() if item.version == "0016")
            connection.executescript(migration.sql)
            self.assertEqual(
                connection.execute(
                    "SELECT relation_event_id FROM agent_tool_remote_sources"
                ).fetchone(),
                ("event-4",),
            )
            plan = connection.execute(
                "EXPLAIN QUERY PLAN SELECT id FROM events WHERE oauth_connection_id=? "
                "AND event_type='kernel.connection.created' ORDER BY sequence LIMIT 2",
                ("A",),
            ).fetchall()
            self.assertTrue(any("remote_source_connection_creation_idx" in row[3] for row in plan))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "UPDATE agent_tool_remote_sources SET relation_event_id='missing'"
                )

    def test_ceremony_projection_schema_has_exact_columns_and_enforced_current_constraints(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.schema import (
            COLUMNS,
            EVENT_COLUMNS,
        )

        with closing(sqlite3.connect(":memory:", isolation_level=None)) as connection:
            connection.execute("PRAGMA foreign_keys=ON")
            run_migrations(connection, load_migrations())
            for table, columns in COLUMNS.items():
                with self.subTest(table=table):
                    observed = tuple(
                        row[1] for row in connection.execute(f"PRAGMA table_info({table})")
                    )
                    self.assertEqual(observed, columns)
                    foreign_keys = tuple(connection.execute(f"PRAGMA foreign_key_list({table})"))
                    self.assertEqual(
                        {row[3] for row in foreign_keys if row[2] == "events"},
                        set(EVENT_COLUMNS[table]),
                    )
                    self.assertFalse(any("json" in column for column in columns))
            self.assertEqual(
                connection.execute("SELECT * FROM oauth_ceremony_projection_state").fetchone(),
                (1, 1, 1),
            )
            event_id = "00000000-0000-0000-0000-000000000001"
            connection.execute(
                "INSERT INTO events(id,event_type,source,payload_json) VALUES (?,?,?,?)",
                (
                    event_id,
                    "fixture",
                    "kernel.connection_authorizations.oauth",
                    json.dumps({"subject_id": event_id}),
                ),
            )
            self.assertEqual(
                connection.execute(
                    "SELECT oauth_ceremony_subject_id FROM events WHERE id=?",
                    (event_id,),
                ).fetchone(),
                (event_id,),
            )
            approval = (
                event_id,
                event_id,
                event_id,
                event_id,
                event_id,
                "metadata_discovery",
                "prepared",
                1,
                None,
                None,
            )
            connection.execute(
                "INSERT INTO oauth_ceremony_approvals VALUES (?,?,?,?,?,?,?,?,?,?)", approval
            )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO oauth_ceremony_approvals VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ("00000000-0000-0000-0000-000000000002", *approval[1:]),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE oauth_ceremony_approvals SET state='consumed'")
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE oauth_ceremony_approvals SET latest_event_id='missing'")
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE oauth_ceremony_projection_state SET complete=2")
            connection.execute("UPDATE oauth_ceremony_projection_state SET complete=1")

    def test_oauth_projection_migration_backfills_exact_heads_and_indexes_cold_reads(self):
        published = "kernel.connection_authorization.oauth.client_registration_selection.published"
        cleared = "kernel.connection_authorization.oauth.client_registration_selection.cleared"
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            migrations = load_migrations()
            previous = tuple(item for item in migrations if int(item.version) < 14)
            run_migrations(connection, previous)
            slot, other = "sha256:" + "a" * 64, "sha256:" + "b" * 64
            record_digest = "sha256:" + "c" * 64
            for revision in range(1000):
                payload = {
                    "slot_digest": slot,
                    "selection_id": f"00000000-0000-0000-0000-{revision:012d}",
                    "record_digest": record_digest,
                    "expected_slot_revision": revision,
                }
                connection.execute(
                    "INSERT INTO events(id,event_type,source,payload_json) VALUES (?,?,?,?)",
                    (
                        f"event-{revision}",
                        published,
                        "kernel.connection_authorizations.oauth",
                        json.dumps(payload),
                    ),
                )
            for event_id, kind, selected_payload in (
                ("clear", cleared, dict(payload, expected_slot_revision=1000)),
                ("other", published, dict(payload, slot_digest=other, expected_slot_revision=0)),
            ):
                connection.execute(
                    "INSERT INTO events(id,event_type,source,payload_json) VALUES (?,?,?,?)",
                    (
                        event_id,
                        kind,
                        "kernel.connection_authorizations.oauth",
                        json.dumps(selected_payload),
                    ),
                )
            canonical = tuple(
                tuple(row)
                for row in connection.execute(
                    "SELECT sequence,id,payload_json FROM events ORDER BY sequence"
                )
            )
            run_migrations(connection, migrations)
            self.assertEqual(
                tuple(
                    tuple(row)
                    for row in connection.execute(
                        "SELECT slot_digest,revision,selection_id,record_digest,last_event_id "
                        "FROM external_authorization_registration_selection_slots ORDER BY slot_digest"
                    )
                ),
                (
                    (slot, 1001, None, None, "clear"),
                    (other, 1, payload["selection_id"], record_digest, "other"),
                ),
            )
            self.assertEqual(
                canonical,
                tuple(
                    tuple(row)
                    for row in connection.execute(
                        "SELECT sequence,id,payload_json FROM events ORDER BY sequence"
                    )
                ),
            )
            query = (
                "SELECT * FROM events WHERE oauth_slot_digest=? AND event_type IN (?,?) "
                "ORDER BY sequence DESC LIMIT 2"
            )
            parameters = (slot, published, cleared)
            plan = " ".join(
                row[3] for row in connection.execute("EXPLAIN QUERY PLAN " + query, parameters)
            )
            self.assertIn("USING INDEX oauth_slot_head_idx", plan)
            self.assertNotIn("SCAN events", plan)
            self.assertEqual(
                [row["id"] for row in connection.execute(query, parameters)], ["clear", "event-999"]
            )

    def test_completed_sqlite_schema_and_seeds_match_pre_cutover_history(self):
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            migrations = load_migrations()[: BASELINES["sqlite"][0]]
            self.assertEqual(run_migrations(connection, migrations), len(migrations))
            schema = [
                dict(zip(("type", "name", "table", "sql"), row, strict=True))
                for row in connection.execute(
                    "SELECT type,name,tbl_name,sql FROM sqlite_schema "
                    "WHERE name NOT LIKE 'sqlite_%' AND name != 'kernel_migrations' ORDER BY type,name"
                )
            ]
            self.assertEqual(len(schema), 422)
            self.assertEqual(digest(schema), SCHEMA_DIGEST)
            seeds = {
                table: [
                    list(row)
                    for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid')
                ]
                for table in SEED_TABLES
            }
            self.assertEqual(digest(seeds), SEED_DIGEST)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(run_migrations(connection, migrations), 0)

    def test_baseline_bytes_are_frozen_and_future_steps_append(self):
        for engine, (count, expected) in BASELINES.items():
            with self.subTest(engine=engine):
                suffix = "manager" if engine == "sqlite" else "migrations"
                module = importlib.import_module(
                    f"branespace.data_layer.{engine}.database.{suffix}"
                )
                baseline = module.load_migrations()[:count]
                self.assertEqual(len(baseline), count)
                self.assertEqual(
                    digest([(m.version, m.name, m.checksum) for m in baseline]), expected
                )

    def test_moving_publication_sql_preserves_receipts_from_installed_databases(self):
        from branespace.data_layer.mysql.database.migrations import load_migrations as mysql

        # Captured before the files were regrouped. New migrations may still append.
        installed = (
            (mysql, 1287, "1eb0bfaaa1faf7b756ede0c67de3ccba5766433d3544c2297f16bdfc0e719fa5"),
            (
                load_migrations,
                73,
                "464b3d708757901ed0454955ad8c4a6fefb5a3bb1e22de2c9d93832325bfe7d3",
            ),
        )
        for loader, count, expected in installed:
            with self.subTest(engine=loader.__module__):
                receipts = [(m.version, m.name, m.checksum) for m in loader()[:count]]
                self.assertEqual(digest(receipts), expected)

    def test_forward_step_rolls_back_with_ledger_and_preserves_canonical_rows(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            closing(connect_database(Path(directory) / "core.sqlite3")) as connection,
        ):
            baseline = load_migrations()
            run_migrations(connection, baseline)
            connection.execute(
                "INSERT INTO events(id,event_type,source,payload_json) "
                "VALUES ('retained','fixture.event','fixture','{}')"
            )
            before = tuple(tuple(row) for row in connection.execute("SELECT * FROM events"))
            receipt = applied_migrations(connection)
            good = Migration(
                "9001",
                "future",
                "CREATE TABLE future_projection(id TEXT PRIMARY KEY REFERENCES events(id)); "
                "INSERT INTO future_projection SELECT id FROM events;",
            )
            bad = Migration(
                good.version, good.name, good.sql + " SELECT * FROM missing_future_probe;"
            )
            with self.assertRaises(MigrationError):
                run_migrations(connection, (*baseline, bad))
            self.assertIsNone(
                connection.execute(
                    "SELECT name FROM sqlite_schema WHERE name='future_projection'"
                ).fetchone()
            )
            self.assertEqual(applied_migrations(connection), receipt)
            self.assertEqual(
                tuple(tuple(row) for row in connection.execute("SELECT * FROM events")), before
            )
            self.assertEqual(run_migrations(connection, (*baseline, good)), 1)
            self.assertEqual(run_migrations(connection, (*baseline, good)), 0)
            self.assertEqual(
                connection.execute("SELECT id FROM future_projection").fetchone()[0], "retained"
            )
            self.assertEqual(
                tuple(tuple(row) for row in connection.execute("SELECT * FROM events")), before
            )

    def test_old_development_receipts_are_rejected_without_adoption_or_deletion(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            closing(connect_database(Path(directory) / "old.sqlite3")) as connection,
        ):
            old = Migration(
                "0001",
                "retired_development_history",
                "CREATE TABLE retained(value TEXT); INSERT INTO retained VALUES ('keep');",
            )
            run_migrations(connection, (old,))
            before = applied_migrations(connection)
            with self.assertRaises(MigrationError):
                run_migrations(connection, load_migrations())
            self.assertEqual(applied_migrations(connection), before)
            self.assertEqual(connection.execute("SELECT value FROM retained").fetchone()[0], "keep")
            self.assertIsNone(
                connection.execute("SELECT name FROM sqlite_schema WHERE name='events'").fetchone()
            )

    def test_native_resource_inventory_rejects_hidden_sql_before_loading(self):
        for engine in ("oracle", "mysql", "sqlserver"):
            module = importlib.import_module(f"branespace.data_layer.{engine}.database.migrations")
            for fault in ("root", "nested", "unknown"):
                with (
                    self.subTest(engine=engine, fault=fault),
                    tempfile.TemporaryDirectory() as directory,
                ):
                    root = Path(directory)
                    for source in module._SOURCES:
                        path = root / (source + ".sql")
                        path.parent.mkdir(exist_ok=True)
                        path.write_text("SELECT 1\n/\n")
                    extra = (
                        root
                        / {
                            "root": "unexpected.sql",
                            "nested": "baseline/nested/unexpected.sql",
                            "unknown": "other/unexpected.sql",
                        }[fault]
                    )
                    extra.parent.mkdir(parents=True, exist_ok=True)
                    extra.write_text("SELECT 2\n/\n")
                    with (
                        patch.object(module.resources, "files", return_value=root),
                        self.assertRaises(CoreStorageUnavailable),
                    ):
                        module.load_migrations()


class CeremonyProjectionBackfillTests(unittest.TestCase):
    """A migration replays existing facts once and publishes all rows atomically."""

    @classmethod
    def setUpClass(cls):
        from tests.integration.extensions.authorization.lifecycle.test_ceremony_journal import (
            CeremonyJournalTests,
        )

        CeremonyJournalTests.setUpClass.__func__(cls)

    def setUp(self):
        from tests.integration.extensions.authorization.lifecycle.test_ceremony_journal import (
            CeremonyJournalTests,
        )

        self.fixture = CeremonyJournalTests()
        self.fixture.root, self.fixture.base = self.root, self.base
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.fixture.prepare()
        self.database = self.fixture.database
        self.authorization_id = self.fixture.operation.payload["authorization_id"]
        self.before = self.fixture.store.get_current(self.authorization_id)
        self.events_before = tuple(self.database.execute("SELECT * FROM events ORDER BY sequence"))

    def reset_projection(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection import schema

        with self.fixture.transactions.transaction():
            for table in reversed(tuple(schema.COLUMNS)):
                self.database.execute("DELETE FROM " + table)
            self.database.execute("UPDATE oauth_ceremony_projection_state SET complete=0")

    def test_existing_history_backfill_is_exact_and_idempotent_without_new_events(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.backfill import (
            complete_projection,
        )

        self.reset_projection()
        complete_projection(self.database, dialect="sqlite")
        self.assertEqual(self.fixture.store.get_current(self.authorization_id), self.before)
        self.assertEqual(
            tuple(self.database.execute("SELECT * FROM events ORDER BY sequence")),
            self.events_before,
        )
        before_changes = self.database.total_changes
        complete_projection(self.database, dialect="sqlite")
        self.assertEqual(self.database.total_changes, before_changes)

    def test_failed_publication_rolls_back_rows_and_leaves_marker_incomplete(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.backfill import (
            complete_projection,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.projection.owner import (
            CurrentCeremonyProjection,
        )
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        self.reset_projection()
        original = CurrentCeremonyProjection._persist

        def fail_after_rows(owner, before, after):
            original(owner, before, after)
            raise RuntimeError("synthetic projection publication failure")

        with (
            patch.object(CurrentCeremonyProjection, "_persist", fail_after_rows),
            self.assertRaisesRegex(RuntimeError, "synthetic projection publication failure"),
        ):
            complete_projection(self.database, dialect="sqlite")
        self.assertEqual(
            self.database.execute(
                "SELECT complete FROM oauth_ceremony_projection_state"
            ).fetchone()[0],
            0,
        )
        self.assertEqual(
            self.database.execute("SELECT count(*) FROM oauth_ceremony_heads").fetchone()[0], 0
        )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.fixture.store.get_current(self.authorization_id)
        complete_projection(self.database, dialect="sqlite")
        self.assertEqual(self.fixture.store.get_current(self.authorization_id), self.before)

    def test_corrupt_canonical_history_is_not_admitted_by_backfill(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.backfill import (
            complete_projection,
        )
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        self.reset_projection()
        self.database.execute("DROP TRIGGER events_no_update")
        self.database.execute(
            "UPDATE events SET actor_id='unexpected.actor' WHERE id=?",
            (self.before.last_event_id,),
        )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            complete_projection(self.database, dialect="sqlite")
        self.assertEqual(
            self.database.execute(
                "SELECT complete FROM oauth_ceremony_projection_state"
            ).fetchone()[0],
            0,
        )

    def test_runtime_connection_cannot_publish_the_maintenance_marker(self):
        from branespace.data_layer.sqlite.runtime.schema import runtime_authorizer

        self.database.set_authorizer(runtime_authorizer)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                self.database.execute("UPDATE oauth_ceremony_projection_state SET complete=0")
            self.assertEqual(
                self.database.execute(
                    "SELECT complete FROM oauth_ceremony_projection_state"
                ).fetchone()[0],
                1,
            )
        finally:
            self.database.set_authorizer(None)

    def test_backfill_rejects_orphan_ceremony_event_excluded_from_generated_index(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.backfill import (
            complete_projection,
        )
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
            OPERATION_EVENT_SOURCE,
            OPERATION_RESERVED_EVENT,
        )

        self.reset_projection()
        with self.fixture.transactions.transaction():
            malformed = self.fixture.events.append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload={"authorization_id": "x" * 37, "subject_id": "x" * 37},
            )
        self.assertIsNone(
            self.database.execute(
                "SELECT oauth_ceremony_authorization_id FROM events WHERE id=?", (malformed.id,)
            ).fetchone()[0]
        )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            complete_projection(self.database, dialect="sqlite")
        self.assertEqual(
            self.database.execute(
                "SELECT complete FROM oauth_ceremony_projection_state"
            ).fetchone()[0],
            0,
        )
        self.assertEqual(
            self.database.execute("SELECT count(*) FROM oauth_ceremony_heads").fetchone()[0], 0
        )

    def test_backfill_allows_registration_and_selection_facts_without_authorization_id(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.backfill import (
            complete_projection,
        )
        from branespace.kernel.domain.external_authorizations.registrations import (
            ExternalRegistrationSlot,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
            OAuthClientRegistration,
            OAuthClientRegistrationSelection,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
            REGISTRATION_EVENT_SOURCE,
            REGISTRATION_PUBLISHED_EVENT,
            publication_event,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
            selection_event,
        )
        from tests.contract.authorization.registrations.test_client_registrations import (
            registration_payload,
        )
        from tests.contract.authorization.registrations.test_registration_selections import (
            selection_payload,
        )

        registration = OAuthClientRegistration(registration_payload())
        selection = OAuthClientRegistrationSelection(selection_payload())
        payloads = (
            (
                REGISTRATION_PUBLISHED_EVENT,
                publication_event(
                    ExternalRegistrationSlot(registration.payload["slot_digest"]), registration
                ),
            ),
            selection_event(ExternalRegistrationSlot(selection.payload["slot_digest"]), selection),
        )
        self.reset_projection()
        with self.fixture.transactions.transaction():
            for kind, payload in payloads:
                self.assertNotIn("authorization_id", payload)
                event = self.fixture.events.append(
                    event_type=kind,
                    source=REGISTRATION_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload=payload,
                )
                self.assertIsNone(
                    self.database.execute(
                        "SELECT oauth_ceremony_authorization_id FROM events WHERE id=?", (event.id,)
                    ).fetchone()[0]
                )
        complete_projection(self.database, dialect="sqlite")
        self.assertEqual(self.fixture.store.get_current(self.authorization_id), self.before)

    def test_disconnect_during_first_review_retains_absent_lifecycle_through_backfill(self):
        from uuid import uuid4

        from branespace.data_layer.common.authorization_journal.ceremony.projection.backfill import (
            complete_projection,
        )

        expected = self.fixture.store.get_authorization(self.authorization_id)
        self.assertEqual((expected.lifecycle.state, expected.lifecycle.revision), ("absent", 0))
        operation_id = str(uuid4())
        with self.fixture.transactions.transaction() as scope:
            self.fixture.store.request_disconnect(
                scope=scope,
                expected=expected,
                operation_id=operation_id,
                requested_at_epoch_ms=1,
                require_operator=lambda *_: None,
            )
        before = self.fixture.store.get_current(self.authorization_id)
        self.assertTrue(before.disconnect_requested)
        self.assertIsNone(
            self.database.execute(
                "SELECT request_lifecycle_event_id FROM oauth_ceremony_disconnects WHERE operation_id=?",
                (operation_id,),
            ).fetchone()[0]
        )
        self.reset_projection()
        complete_projection(self.database, dialect="sqlite")
        self.assertEqual(self.fixture.store.get_current(self.authorization_id), before)


class ResourceCurrentSchemaTests(unittest.TestCase):
    def setUp(self):
        self.database = sqlite3.connect(":memory:")
        self.addCleanup(self.database.close)
        self.database.execute("PRAGMA foreign_keys=ON")
        self.database.execute(
            "CREATE TABLE events (id TEXT PRIMARY KEY,sequence INTEGER UNIQUE,"
            "event_type TEXT,source TEXT,payload_json TEXT)"
        )
        migration = next(item for item in load_migrations() if item.version == "0021")
        self.database.executescript(migration.sql)
        self.binding = "sha256:" + "a" * 64
        self.identity = "00000000-0000-4000-8000-000000000001"
        self.sequence = 0

    def add(self, kind, payload):
        self.sequence += 1
        self.database.execute(
            "INSERT INTO events(id,sequence,event_type,source,payload_json) VALUES(?,?,?,?,?)",
            (str(self.sequence), self.sequence, kind, "untrusted", json.dumps(payload)),
        )
        return self.database.execute(
            "SELECT oauth_use_kind,oauth_use_identity,oauth_use_binding,oauth_use_present "
            "FROM events WHERE sequence=?",
            (self.sequence,),
        ).fetchone()

    def test_coordinates_cover_closed_families_and_do_not_hide_malformed_candidates(self):
        for action in ("reserved", "dispatch_started", "observed", "rejected"):
            with self.subTest(catalog=action):
                value = self.add(
                    "kernel.agent_tool.catalog." + action,
                    {
                        "operation_id": self.identity,
                        "record": {
                            "authority_scope": {"authorization_binding_digest": self.binding}
                        },
                    },
                )
                self.assertEqual(
                    value,
                    ("catalog", self.identity, self.binding if action == "reserved" else None, 1),
                )
        for action in ("reserved", "dispatch_started", "settled", "custody_closed"):
            with self.subTest(tool=action):
                value = self.add(
                    "kernel.agent_tool.invocation." + action,
                    {
                        "invocation_id": self.identity,
                        "record": {
                            "approved_record": {"authorization_binding_digest": self.binding}
                        },
                    },
                )
                self.assertEqual(
                    value,
                    ("tool", self.identity, self.binding if action == "reserved" else None, 1),
                )
        self.assertEqual(
            self.add(
                "kernel.agent_tool.recipient_acceptance.invalidated",
                {"invocation_id": self.identity},
            ),
            ("tool", self.identity, None, 1),
        )
        static = {
            "acceptance_id": self.identity,
            "revision": 2,
            "expected_revision": 1,
            "source_binding_digest": self.binding,
            "acceptance_digest": self.binding,
            "diagnostic_code": "client_changed",
        }
        kind = "kernel.agent_tool.recipient_acceptance.invalidated"
        self.assertEqual(self.add(kind, static), (None, None, None, 0))
        for field in (
            "invocation_id",
            "authorization_binding_digest",
            "receipt_record",
            "receipt_digest",
        ):
            with self.subTest(partial_oauth=field):
                self.assertEqual(
                    self.add(kind, dict(static, **{field: None})), ("tool", None, None, 1)
                )
        for identity in (12, "x" * 37):
            self.assertEqual(
                self.add("kernel.agent_tool.catalog.reserved", {"operation_id": identity}),
                ("catalog", None, None, 1),
            )
        for protected in (None, 12, "malformed"):
            self.assertEqual(
                self.add(
                    "kernel.capability.invocation.traced",
                    {
                        "invocation_id": self.identity,
                        "protected_resource_invocation": protected,
                    },
                ),
                ("capability", self.identity, None, 1),
            )
        for state in ("reserved", "dispatch_started", "outcome_unknown"):
            value = self.add(
                "kernel.capability.invocation.traced",
                {
                    "invocation_id": self.identity,
                    "invocation_state": state,
                    "protected_resource_invocation": {
                        "reservation": {
                            "authority_scope": {"authorization_binding_digest": self.binding}
                        }
                    },
                },
            )
            self.assertEqual(
                value,
                ("capability", self.identity, self.binding if state == "reserved" else None, 1),
            )
        self.assertEqual(self.add("kernel.capability.invocation.traced", {}), (None, None, None, 0))

    def test_tail_binding_and_resource_reads_use_exact_indexes_with_unrelated_growth(self):
        self.add(
            "kernel.agent_tool.catalog.reserved",
            {
                "operation_id": self.identity,
                "record": {"authority_scope": {"authorization_binding_digest": self.binding}},
            },
        )
        self.add("kernel.agent_tool.catalog.dispatch_started", {"operation_id": self.identity})
        for _ in range(1000):
            self.add("unrelated", {})
        queries = (
            ("oauth_use_present=1", (), "oauth_use_tail_idx", 2),
            ("oauth_use_binding=?", (self.binding,), "oauth_use_binding_idx", 1),
            (
                "oauth_use_kind=? AND oauth_use_identity=?",
                ("catalog", self.identity),
                "oauth_use_identity_idx",
                2,
            ),
        )
        for condition, parameters, index, expected in queries:
            with self.subTest(index=index):
                sql = (
                    "SELECT sequence FROM events WHERE "
                    + condition
                    + " ORDER BY sequence DESC LIMIT 1"
                )
                self.assertEqual(self.database.execute(sql, parameters).fetchone()[0], expected)
                plan = self.database.execute("EXPLAIN QUERY PLAN " + sql, parameters).fetchall()
                self.assertTrue(any(index in row[3] for row in plan))
                self.assertFalse(any("SCAN events" in row[3] for row in plan))

    def test_projection_constraints_and_runtime_readiness_custody(self):
        from branespace.data_layer.sqlite.runtime.schema import runtime_authorizer

        self.add("unrelated", {})
        for table in ("oauth_resource_use_current", "oauth_resource_use_bindings"):
            foreign = self.database.execute("PRAGMA foreign_key_list(" + table + ")").fetchall()
            columns = self.database.execute("PRAGMA table_info(" + table + ")").fetchall()
            event_columns = {row[1] for row in columns if row[1].endswith("_event_id")}
            self.assertEqual({row[3] for row in foreign}, event_columns)
        with self.assertRaises(sqlite3.IntegrityError):
            self.database.execute(
                "INSERT INTO oauth_resource_use_bindings VALUES(?,?,?,?,?,?,?,?)",
                (self.binding, "1", "1", 1, "tool", self.identity, 0, 1),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.database.execute(
                "UPDATE oauth_resource_use_global SET last_event_id='missing',last_sequence=1"
            )
        self.assertEqual(
            self.database.execute("SELECT * FROM oauth_resource_use_projection_state").fetchone(),
            (1, 1, 0),
        )
        self.database.set_authorizer(runtime_authorizer)
        for sql in (
            "UPDATE oauth_resource_use_projection_state SET complete=1",
            "DELETE FROM oauth_resource_use_projection_state",
            "INSERT INTO oauth_resource_use_projection_state VALUES(1,1,1)",
            "DELETE FROM oauth_resource_use_global",
            "INSERT INTO oauth_resource_use_global VALUES(1,NULL,0)",
        ):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                self.database.execute(sql)
        self.database.execute(
            "UPDATE oauth_resource_use_global SET last_event_id='1',last_sequence=1"
        )
        self.assertEqual(
            self.database.execute("SELECT * FROM oauth_resource_use_global").fetchone(), (1, "1", 1)
        )
