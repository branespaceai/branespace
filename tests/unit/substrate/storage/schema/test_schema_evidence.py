"""Current schema proof validates exact canonical coordinates without history I/O."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

from branespace.data_layer.common.transactions.schema_current import (
    compiled_manifest,
    require_schema_current,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import (
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CORE_STORE_INITIALIZED_EVENT,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)


class CurrentSchemaEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.manifest = compiled_manifest(
            (
                SimpleNamespace(version="0001", name="initial", checksum="a" * 64),
                SimpleNamespace(version="0002", name="current", checksum="b" * 64),
            )
        )
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "c" * 64)
        self.initial = Event(
            2,
            str(uuid4()),
            CORE_STORE_INITIALIZED_EVENT,
            "local.node.operator",
            CORE_STORE_EVENT_SOURCE,
            self.identity.to_payload(),
            "2026-10-27T00:00:00Z",
        )
        revision = CoreStorageRevision(self.identity, 2, "d" * 64, "e" * 64)
        self.provider = Event(
            4,
            str(uuid4()),
            CORE_PROVIDER_ADMITTED_EVENT,
            "local.node.operator",
            CORE_STORE_EVENT_SOURCE,
            {
                **revision.to_payload(),
                "previous_binding_digest": "c" * 64,
                "migration_digest": self.manifest.digest,
            },
            "2026-10-27T00:00:00Z",
        )
        self.head = dict(
            singleton=1,
            format_version=1,
            revision=2,
            complete=1,
            store_id=self.identity.store_id,
            initialization_event_id=self.initial.id,
            source_event_id=self.provider.id,
            migration_digest=self.manifest.digest,
            migration_count=self.manifest.count,
            terminal_version=self.manifest.terminal_version,
            terminal_checksum=self.manifest.terminal_checksum,
        )
        self.terminal = dict(
            version=self.manifest.terminal_version,
            name=self.manifest.terminal_name,
            checksum=self.manifest.terminal_checksum,
            outcome="applied",
        )

    def require(self, *, head=None, terminal=None, provider=True, initialization=None):
        require_schema_current(
            self.head if head is None else head,
            self.terminal if terminal is None else terminal,
            manifest=self.manifest,
            identity=self.identity,
            initialization=self.initial if initialization is None else initialization,
            provider=self.provider if provider is True else provider,
        )

    def test_current_admission_and_initialization_have_separate_exact_sources(self):
        self.require()
        self.require(head=dict(self.head, source_event_id=self.initial.id), provider=None)
        with self.assertRaises(CoreStorageUnavailable):
            self.require(head=dict(self.head, source_event_id=self.initial.id))
        with self.assertRaises(CoreStorageUnavailable):
            self.require(provider=None)

    def test_missing_incomplete_foreign_or_forged_current_coordinates_reject(self):
        for key, value in (
            ("singleton", 2),
            ("format_version", 2),
            ("revision", 0),
            ("revision", True),
            ("complete", 0),
            ("complete", True),
            ("store_id", str(uuid4())),
            ("initialization_event_id", str(uuid4())),
            ("source_event_id", str(uuid4())),
            ("migration_digest", "f" * 64),
            ("migration_count", 1),
            ("migration_count", True),
            ("terminal_version", "0001"),
            ("terminal_checksum", "f" * 64),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(CoreStorageUnavailable):
                self.require(head=dict(self.head, **{key: value}))
        for key in self.head:
            missing = dict(self.head)
            missing.pop(key)
            with self.subTest(missing=key), self.assertRaises(CoreStorageUnavailable):
                self.require(head=missing)

    def test_terminal_receipt_is_exact_and_applied(self):
        for key, value in (
            ("version", "wrong"),
            ("name", "wrong"),
            ("checksum", "f" * 64),
            ("outcome", "started"),
        ):
            with self.subTest(key=key), self.assertRaises(CoreStorageUnavailable):
                self.require(terminal=dict(self.terminal, **{key: value}))
        with self.assertRaises(CoreStorageUnavailable):
            self.require(terminal={})

    def test_canonical_source_provenance_identity_and_manifest_are_required(self):
        other = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "c" * 64)
        for provider in (
            replace(self.provider, actor_id="plugin"),
            replace(self.provider, source="plugin"),
            replace(self.provider, event_type="other"),
            replace(self.provider, sequence=1),
            replace(
                self.provider, payload=dict(self.provider.payload, identity=other.to_payload())
            ),
            replace(self.provider, payload=dict(self.provider.payload, migration_digest="f" * 64)),
            replace(self.provider, payload=dict(self.provider.payload, revision=1)),
            replace(
                self.provider,
                payload=dict(self.provider.payload, previous_binding_digest="invalid"),
            ),
        ):
            with (
                self.subTest(provider=provider.event_type),
                self.assertRaises(CoreStorageUnavailable),
            ):
                self.require(provider=provider)
        with self.assertRaises(CoreStorageUnavailable):
            self.require(initialization=replace(self.initial, payload=other.to_payload()))


class SQLiteCurrentSchemaReadTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        from branespace.data_layer.sqlite.database.manager import connect_database
        from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap

        directory = tempfile.TemporaryDirectory(prefix="brane-schema-current-")
        self.addCleanup(directory.cleanup)
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        self.bootstrap = SQLiteCoreStorageBootstrap(Path(directory.name) / "core.sqlite3")
        self.bootstrap.initialize(self.identity)
        self.connection = connect_database(self.bootstrap.path)
        self.addCleanup(self.connection.close)

    def current(self):
        from contextlib import nullcontext

        from branespace.data_layer.sqlite.runtime.history import read_current_admission
        from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot

        with (
            nullcontext()
            if self.connection.in_transaction
            else sqlite_read_snapshot(self.connection)
        ):
            return read_current_admission(self.connection, expected_identity=self.identity)

    def test_historical_receipt_corruption_is_owned_by_full_audit(self):
        before = self.current()
        self.connection.execute(
            "UPDATE kernel_migrations SET checksum=? WHERE version="
            "(SELECT version FROM kernel_migrations ORDER BY version LIMIT 1)",
            ("f" * 64,),
        )
        self.assertEqual(self.current(), before)
        with self.assertRaises(CoreStorageUnavailable):
            self.bootstrap.require_ready(self.identity)

    def test_missing_incomplete_and_wrong_terminal_evidence_never_repairs_on_read(self):
        self.current()
        for mutation in (
            "UPDATE core_schema_current SET complete=0",
            "UPDATE kernel_migrations SET checksum='" + "f" * 64 + "' WHERE version="
            "(SELECT terminal_version FROM core_schema_current WHERE singleton=1)",
            "UPDATE core_schema_current SET source_event_id="
            "(SELECT id FROM events ORDER BY sequence LIMIT 1)",
            "DELETE FROM core_schema_current",
        ):
            with self.subTest(mutation=mutation):
                self.connection.execute("BEGIN")
                self.connection.execute(mutation)
                statements = []
                self.connection.set_trace_callback(statements.append)
                try:
                    with self.assertRaises(CoreStorageUnavailable):
                        self.current()
                    self.assertFalse(
                        any(
                            sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
                            for sql in statements
                        )
                    )
                finally:
                    self.connection.set_trace_callback(None)
                    self.connection.execute("ROLLBACK")

    def test_current_receipt_query_work_does_not_expand_with_unreferenced_old_rows(self):
        def work():
            steps, statements = [0], []
            self.connection.set_progress_handler(lambda: steps.__setitem__(0, steps[0] + 1) or 0, 1)
            self.connection.set_trace_callback(statements.append)
            try:
                observed = self.current()
            finally:
                self.connection.set_progress_handler(None, 0)
                self.connection.set_trace_callback(None)
            return (
                observed,
                steps[0],
                sum(sql.lstrip().upper().startswith(("SELECT", "WITH")) for sql in statements),
            )

        expected, baseline, reads = work()
        self.assertEqual(reads, 1)
        # Direct synthetic legacy rows deliberately bypass operator publication.
        # The full audit owns these inconsistent historical receipts; the current
        # proof only fetches its exact terminal coordinate, regardless of volume.
        for size in (1, 10, 100, 1000):
            self.connection.executemany(
                "INSERT INTO kernel_migrations(version,name,checksum) VALUES (?,?,?)",
                [(f"synthetic_{size}_{n}", "historical fixture", "b" * 64) for n in range(size)],
            )
            observed, steps, reads = work()
            self.assertEqual(observed, expected)
            self.assertEqual(reads, 1)
            self.assertLessEqual(steps, baseline + 40)
        with self.assertRaises(CoreStorageUnavailable):
            self.bootstrap.require_ready(self.identity)
