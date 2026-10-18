"""Personal owner composition keeps native DB, physical files and completion together."""

import hashlib
import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage import backup_archive as archive
from branespace.app.runtime.storage.backup_configuration import verify_configuration
from branespace.app.runtime.storage.backup_objects import restore_objects
from branespace.app.services.backups import personal
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage import history
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectNotFoundError
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreRestoreRetention,
    CoreStorageFingerprint,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.substrate.namespace import CapturedCoreBackup
from tests.integration.substrate.restore.custody import test_backup_configuration as configurations


class SyntheticBackupPort:
    """Typed test port; native database coverage is separate below."""

    def __init__(self, roster):
        self.roster = roster
        self.enrollments = []
        self.before = lambda: None
        self.after = lambda: None
        self.active = False
        self.fail_enrollment = False
        self.bad_capture = False

    def enroll_anchor(self, enrollment):
        self.enrollments.append(enrollment)
        if self.fail_enrollment:
            self.fail_enrollment = False
            raise CoreStorageUnavailable("Synthetic lost enrollment acknowledgement.")
        return CoreHistoryAdmission(
            enrollment.identity,
            enrollment.identity.history_id,
            anchor_id=enrollment.anchor_id,
            anchor_digest=enrollment.anchor_digest,
        )

    @contextmanager
    def capture(self, *, expected_history, native_tool_directory, archive_path, boundary=None):
        raw = b"Synthetic native database archive"
        with os.fdopen(
            os.open(archive_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
        ) as output:
            output.write(raw)
        event = str(uuid4())
        fingerprint = CoreStorageFingerprint(
            expected_history, "b" * 64, "c" * 64, "d" * 64, "e" * 64, event, 1, (("events", 1),)
        )
        retention = CoreRestoreRetention(
            expected_history, expected_history.history_id, event, 1, event, 1, 1, "f" * 64, (), ()
        )
        if self.bad_capture:
            retention = replace(retention, head_event_id=str(uuid4()))
        self.active = True
        try:
            self.before()
            yield CapturedCoreBackup(
                fingerprint,
                hashlib.sha256(raw).hexdigest(),
                "synthetic-native-test",
                retention,
                self.roster,
            )
            self.after()
        finally:
            self.active = False


class PersonalBackupTests(unittest.TestCase):
    def setUp(self):
        configurations.BackupConfigurationTests.setUp(self)
        self.archive.rmdir()
        self.admission_directory = self.root / "admission"
        self.file_bytes = b"physical file contents\n" * 100_000
        self.object_id = LocalObjectStore(root=self.home / "objects").put(self.file_bytes).object_id
        self.port = SyntheticBackupPort(((str(uuid4()), self.object_id.value),))
        self.factory = SimpleNamespace(compose=lambda *args: SimpleNamespace(backup=self.port))
        self.selection = self.enterContext(
            patch.object(personal, "_selected_provider", return_value=self.factory)
        )

    def create(self, **kwargs):
        return personal.create_personal_backup(
            home=self.home,
            directory=self.archive,
            admission_directory=self.admission_directory,
            **kwargs,
        )

    @contextmanager
    def anchor(self):
        binding = history.read_history_binding(self.home, self.binding.identity)
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=binding) as anchor,
        ):
            yield anchor

    def assert_unretained(self):
        with self.anchor() as anchor, self.assertRaises(CoreStorageUnavailable):
            archive.read_retained_manifest(self.archive, anchor)

    def test_complete_capture_holds_exclusion_and_roundtrips_matching_large_file(self):
        original = archive.capture_objects

        def capture(*args, **kwargs):
            self.assertTrue(self.port.active)
            binding = history.read_history_binding(self.home, self.binding.identity)
            with self.assertRaises(CoreStorageUnavailable), personal_storage_runtime(self.home):
                self.fail("Backup overlapped a running instance.")
            with self.assertRaises(CoreStorageUnavailable), history.admitted_history(binding):
                self.fail("Backup overlapped ordinary history admission.")
            return original(*args, **kwargs)

        with patch.object(archive, "capture_objects", side_effect=capture):
            manifest = self.create()
        self.assertFalse(self.port.active)
        with self.anchor() as anchor:
            self.assertEqual(archive.read_retained_manifest(self.archive, anchor), manifest)
        configuration = verify_configuration(
            self.archive, manifest.configuration, manifest.revision
        )
        self.assertEqual(configuration.binding, self.binding)
        self.assertEqual(manifest.objects.total_bytes, len(self.file_bytes))
        self.assertEqual(manifest.objects.reference_count, 1)
        target = ensure_home(self.root / "restored-files")
        restore_objects(target, self.archive, manifest.objects, excluded_resources=())
        self.assertEqual(
            LocalObjectStore(root=target / "objects").get(self.object_id), self.file_bytes
        )
        with personal_storage_runtime(self.home):
            pass
        manifest2 = personal.create_personal_backup(home=self.home, directory=self.root / "second")
        self.assertEqual(len(self.port.enrollments), 1)
        self.assertNotEqual(manifest.backup_id, manifest2.backup_id)

    def test_running_instance_and_expired_custody_fail_before_provider_or_output(self):
        with personal_storage_runtime(self.home), self.assertRaises(CoreStorageUnavailable):
            self.create()
        with personal_storage_maintenance(self.home) as custody:
            pass
        with self.assertRaises(CoreStorageUnavailable):
            personal.create_personal_backup_under_maintenance(
                home=self.home, custody=custody, directory=self.archive
            )
        self.selection.assert_not_called()
        self.assertFalse(self.archive.exists())

    def test_unsupported_host_fails_before_enrollment_or_output(self):
        with (
            personal_storage_maintenance(self.home) as custody,
            patch.object(personal, "os", SimpleNamespace(name="nt")),
            self.assertRaises(CoreStorageUnavailable),
        ):
            personal.create_personal_backup_under_maintenance(
                home=self.home, custody=custody, directory=self.archive
            )
        self.selection.assert_not_called()
        self.assertFalse(self.archive.exists())
        self.assertIsNone(history.read_history_binding(self.home, self.binding.identity))

    def test_unsupported_adapter_creates_no_anchor_or_partial_archive(self):
        self.factory.compose = lambda *args: SimpleNamespace(backup=None)
        with self.assertRaises(CoreStorageUnavailable):
            self.create()
        self.assertIsNone(history.read_history_binding(self.home, self.binding.identity))
        self.assertFalse(self.admission_directory.exists())
        self.assertFalse(self.archive.exists())

    def test_missing_referenced_file_never_retains_completion(self):
        self.port.roster = ((str(uuid4()), ObjectId.from_bytes(b"not present").value),)
        with self.assertRaises((CoreStorageUnavailable, ObjectNotFoundError)):
            self.create()
        self.assertFalse((self.archive / "manifest.json").exists())
        self.assert_unretained()

    def test_incoherent_database_capture_is_rejected_before_file_copy(self):
        self.port.bad_capture = True
        with (
            patch.object(archive, "capture_objects") as files,
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.create()
        files.assert_not_called()
        self.assert_unretained()

    def test_capture_exit_failure_leaves_candidate_without_completion_receipt(self):
        def fail():
            self.assertTrue((self.archive / "manifest.json").is_file())
            raise CoreStorageUnavailable("Synthetic native custody failure.")

        self.port.after = fail
        with self.assertRaises(CoreStorageUnavailable):
            self.create()
        self.assert_unretained()

    def test_configuration_change_during_capture_cannot_be_published(self):
        def change():
            changed = replace(self.binding, selection_revision=2, artifact_digest="b" * 64)
            (self.home / "config" / "core-storage.json").write_bytes(changed.to_bytes())

        self.port.before = change
        with self.assertRaises(CoreStorageUnavailable):
            self.create()
        self.assertFalse((self.archive / "manifest.json").exists())
        self.assert_unretained()

    def test_lost_enrollment_ack_reuses_the_same_intent_without_admitting_runtime(self):
        self.port.fail_enrollment = True
        with self.assertRaises(CoreStorageUnavailable):
            self.create()
        binding = history.read_history_binding(self.home, self.binding.identity)
        with self.assertRaises(CoreStorageUnavailable), history.admitted_history(binding):
            self.fail("Unsettled enrollment admitted runtime.")
        self.assertFalse(self.archive.exists())
        self.create()
        self.assertEqual(len(self.port.enrollments), 2)
        self.assertEqual(self.port.enrollments[0], self.port.enrollments[1])

    def test_lost_receipt_ack_has_readable_provenance_and_no_automatic_recapture(self):
        retain = history.HistoryAnchorLease.retain_backup

        def lose_ack(anchor, receipt):
            retain(anchor, receipt)
            raise CoreStorageUnavailable("Synthetic lost receipt acknowledgement.")

        with (
            patch.object(history.HistoryAnchorLease, "retain_backup", lose_ack),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.create()
        with self.anchor() as anchor:
            manifest = archive.read_retained_manifest(self.archive, anchor)
        with self.assertRaises(CoreStorageUnavailable):
            self.create()
        with self.anchor() as anchor:
            self.assertEqual(archive.read_retained_manifest(self.archive, anchor), manifest)

    def test_existing_anchor_cannot_be_silently_reenrolled_elsewhere(self):
        self.create()
        with self.assertRaises(CoreStorageUnavailable):
            personal.create_personal_backup(
                home=self.home,
                directory=self.root / "second",
                admission_directory=self.root / "another-anchor",
            )
        self.assertEqual(len(self.port.enrollments), 1)
        self.assertFalse((self.root / "second").exists())


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "Requires disposable native PostgreSQL fixture."
)
class PostgreSQLPersonalBackupTests(unittest.TestCase):
    """Real selection/factory/native export; container transport substitutes only tool launch."""

    def setUp(self):
        import secrets
        import tempfile
        from pathlib import Path

        import psycopg
        from psycopg import sql

        from branespace.app.runtime.storage.selection import (
            _initialize_admitted_core,
            admitted_provider,
            select_core_storage,
        )
        from branespace.data_layer.postgresql.database.destination import PostgreSQLCoreDestination

        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = ensure_home(self.root / "home")
        values = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line and not line.startswith("#")
        )
        namespace = "backup_workflow_" + uuid4().hex[:16]
        runtime_user = "backup_runtime_" + uuid4().hex[:16]
        runtime_password = secrets.token_urlsafe(24)
        port = int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"])
        self.admin_values = dict(
            host="127.0.0.1",
            port=port,
            dbname=values["POSTGRES_DB"],
            user=values["POSTGRES_USER"],
            password=values["POSTGRES_PASSWORD"],
            connect_timeout=5,
        )
        self.target = PostgreSQLCoreDestination(
            host="127.0.0.1",
            port=port,
            database=values["POSTGRES_DB"],
            namespace=namespace,
            runtime_user=runtime_user,
            operator_user=values["POSTGRES_USER"],
            runtime_secret_ref="env:TEST_RUNTIME",
            operator_secret_ref="env:TEST_OPERATOR",
            transport="local-tcp",
        )
        passwords = {"TEST_RUNTIME": runtime_password, "TEST_OPERATOR": values["POSTGRES_PASSWORD"]}
        self.vault = SimpleNamespace(
            require_home=lambda home: self.assertEqual(home, self.home),
            read_secret=lambda ref: SimpleNamespace(reveal=lambda: passwords[ref.name]),
        )
        with psycopg.connect(**self.admin_values) as connection:
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(runtime_user), sql.Literal(runtime_password)
                )
            )
        self.addCleanup(self.remove_native_fixture)
        with personal_storage_runtime(self.home):
            _initialize_admitted_core(
                self.home,
                admitted_provider(engine="postgresql"),
                destination=self.target.to_bytes(),
                vault=self.vault,
            )
        self.selected = select_core_storage(self.home, vault=self.vault)
        self.archive = self.root / "archive"
        self.external = self.root / "admission"

    def remove_native_fixture(self):
        import psycopg
        from psycopg import sql

        with psycopg.connect(**self.admin_values) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(self.target.namespace)
                )
            )
            connection.execute(
                sql.SQL("DROP ROLE {}").format(sql.Identifier(self.target.runtime_user))
            )

    def test_native_database_and_boot_configuration_share_exact_retained_completion(self):
        from pathlib import Path

        import psycopg
        from psycopg import sql

        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.services.agents.conversations import create_text_message
        from branespace.data_layer.postgresql.runtime.personal import PostgreSQLPersonalCoreBackup
        from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
        from tests.integration.substrate.restore.native_vectors.fixture import VectorContainerTools
        from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT

        create_text_message(
            home=self.home,
            storage_provider=self.selected.conversation_storage(),
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            text="Synthetic native backup message",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        tools = VectorContainerTools(self.target.operator(self.vault))
        with patch.object(PostgreSQLPersonalCoreBackup, "_tools", return_value=tools):
            manifest = personal.create_personal_backup(
                home=self.home,
                directory=self.archive,
                admission_directory=self.external,
                native_tool_directory=Path("/native/tools"),
                vault=self.vault,
            )
        self.assertEqual(manifest.revision, self.selected.binding.admitted_revision)
        captured = verify_configuration(self.archive, manifest.configuration, manifest.revision)
        self.assertEqual(captured.destination, self.target.to_bytes())
        self.assertEqual(captured.binding, self.selected.binding)
        self.assertEqual(manifest.objects.reference_count, 0)  # Message bodies now live in DB.
        self.assertGreater(dict(manifest.fingerprint.table_counts)["events"], 0)
        self.assertTrue((self.archive / "core.dump").is_file())
        binding = history.read_history_binding(self.home, self.selected.binding.identity)
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=binding) as anchor,
        ):
            self.assertEqual(archive.read_retained_manifest(self.archive, anchor), manifest)
        # Ordinary admitted operations resume in the same personal history.
        current = select_core_storage(self.home, vault=self.vault)
        with (
            current.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.admitted_history, manifest.fingerprint.history)
        with psycopg.connect(**self.admin_values) as connection:
            rows = connection.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema=%s "
                "AND table_name LIKE 'managed_namespace%%'",
                (self.target.namespace,),
            ).fetchall()
            self.assertEqual(rows, [])
            # Native dump content is exercised by the existing adapter roundtrip suite;
            # here require the actual enrolled native history to match the host manifest.
            row = connection.execute(
                sql.SQL("SELECT COUNT(*) FROM {}.events").format(
                    sql.Identifier(self.target.namespace)
                )
            ).fetchone()
            self.assertEqual(row[0], dict(manifest.fingerprint.table_counts)["events"])
