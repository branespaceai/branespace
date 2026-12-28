"""Native personal capture only; no managed conversion or production recovery claim."""

import hashlib
import json
import os
import struct
import tempfile
import time
import unittest
from dataclasses import replace
from importlib import resources
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from psycopg import sql
from psycopg.errors import LockNotAvailable

from branespace.data_layer.postgresql.database.archive_envelope import unpack
from branespace.data_layer.postgresql.database.catalog import (
    catalog_profile,
    read_catalog,
    require_catalog,
)
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.native_tools import normalized_archive_roster
from branespace.data_layer.postgresql.database.schema import _initialization_lock
from branespace.data_layer.postgresql.runtime.personal import (
    PostgreSQLPersonalCoreBackup,
    PostgreSQLPersonalCoreStorageBootstrap,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreStorageRevision,
    CoreStorageUnavailable,
    storage_payload_digest,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.memory.operations.native_vectors.postgresql_fixture import (
    PostgreSQLMemoryFixture,
)
from tests.integration.substrate.restore.native import test_record_objects as record_fixtures
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.native_vectors.fixture import VectorContainerTools


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_CONTAINER"), "owned native PostgreSQL fixture required"
)
class PersonalPostgreSQLBackupTests(PostgreSQLRestoreFixture):
    def prepare_namespace(self):
        PostgreSQLPersonalCoreStorageBootstrap(self.operator, self.runtime).initialize(
            self.identity
        )

    def setUp(self):
        super().setUp()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.archive = self.root / "core.dump"
        self.revision = CoreStorageRevision(
            self.identity, 1, "2" * 64, self.identity.bootstrap_digest
        )
        self.backup = PostgreSQLPersonalCoreBackup(self.operator, self.runtime, self.revision)
        self.tools = VectorContainerTools(self.operator)
        self.enterContext(patch.object(self.backup, "_tools", return_value=self.tools))

    def capture(self, history, path=None):
        return self.backup.capture(
            expected_history=history,
            native_tool_directory=Path("/native/tools"),
            archive_path=self.archive if path is None else path,
        )

    def test_personal_schema_has_its_own_exact_profile(self):
        with open_connection(self.operator) as connection:
            actual = catalog_profile(read_catalog(connection))
            expected = json.loads(
                resources.files("branespace.data_layer.postgresql.database")
                .joinpath("fingerprint_profile.json")
                .read_text()
            )["personal"]
            self.assertEqual(actual, expected)
            self.assertFalse(any(name.startswith("managed_namespace") for name in actual["tables"]))
            require_catalog(connection, profile="personal")
            with self.assertRaises(CoreStorageUnavailable):
                require_catalog(connection)
            with self.assertRaises(CoreStorageUnavailable):
                require_catalog(connection, profile="arbitrary")

    def test_capture_keeps_exact_personal_identity_native_bytes_and_writer_exclusion(self):
        history = self.backup.enroll_anchor(self.enrollment)
        self.assertEqual(self.backup.enroll_anchor(self.enrollment), history)
        with self.provider(history).session() as session, session.transaction():
            session.events.append(
                event_type="test.personal.backup",
                source="test",
                actor_id=None,
                payload={"text": "exact synthetic personal data"},
            )
        with self.capture(history) as captured:
            self.assertEqual(captured.fingerprint.history, history)
            self.assertEqual(captured.fingerprint.history.identity, self.identity)
            self.assertEqual(
                hashlib.sha256(self.archive.read_bytes()).hexdigest(), captured.archive_digest
            )
            self.assertEqual(self.archive.stat().st_mode & 0o777, 0o600)
            self.assertFalse(
                any(
                    name.startswith("managed_namespace")
                    for name, _ in captured.fingerprint.table_counts
                )
            )
            with (
                open_connection(self.runtime) as other,
                self.assertRaises(LockNotAvailable),
                other.transaction(),
            ):
                other.execute(
                    "SELECT singleton FROM core_write_serialization WHERE singleton=1 FOR UPDATE NOWAIT"
                )
            with (
                open_connection(self.operator) as other,
                self.assertRaises(ConversationStorageError),
                _initialization_lock(other, self.operator.namespace, shared=True),
            ):
                self.fail("online schema preparation crossed personal backup custody")
            with self.archive.open("rb") as source, tempfile.TemporaryFile(buffering=0) as native:
                self.assertEqual(
                    unpack(source, native, time.monotonic() + 10),
                    {"native_vectors": [], "record_fields": []},
                )
                raw = self.tools._run(
                    "pg_restore", ["--list"], source=native, deadline=time.monotonic() + 10
                )
            roster = normalized_archive_roster(raw, self.operator.namespace)
            expected = json.loads(
                resources.files("branespace.data_layer.postgresql.database")
                .joinpath("archive_profile.json")
                .read_text()
            )["personal"]
            self.assertEqual(expected["object_count"], len(roster))
            self.assertEqual(expected["roster_digest"], storage_payload_digest(roster))
        with self.provider(history).session() as session, session.transaction():
            session.events.append(
                event_type="test.personal.after_capture", source="test", actor_id=None, payload={}
            )

    def test_native_readback_of_archive_in_an_owned_disposable_database(self):
        history = self.backup.enroll_anchor(self.enrollment)
        with self.provider(history).session() as session, session.transaction():
            session.events.append(
                event_type="test.backup.readback",
                source="test",
                actor_id=None,
                payload={"value": 42},
            )
        with self.capture(history) as captured:
            pass
        self.assert_native_readback(captured)

    def assert_native_readback(self, captured):
        expected = captured.fingerprint
        history = expected.history
        database = "backup_readback_" + uuid4().hex
        with open_connection(self.operator) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            destination = replace(self.operator, database=database)
            tools = VectorContainerTools(destination)
            with self.archive.open("rb") as source, tempfile.TemporaryFile(buffering=0) as native:
                manifest = unpack(source, native, time.monotonic() + 10)
                if manifest["native_vectors"]:
                    # Fixture dependency in the separate disposable database.
                    # Production extension admission remains a distinct boundary.
                    with open_connection(destination, namespace_required=False) as connection:
                        connection.execute(
                            sql.SQL("ALTER SCHEMA public OWNER TO {}").format(
                                sql.Identifier(destination.user)
                            )
                        )
                        connection.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
                        connection.execute(
                            "CREATE EXTENSION vector WITH SCHEMA public VERSION '0.8.7'"
                        )
                tools._run(
                    "pg_restore",
                    [
                        "--exit-on-error",
                        "--single-transaction",
                        "--no-owner",
                        "--no-acl",
                        "--dbname=" + database,
                    ],
                    source=native,
                    deadline=time.monotonic() + 30,
                )
            # Native archive ACLs are deliberately omitted. The test-only readback
            # reapplies the exact observed grants carried by the verified envelope.
            with open_connection(destination) as connection, connection.transaction():
                for obj in manifest["native_vectors"]:
                    if obj["granted"]:
                        connection.execute(
                            sql.SQL("GRANT SELECT,INSERT,DELETE ON {} TO {}").format(
                                sql.Identifier(obj["table"]), sql.Identifier(obj["runtime_user"])
                            )
                        )
                for obj in manifest["record_fields"]:
                    connection.execute(
                        sql.SQL("GRANT SELECT,INSERT ON {} TO {}").format(
                            sql.SQL(",").join(map(sql.Identifier, obj["tables"])),
                            sql.Identifier(obj["runtime_user"]),
                        )
                    )
            readback = PostgreSQLPersonalCoreBackup(
                destination, replace(self.runtime, database=database), self.revision
            )
            with (
                patch.object(readback, "_tools", return_value=tools),
                readback.capture(
                    expected_history=history,
                    native_tool_directory=Path("/native/tools"),
                    archive_path=self.archive.parent / "readback.dump",
                ) as observed,
            ):
                self.assertEqual(observed.fingerprint, expected)
        finally:
            with open_connection(self.operator) as connection:
                connection.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database))
                )

    def test_active_writer_and_schema_maintenance_refuse_before_archive_creation(self):
        history = self.backup.enroll_anchor(self.enrollment)
        with (
            open_connection(self.runtime) as connection,
            PostgreSQLUnitOfWork(connection).transaction(),
        ):
            with self.assertRaises(ConversationStorageError), self.capture(history):
                self.fail("live writer admitted")
            self.assertFalse(self.archive.exists())
        with (
            open_connection(self.operator) as connection,
            _initialization_lock(connection, self.operator.namespace),
        ):
            with self.assertRaises(ConversationStorageError), self.capture(history):
                self.fail("maintenance overlap admitted")
            self.assertFalse(self.archive.exists())

    def test_wrong_revision_history_or_managed_namespace_never_creates_archive(self):
        history = self.backup.enroll_anchor(self.enrollment)
        wrong = replace(history, anchor_digest="9" * 64)
        with self.assertRaises(CoreStorageUnavailable), self.capture(wrong):
            self.fail("wrong history admitted")
        with (
            patch.object(self.backup, "_revision", replace(self.revision, revision=2)),
            self.assertRaises(CoreStorageUnavailable),
            self.capture(history),
        ):
            self.fail("wrong provider revision admitted")
        self.bound_namespace(history).provision()
        with self.assertRaisesRegex(CoreStorageUnavailable, "Managed Core"), self.capture(history):
            self.fail("managed namespace admitted as personal")
        self.assertFalse(self.archive.exists())

    def test_changed_schema_and_existing_output_are_not_repaired_implicitly(self):
        history = self.backup.enroll_anchor(self.enrollment)
        with open_connection(self.operator) as connection:
            connection.execute("CREATE TABLE unexpected_extra (value TEXT PRIMARY KEY)")
        with self.assertRaises(CoreStorageUnavailable), self.capture(history):
            self.fail("extra table admitted")
        self.assertFalse(self.archive.exists())
        with open_connection(self.operator) as connection:
            connection.execute("DROP TABLE unexpected_extra")
        self.archive.write_bytes(b"retained incomplete output")
        self.archive.chmod(0o600)
        with self.assertRaises(CoreStorageUnavailable), self.capture(history):
            self.fail("existing archive overwritten")
        self.assertEqual(self.archive.read_bytes(), b"retained incomplete output")

    def test_lost_native_exclusion_cannot_finish_capture(self):
        from branespace.data_layer.postgresql.runtime.personal import _PersonalCaptureLease

        history = self.backup.enroll_anchor(self.enrollment)
        original = _PersonalCaptureLease._require_open
        observed = []

        def inspect(lease):
            observed[:] = [lease._control.info.backend_pid]
            return original(lease)

        with (
            patch.object(_PersonalCaptureLease, "_require_open", inspect),
            self.assertRaises((CoreStorageUnavailable, ConversationStorageError)),
            self.capture(history),
            open_connection(self.operator) as connection,
        ):
            self.assertTrue(
                connection.execute(
                    "SELECT pg_terminate_backend(%s) AS stopped", (observed[0],)
                ).fetchone()["stopped"]
            )
        # Failed capture leaves its input for explicit inspection, not overwrite.
        self.assertTrue(self.archive.is_file())
        with self.assertRaises(CoreStorageUnavailable), self.capture(history):
            self.fail("an interrupted output was implicitly reused")

    def test_foreign_anchor_or_unenrolled_capture_cannot_write(self):
        with self.assertRaises(CoreStorageUnavailable):
            self.backup.enroll_anchor(
                replace(self.enrollment, identity=replace(self.identity, store_id=str(uuid4())))
            )
        initial = self.provider().session(readonly=True)
        with initial as session, session.read_snapshot():
            history = session.history.current()
        with self.assertRaises(CoreStorageUnavailable), self.capture(history):
            self.fail("unenrolled history captured")
        self.assertFalse(self.archive.exists())
        with self.assertRaises(CoreStorageUnavailable):
            PostgreSQLPersonalCoreBackup._tools(Path("relative-tools"))


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_CONTAINER"), "owned native PostgreSQL fixture required"
)
class PersonalPostgreSQLVectorBackupTests(PostgreSQLMemoryFixture, unittest.TestCase):
    assert_native_readback = PersonalPostgreSQLBackupTests.assert_native_readback

    def test_native_vector_bytes_survive_personal_capture_and_readback(self):
        request, items, _ = self.initial_request()
        self.provisioner.prepare_initial_layout(request)
        # Include negative zero and a subnormal, not just approximate float equality.
        raw = struct.pack("<768I", 0x3F800000, 0x80000000, 0x00000001, *([0] * 765))
        items = tuple(replace(item, vector_f32le=raw) for item in items)
        self.retain_initial(request, items)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.archive = self.root / "vectors.dump"
        backup = PostgreSQLPersonalCoreBackup(self.operator, self.runtime, self.revision)
        history = backup.enroll_anchor(
            CoreAnchorEnrollment(self.initialization_identity, str(uuid4()), "8" * 64)
        )
        with (
            patch.object(backup, "_tools", return_value=VectorContainerTools(self.operator)),
            backup.capture(
                expected_history=history,
                native_tool_directory=Path("/native/tools"),
                archive_path=self.archive,
            ) as captured,
        ):
            with self.archive.open("rb") as source, tempfile.TemporaryFile(buffering=0) as native:
                manifest = unpack(source, native, time.monotonic() + 10)
            self.assertEqual(len(manifest["native_vectors"]), 1)
            self.assertEqual(manifest["native_vectors"][0]["dimensions"], 768)
            self.assertEqual(manifest["record_fields"], [])
        self.assert_native_readback(captured)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_CONTAINER"), "owned native PostgreSQL fixture required"
)
class PersonalPostgreSQLRecordBackupTests(PostgreSQLRestoreFixture):
    arrange = record_fixtures.PostgreSQLRecordObjectBackupTests.arrange
    prepare = record_fixtures.PostgreSQLRecordObjectBackupTests.prepare
    create = record_fixtures.PostgreSQLRecordObjectBackupTests.create
    send = record_fixtures.PostgreSQLRecordObjectBackupTests.send
    current = record_fixtures.PostgreSQLRecordObjectBackupTests.current
    record_versions = record_fixtures.PostgreSQLRecordObjectBackupTests.record_versions
    prepare_namespace = PersonalPostgreSQLBackupTests.prepare_namespace
    assert_native_readback = PersonalPostgreSQLBackupTests.assert_native_readback

    def prepare_record_schema(self):
        from branespace.app.runtime.plugins.sources import (
            discover_activation_manifest_candidates,
            discover_source_plugins,
        )
        from branespace.app.services.extensions.management.lifecycle.commands import (
            activation_runtime_artifact_phase_result,
        )
        from branespace.data_layer.postgresql.extensions.record_preparation import (
            PostgreSQLRecordSchemaMaintenance,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.services.extensions.plugins.activation import (
            activation_candidate_for,
            manifest_contract_digest,
        )
        from tests.integration.domain_records.test_domain_record_commands import PLUGIN_ID

        candidates = discover_activation_manifest_candidates(discover_source_plugins((self.root,)))
        manifest = activation_candidate_for(PLUGIN_ID, candidates).manifest
        phase = activation_runtime_artifact_phase_result(
            app_home=self.home, plugin_id=manifest.id, activation_candidates=candidates
        )
        PostgreSQLRecordSchemaMaintenance(self.operator, self.runtime, self.revision).prepare(
            RecordSchemaRequest(
                manifest.id,
                manifest.version,
                manifest_contract_digest(manifest),
                phase.runtime_artifact_revision,
                manifest.domain_record_types,
            )
        )

    def test_plugin_records_and_history_survive_personal_native_readback(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "home"
        self.revision = CoreStorageRevision(
            self.identity, 1, "2" * 64, self.identity.bootstrap_digest
        )
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            initial_history = session.history.current()
        self.storage = self.provider(initial_history)
        self.prepare()
        first, current = self.record_versions()
        self.assertNotEqual(first.current_version_brane_id, current.current_version_brane_id)
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.archive = directory / "records.dump"
        backup = PostgreSQLPersonalCoreBackup(self.operator, self.runtime, self.revision)
        history = backup.enroll_anchor(self.enrollment)
        with (
            patch.object(backup, "_tools", return_value=VectorContainerTools(self.operator)),
            backup.capture(
                expected_history=history,
                native_tool_directory=Path("/native/tools"),
                archive_path=self.archive,
            ) as captured,
        ):
            self.assertEqual(captured.object_roster, ())
            self.assertTrue(
                any(name.startswith("dr_") for name, _ in captured.fingerprint.table_counts)
            )
            with self.archive.open("rb") as source, tempfile.TemporaryFile(buffering=0) as native:
                manifest = unpack(source, native, time.monotonic() + 10)
            self.assertEqual(len(manifest["record_fields"]), 1)
        self.assert_native_readback(captured)
