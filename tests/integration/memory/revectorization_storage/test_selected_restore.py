"""Actual archive replacement preserves selected Memory state without effect replay."""

import importlib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.backups.commands import create_node_snapshot, restore_node_snapshot
from branespace.app.services.backups.queries import verify_node_snapshot
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture

from .selected_restore_facts import MemoryRestoreFacts
from .selected_restore_fixture import (
    native_export,
    native_replacement,
    native_retention,
    pin_disposable_schema,
)


class MemoryNativeRestoreContract(MemoryRestoreFacts):
    def setUp(self):
        super().setUp()
        pin_disposable_schema(self, self.engine)

    def test_exact_corpus_rebuilds_and_tombstones_survive_replacement(self):
        history = self.enroll()
        provider = self.provider(history)
        namespace = self.bound_namespace(history)
        cases = self.seed(provider)
        expected = self.read_facts(provider, cases)
        old_session = self.enterContext(provider.session())
        departed = namespace.drain()
        path = self.directory / "backup"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            artifact = native_export(self, snapshot, path)
        names = {name.lower(): count for name, count in artifact.fingerprint.table_counts}
        self.assertEqual(len([name for name in names if name.startswith("memory_corpus_")]), 12)
        self.assertEqual(names["memory_corpus_rebuilds"], 4)
        self.assertEqual(names["memory_corpus_tombstones"], 4)
        self.assertEqual(names["memory_corpus_write_fences"], 2)
        namespace.resume_after_drain()
        self.advance_after_backup(provider, cases)
        departed = namespace.drain()
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            safety = native_export(self, snapshot, self.directory / "safety")
            retention = native_retention(self, snapshot, artifact)
        self.assertNotEqual(safety.fingerprint.rows_digest, artifact.fingerprint.rows_digest)
        reviewed = {item.record_id for item in retention.review if item.kind == "job"}
        self.assertEqual({case[-1].job_id for case in cases}, reviewed)
        for facts, _, _, _, _ in cases:
            for item in facts[3]:
                self.assertNotIn(item.proposition.encode(), retention.to_bytes())
        transition = replace(
            self.transition(history, departed),
            backup_event_id=artifact.fingerprint.event_id,
            backup_event_sequence=artifact.fingerprint.event_sequence,
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
            tail_digest=retention.tail_digest,
            review_digest=retention.review_digest,
            exclusions_digest=retention.exclusions_digest,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with lease.snapshot(timeout=300) as current_snapshot:
                before_bad_archive = current_snapshot.fingerprint()
            with (
                self.assertRaises(CoreStorageUnavailable),
                native_replacement(self, lease, path, artifact, digest="0" * 64),
            ):
                self.fail("Corrupt archive reached replacement")
            with lease.snapshot(timeout=300) as current_snapshot:
                self.assertEqual(current_snapshot.fingerprint(), before_bad_archive)
            with native_replacement(self, lease, path, artifact) as replacement:
                self.assertEqual(replacement.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        self.assertNotEqual(current.history_id, history.history_id)
        restored = self.provider(current)
        self.assertEqual(self.read_facts(restored, cases), expected)
        with self.assertRaises(CoreStorageUnavailable), provider.session():
            self.fail("Departed provider reopened after restoration")
        with self.assertRaises(CoreStorageUnavailable), old_session.transaction():
            self.fail("Already-open departed provider obtained a writer")
        with self.assertRaises(CoreStorageUnavailable), old_session.read_snapshot():
            self.fail("Already-open departed provider obtained a snapshot")
        self.resume_restored_build(restored, cases)

    def test_supported_value_type_does_not_admit_unexpected_schema(self):
        # Admitting binary/text value encodings does not admit unknown columns.
        package = "branespace.data_layer." + self.engine + ".database"
        native = importlib.import_module(package + ".connection")
        catalog = importlib.import_module(package + ".catalog")
        statements = {
            "postgresql": "ALTER TABLE memory_corpus_vectors ADD unexpected BYTEA",
            "oracle": "ALTER TABLE memory_corpus_vectors ADD unexpected RAW(4)",
            "mysql": "ALTER TABLE memory_corpus_vectors ADD unexpected BLOB",
            "sqlserver": "ALTER TABLE memory_corpus_vectors ADD unexpected VARBINARY(4)",
        }
        with native.open_connection(self.operator) as connection:
            if self.engine == "postgresql":
                connection.execute(statements[self.engine])
            else:
                with connection.cursor() as cursor:
                    cursor.execute(statements[self.engine])
            with self.assertRaises(CoreStorageUnavailable):
                catalog.require_catalog(connection)


class PostgreSQLMemoryRestoreTests(MemoryNativeRestoreContract, PostgreSQLRestoreFixture):
    engine = "postgresql"


class OracleMemoryRestoreTests(MemoryNativeRestoreContract, OracleRestoreFixture):
    engine = "oracle"


class MySQLMemoryRestoreTests(MemoryNativeRestoreContract, MySQLRestoreFixture):
    engine = "mysql"


class SQLServerMemoryRestoreTests(MemoryNativeRestoreContract, SQLServerRestoreFixture):
    engine = "sqlserver"


class SQLiteMemorySnapshotTests(MemoryRestoreFacts, unittest.TestCase):
    def test_exact_corpus_and_unfinished_rebuild_survive_one_database_snapshot(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = directory / "home"
        initialize_selected_core(home)
        provider = self.enterContext(select_core_storage(home)).conversation_storage()
        cases = self.seed(provider)
        expected = self.read_facts(provider, cases)
        destination = directory / "snapshot"
        create_node_snapshot(app_home=home, destination=destination, node_is_stopped=True)
        inspection = verify_node_snapshot(destination)
        self.assertEqual(
            [value.path for value in inspection.databases], ["data/branespace.sqlite3"]
        )
        self.advance_after_backup(provider, cases)
        target = directory / "restored"
        restore_node_snapshot(snapshot_path=destination, app_home=target)
        restored = self.enterContext(select_core_storage(target)).conversation_storage()
        self.assertEqual(self.read_facts(restored, cases), expected)
        self.assertFalse((target / "data/plugins").exists())
        self.resume_restored_build(restored, cases)
