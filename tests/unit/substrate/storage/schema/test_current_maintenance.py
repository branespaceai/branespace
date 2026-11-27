"""Actual SQLite operator boundaries for bounded current schema evidence."""

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.transactions.schema_current import compiled_manifest
from branespace.data_layer.common.transactions.schema_current.maintenance import (
    begin_profile_change,
    complete,
    complete_profile_change,
    invalidate,
)
from branespace.data_layer.sqlite.database.manager import (
    Migration,
    MigrationError,
    connect_existing_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)


class CurrentSchemaMaintenanceTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "core.sqlite3"
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        SQLiteCoreStorageBootstrap(self.path).initialize(self.identity)
        self.connection = connect_existing_database(self.path)
        self.addCleanup(self.connection.close)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.events = SQLiteEventStore(self.connection)

    def head(self):
        return dict(self.connection.execute("SELECT * FROM core_schema_current").fetchone())

    def finish(self, scope, source=None):
        return complete(
            self.connection,
            dialect="sqlite",
            identity=self.identity,
            source_event_id=source or self.head()["source_event_id"],
            transactions=self.transactions,
            scope=scope,
        )

    def admission(self):
        after = CoreStorageRevision(self.identity, 2, "b" * 64, "c" * 64)
        return self.events.append(
            event_type=CORE_PROVIDER_ADMITTED_EVENT,
            source=CORE_STORE_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload={
                **after.to_payload(),
                "previous_binding_digest": self.identity.bootstrap_digest,
                "migration_digest": compiled_manifest(load_migrations()).digest,
            },
        )

    def test_initial_completion_and_idempotent_operator_verification(self):
        before = self.head()
        self.assertEqual(before["complete"], 1)
        self.assertEqual(before["revision"], 1)
        with self.transactions.transaction() as scope:
            self.assertEqual(self.finish(scope), 1)
        self.assertEqual(self.head(), before)

    def test_profile_change_publishes_nonready_before_mutation_and_advances_generation(self):
        before = self.head()
        change = begin_profile_change(self.connection, "sqlite")
        with closing(connect_existing_database(self.path)) as independent:
            observed = dict(independent.execute("SELECT * FROM core_schema_current").fetchone())
        self.assertEqual(observed, dict(before, complete=0, revision=before["revision"] + 1))
        with self.transactions.transaction() as scope:
            complete_profile_change(
                self.connection, "sqlite", change, transactions=self.transactions, scope=scope
            )
        self.assertEqual(self.head(), dict(before, revision=before["revision"] + 2))
        with self.assertRaises(CoreStorageUnavailable), self.transactions.transaction() as scope:
            complete_profile_change(
                self.connection, "sqlite", change, transactions=self.transactions, scope=scope
            )

    def test_profile_failure_stays_nonready_and_completion_cannot_follow_other_connection(self):
        change = begin_profile_change(self.connection, "sqlite")
        with closing(connect_existing_database(self.path)) as independent:
            transactions = SQLiteUnitOfWork(independent)
            with self.assertRaises(CoreStorageUnavailable), transactions.transaction() as scope:
                complete_profile_change(
                    independent, "sqlite", change, transactions=transactions, scope=scope
                )
        self.assertEqual(self.head()["complete"], 0)
        self.connection.execute("UPDATE core_schema_current SET revision=revision+1")
        with self.assertRaises(CoreStorageUnavailable), self.transactions.transaction() as scope:
            complete_profile_change(
                self.connection, "sqlite", change, transactions=self.transactions, scope=scope
            )
        self.assertEqual(self.head()["complete"], 0)

    def test_profile_completion_rechecks_canonical_migration_evidence(self):
        change = begin_profile_change(self.connection, "sqlite")
        self.connection.execute(
            "UPDATE kernel_migrations SET checksum=? WHERE version=?",
            ("d" * 64, load_migrations()[0].version),
        )
        with self.assertRaises(CoreStorageUnavailable), self.transactions.transaction() as scope:
            complete_profile_change(
                self.connection, "sqlite", change, transactions=self.transactions, scope=scope
            )
        self.assertEqual(self.head()["complete"], 0)

    def test_initial_grants_cannot_publish_readiness_before_canonical_initialization(self):
        from branespace.data_layer.sqlite.database.manager import connect_database

        path = self.path.with_name("uninitialized.sqlite3")
        with closing(connect_database(path)) as connection:
            run_migrations(connection, load_migrations())
            transactions = SQLiteUnitOfWork(connection)
            change = begin_profile_change(connection, "sqlite")
            self.assertIsNone(change)
            with transactions.transaction() as scope:
                self.assertIsNone(
                    complete_profile_change(
                        connection, "sqlite", change, transactions=transactions, scope=scope
                    )
                )
            self.assertEqual(
                tuple(
                    connection.execute(
                        "SELECT revision,complete FROM core_schema_current"
                    ).fetchone()
                ),
                (0, 0),
            )

    def test_mysql_recovery_selector_pins_json_type_collation(self):
        from branespace.data_layer.common.transactions.schema_current import maintenance

        initialization = self.connection.execute(
            "SELECT * FROM events WHERE id=?", (self.head()["initialization_event_id"],)
        ).fetchone()
        native = maintenance._native("sqlite")
        with (
            patch.object(maintenance, "_native", return_value=native),
            patch.object(maintenance, "_read", side_effect=((initialization,), ())) as read,
        ):
            current, providers = maintenance._sources(
                object(), "mysql", self.identity, initialization["id"]
            )
        self.assertEqual(current.id, initialization["id"])
        self.assertFalse(providers)
        self.assertIn(
            "(JSON_TYPE(JSON_EXTRACT(payload_json,'$.recovery')) COLLATE "
            "utf8mb4_0900_bin)='OBJECT'",
            read.call_args_list[1].args[2],
        )

    def test_durable_invalidation_and_atomic_caller_owned_rollback(self):
        before = self.head()
        with self.assertRaisesRegex(RuntimeError, "rollback"), self.transactions.transaction():
            self.assertEqual(invalidate(self.connection, "sqlite"), 2)
            self.assertEqual(self.head()["complete"], 0)
            raise RuntimeError("rollback")
        self.assertEqual(self.head(), before)
        self.assertEqual(invalidate(self.connection, "sqlite"), 2)
        with closing(connect_existing_database(self.path)) as independent:
            self.assertEqual(
                independent.execute("SELECT complete FROM core_schema_current").fetchone()[0], 0
            )
        with self.transactions.transaction() as scope:
            self.assertEqual(self.finish(scope), 3)
        self.assertEqual(self.head()["complete"], 1)

    def test_failing_ddl_retains_incomplete_before_dispatch(self):
        selected = (
            *load_migrations(),
            Migration("9999", "synthetic_failure", "CREATE TABLE broken ("),
        )
        with self.assertRaises(MigrationError):
            run_migrations(self.connection, selected)
        self.assertEqual(self.head()["complete"], 0)
        self.assertEqual(self.head()["revision"], 2)

    def test_canonical_admission_and_completion_rollback_together(self):
        before = self.head()
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.transactions.transaction() as scope,
        ):
            event = self.admission()
            self.finish(scope, event.id)
            self.assertEqual(self.head()["source_event_id"], event.id)
            raise RuntimeError("rollback")
        self.assertEqual(self.head(), before)
        self.assertIsNone(self.events.get_event(event.id))

    def test_old_source_and_cas_failure_cannot_publish_or_repair(self):
        before = self.head()
        with self.assertRaises(CoreStorageUnavailable), self.transactions.transaction() as scope:
            self.admission()
            self.finish(scope, before["source_event_id"])
        self.assertEqual(self.head(), before)
        with self.assertRaises(CoreStorageUnavailable), self.transactions.transaction() as scope:
            event = self.admission()
            with patch(
                "branespace.data_layer.common.transactions.schema_current.maintenance._write",
                return_value=0,
            ):
                self.finish(scope, event.id)
        self.assertIsNone(self.events.get_event(event.id))
        self.assertEqual(self.head(), before)

    def test_full_verification_rejects_corrupt_older_receipt(self):
        before = self.head()
        version = load_migrations()[0].version
        self.connection.execute(
            "UPDATE kernel_migrations SET checksum=? WHERE version=?", ("d" * 64, version)
        )
        invalidate(self.connection, "sqlite")
        with self.assertRaises(CoreStorageUnavailable), self.transactions.transaction() as scope:
            self.finish(scope, before["source_event_id"])
        self.assertEqual(self.head()["complete"], 0)

    def test_legacy_absence_is_permitted_only_before_selected_projection_exists(self):
        self.connection.execute("DROP TABLE core_schema_current")
        self.assertIsNone(invalidate(self.connection, "sqlite"))
        with self.assertRaises(CoreStorageUnavailable), self.transactions.transaction() as scope:
            self.finish(scope, str(uuid4()))

    def legacy_home(self):
        path = self.path.with_name("legacy.sqlite3")
        current = load_migrations()
        first_current = next(
            index for index, item in enumerate(current) if item.name.endswith("schema_current")
        )
        previous = current[:first_current]
        with (
            patch(
                "branespace.data_layer.sqlite.database.manager.load_migrations",
                return_value=previous,
            ),
            patch(
                "branespace.data_layer.sqlite.runtime.initialization.load_migrations",
                return_value=previous,
            ),
        ):
            SQLiteCoreStorageBootstrap(path).initialize(self.identity)
        return path, previous, current

    def test_initialized_legacy_home_forward_maintenance_publishes_complete_generation(self):
        from branespace.data_layer.sqlite.runtime.provider_selection import (
            maintain_personal_selection,
        )

        path, previous, current = self.legacy_home()
        with closing(connect_existing_database(path)) as connection:
            self.assertIsNone(
                connection.execute(
                    "SELECT name FROM sqlite_master WHERE name='core_schema_current'"
                ).fetchone()
            )
        before = CoreStorageRevision(self.identity, 1, "b" * 64, self.identity.bootstrap_digest)
        after = CoreStorageRevision(self.identity, 2, "c" * 64, "d" * 64)
        self.assertEqual(
            maintain_personal_selection(
                path, before=before, after=after, migration_digest=compiled_manifest(current).digest
            ),
            len(current) - len(previous),
        )
        with closing(connect_existing_database(path)) as connection:
            row = dict(connection.execute("SELECT * FROM core_schema_current").fetchone())
            event = SQLiteEventStore(connection).get_event(row["source_event_id"])
            self.assertEqual(row["complete"], 1)
            self.assertEqual(row["migration_digest"], compiled_manifest(current).digest)
            self.assertEqual(event.payload["binding_digest"], after.binding_digest)

    def test_lost_commit_ack_reconciles_exact_committed_head_without_republication(self):
        from contextlib import contextmanager

        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        transaction = self.transactions.transaction

        @contextmanager
        def lost_ack():
            with transaction() as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("synthetic lost completion acknowledgement")

        with self.assertRaises(TransactionCommitOutcomeUnknownError), lost_ack() as scope:
            event = self.admission()
            revision = self.finish(scope, event.id)
        committed = self.head()
        with transaction() as scope:
            self.assertEqual(self.finish(scope, event.id), revision)
        self.assertEqual(self.head(), committed)
        self.assertEqual(
            len(
                self.events.list_events_by_type(
                    event_types=(CORE_PROVIDER_ADMITTED_EVENT,), limit=2
                )
            ),
            1,
        )

    @staticmethod
    def transition(connection, identity, transactions, *, recovery=None):
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore
        from branespace.kernel.domain.substrate.storage import (
            CoreAnchorEnrollment,
            CoreHistoryTransition,
        )

        store = SQLiteHistoryStore(connection, transactions)
        with transactions.transaction() as scope:
            history = store.enroll_anchor(
                CoreAnchorEnrollment(identity, str(uuid4()), "e" * 64), scope=scope
            )
        head = connection.execute(
            "SELECT id,sequence FROM events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        transition = CoreHistoryTransition(
            identity,
            str(uuid4()),
            "f" * 64,
            history.history_id,
            0,
            history.history_id,
            head["id"],
            head["sequence"],
            str(uuid4()),
            2_000_000_001,
            "1" * 64,
            "2" * 64,
            "3" * 64,
            "4" * 64,
            "5" * 64,
            history.anchor_id,
            history.anchor_digest,
            recovery,
        )
        return store, history, transition

    def test_same_schema_restore_retains_schema_source_and_invalidates_old_history(self):
        from branespace.data_layer.sqlite.runtime.history import read_current_admission

        before = self.head()
        store, history, transition = self.transition(
            self.connection, self.identity, self.transactions
        )
        with self.transactions.transaction() as scope:
            restored = store.publish(transition, scope=scope)
        self.assertEqual(self.head(), before)
        with sqlite_read_snapshot(self.connection):
            with self.assertRaises(CoreStorageUnavailable):
                read_current_admission(self.connection, expected_history=history)
            self.assertEqual(
                read_current_admission(self.connection, expected_history=restored).history, restored
            )

    def test_initial_history_inspection_is_one_fresh_acquisition(self):
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
        from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        reader = SQLiteHistoryReader(self.connection, self.transactions)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            sqlite_read_snapshot(self.connection, transactions=self.transactions),
            meter.enabled(),
            meter.measure("history"),
        ):
            actual = reader.current()
        self.assertEqual(actual, CoreHistoryAdmission(self.identity, self.identity.history_id))
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"]["history"]["product"]["execute"], 1)

    def test_history_inspection_is_unpinned_and_independent_of_schema_readiness(self):
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader

        reader = SQLiteHistoryReader(self.connection, self.transactions)
        store, enrolled, transition = self.transition(
            self.connection, self.identity, self.transactions
        )
        self.assertEqual(reader.current(), enrolled)
        with self.assertRaises(CoreStorageUnavailable):
            reader.require_current(None)
        with self.transactions.transaction() as scope:
            restored = store.publish(transition, scope=scope)
        invalidate(self.connection, "sqlite")
        self.assertEqual(self.head()["complete"], 0)
        self.assertEqual(reader.current(), restored)
        self.assertEqual(reader.require_current(restored), restored)
        with self.assertRaises(CoreStorageUnavailable):
            reader.require_current(None)

    def test_history_identity_batch_retains_missing_and_duplicate_refusals(self):
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
        from branespace.kernel.domain.substrate.storage import CORE_STORE_INITIALIZED_EVENT

        reader = SQLiteHistoryReader(self.connection, self.transactions)
        expected = reader.current()
        for statement, parameters in (
            ("DELETE FROM core_bootstrap_receipt", ()),
            ("UPDATE core_bootstrap_receipt SET schema_checksum=?", ("0" * 64,)),
            (
                "UPDATE events SET event_type='fixture.other' WHERE event_type=?",
                (CORE_STORE_INITIALIZED_EVENT,),
            ),
            (
                "INSERT INTO events(id,event_type,actor_id,source,payload_json,created_at) "
                "SELECT ?,event_type,actor_id,source,payload_json,created_at FROM events "
                "WHERE event_type=?",
                (str(uuid4()), CORE_STORE_INITIALIZED_EVENT),
            ),
        ):
            with self.subTest(statement=statement):
                with (
                    self.assertRaisesRegex(RuntimeError, "undo corruption"),
                    self.transactions.transaction(),
                ):
                    # Disposable metadata faults and trigger changes roll back together.
                    for row in self.connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='trigger'"
                    ).fetchall():
                        self.connection.execute('DROP TRIGGER "' + row[0].replace('"', '""') + '"')
                    self.connection.execute(statement, parameters)
                    with self.assertRaises(CoreStorageUnavailable):
                        reader.current()
                    raise RuntimeError("undo corruption")
                self.assertEqual(reader.current(), expected)

    def test_history_heads_do_not_walk_unrelated_events(self):
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore

        store = SQLiteHistoryStore(self.connection, self.transactions)

        def measured(cutoff):
            # Warm SQLite's statement/schema setup; count actual VM instructions,
            # including fetched rows, rather than asserting a query-plan string.
            store._heads(cutoff)
            steps = 0

            def progress():
                nonlocal steps
                steps += 1
                return 0

            self.connection.set_progress_handler(progress, 1)
            try:
                anchors, transitions, projection = store._heads(cutoff)
                self.assertGreater(steps, 0)
                return (anchors, transitions, dict(projection)), steps
            finally:
                self.connection.set_progress_handler(None, 0)

        for enrolled in (False, True):
            if enrolled:
                store, _, transition = self.transition(
                    self.connection, self.identity, self.transactions
                )
                with self.transactions.transaction() as scope:
                    store.publish(transition, scope=scope)
                cutoff = transition.backup_event_sequence
            else:
                cutoff = 1
            expected = [store._inspect(at_sequence=value) for value in (None, cutoff)]
            before = [measured(value) for value in (None, cutoff)]
            with self.transactions.transaction():
                self.connection.executemany(
                    "INSERT INTO events(id,event_type,actor_id,source,payload_json) "
                    "VALUES (?,'fixture.unrelated','fixture','fixture','{}')",
                    ((str(uuid4()),) for _ in range(4096)),
                )
            for index, value in enumerate((None, cutoff)):
                with self.subTest(enrolled=enrolled, cutoff=value):
                    actual, steps = measured(value)
                    self.assertEqual(actual, before[index][0])
                    self.assertEqual(store._inspect(at_sequence=value), expected[index])
                    # A few extra indexed lookup instructions are permitted;
                    # scanning 4,096 unrelated records is not.
                    self.assertLessEqual(steps, before[index][1] + 64)

    def test_forward_schema_restore_completes_only_with_its_recovery_event(self):
        from branespace.data_layer.sqlite.runtime.history import read_current_admission
        from branespace.kernel.domain.substrate.storage import CoreStorageRecovery

        path, previous, current = self.legacy_home()
        with closing(connect_existing_database(path)) as connection:
            owner = SQLiteUnitOfWork(connection)
            source = CoreStorageRevision(self.identity, 1, "b" * 64, self.identity.bootstrap_digest)
            target = CoreStorageRevision(self.identity, 2, "c" * 64, "d" * 64)
            recovery = CoreStorageRecovery(
                source,
                target,
                "2" * 64,
                compiled_manifest(current).digest,
                "forward_schema.v1",
                compiled_manifest(previous).digest,
                "6" * 64,
                "7" * 64,
                "8" * 64,
                "synthetic-forward-transform-v1",
            )
            # The source backup already contained its anchor. Today's fixture
            # writer uses a command view that didn't exist in that schema.
            # Use it only to populate the historical rows, then restore the
            # exact source schema before applying its recorded migration path.
            command = next(item for item in current if item.name == "relation_projection_batch")
            connection.executescript(command.sql)
            store, history, transition = self.transition(
                connection, self.identity, owner, recovery=recovery
            )
            connection.execute("DROP VIEW relation_projection_batches")
            run_migrations(connection, current)
            self.assertEqual(
                connection.execute("SELECT complete FROM core_schema_current").fetchone()[0], 0
            )
            with owner.transaction() as scope:
                restored = store.publish(transition, scope=scope)
            row = dict(connection.execute("SELECT * FROM core_schema_current").fetchone())
            self.assertEqual(row["complete"], 1)
            self.assertEqual(row["source_event_id"], restored.transition_event_id)
            with sqlite_read_snapshot(connection):
                observed = read_current_admission(
                    connection, expected_history=restored, expected_revision=target
                )
            self.assertEqual(observed.history, restored)
