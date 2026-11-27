"""Personal MySQL recovery through the host coordinator and real native utilities."""

import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.conversations import create_text_message
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.backups.personal_restore import (
    apply_personal_restore,
    inspect_personal_restore,
    prepare_personal_restore,
    reconcile_personal_restore,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.mysql.database.connection import open_connection
from branespace.data_layer.mysql.database.statements import row
from branespace.data_layer.mysql.runtime import archive
from branespace.data_layer.mysql.runtime.privileges import require_runtime_privileges
from branespace.data_layer.mysql.substrate.events import MySQLEventStore
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from tests.integration.substrate.restore.mysql import test_personal_backup as fixture
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT


@unittest.skipUnless(fixture.NATIVE_AVAILABLE, "Requires disposable TLS MySQL and native utilities")
class MySQLPersonalRestoreTests(unittest.TestCase):
    setUp = fixture.MySQLPersonalBackupTests.setUp
    create = fixture.MySQLPersonalBackupTests.create
    artifact = fixture.PhysicalArtifactBackupContract.artifact

    def later_message(self):
        self.selected = select_core_storage(self.home, vault=self.vault)
        return create_text_message(
            home=self.home,
            storage_provider=self.selected.conversation_storage(),
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            text="Synthetic later MySQL message",
            command_origin="local.cli",
        )

    def prepare(self):
        return prepare_personal_restore(
            home=self.home,
            backup_directory=self.directory,
            safety_directory=self.root / "safety",
            native_tool_directory=Path("/native/tools"),
            vault=self.vault,
            clock=lambda: 1792340000,
        )

    def apply(self, record):
        return apply_personal_restore(
            home=self.home,
            restore_id=record.intent.restore_id,
            review_digest=record.intent.review_ack_digest,
            native_tool_directory=Path("/native/tools"),
            vault=self.vault,
        )

    def reconcile(self, record):
        return reconcile_personal_restore(
            home=self.home, restore_id=record.intent.restore_id, vault=self.vault
        )

    def assert_phase(self, record, phase):
        self.assertEqual(
            inspect_personal_restore(
                home=self.home, restore_id=record.intent.restore_id, vault=self.vault
            )["phase"],
            phase,
        )
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(self.home, vault=self.vault)

    def test_native_database_and_files_restore_with_new_history_and_fresh_writes(self):
        content = b"Synthetic physical MySQL backup file\0" * 50_000
        artifact = self.artifact(content)
        backup = self.create()
        later = self.later_message()
        record = self.prepare()
        self.assertEqual(record.phase, "prepared")
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(self.home, vault=self.vault)
        objects = LocalObjectStore(root=self.home / "objects")
        objects.delete(ObjectId(artifact.content_object_id))
        finished = self.apply(record)
        self.assertEqual(finished.phase, "settled")
        selected = select_core_storage(self.home, vault=self.vault)
        self.assertEqual(selected.binding.identity, backup.revision.identity)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.history.current(), finished.admission)
            self.assertNotEqual(
                finished.admission.history_id, backup.fingerprint.history.history_id
            )
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        self.assertEqual(objects.get(ObjectId(artifact.content_object_id)), content)
        self.later_message()
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
            self.assertEqual(
                row(connection, "SELECT COUNT(*) AS n FROM managed_namespace_history")["n"], 0
            )
        self.assertEqual(self.reconcile(record), finished)

    def _restore_after_code_update(self, *, lost_ack=False):
        from dataclasses import replace

        from branespace.app.runtime.storage.maintenance import (
            maintain_selected_core_under_maintenance,
        )
        from branespace.app.runtime.storage.selection import admitted_provider
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance

        earlier = self.message
        backup = self.create()
        candidate = replace(admitted_provider(engine="mysql"), artifact_digest="4" * 64)

        def provider(*, engine):
            self.assertEqual(engine, "mysql")
            return candidate

        provider.__wrapped__ = provider
        with patch("branespace.app.runtime.storage.selection.admitted_provider", new=provider):
            with personal_storage_maintenance(self.home) as custody:
                updated = maintain_selected_core_under_maintenance(
                    self.home, custody=custody, vault=self.vault
                )
            self.assertEqual(updated.applied_count, 0)
            current = select_core_storage(self.home, vault=self.vault).binding
            later = self.later_message()
            record = self.prepare()
            self.assertEqual(record.intent.recovery.source, backup.revision)
            self.assertEqual(record.intent.recovery.target, current.admitted_revision)
            if lost_ack:
                original = archive.PreparedNativeReplacement.replace

                def lost(prepared):
                    original(prepared)
                    raise RuntimeError("Synthetic lost native acknowledgement")

                with (
                    patch.object(archive.PreparedNativeReplacement, "replace", lost),
                    self.assertRaisesRegex(RuntimeError, "Synthetic lost"),
                ):
                    self.apply(record)
                with patch.object(
                    archive.PreparedNativeReplacement,
                    "replace",
                    side_effect=AssertionError("Replay"),
                ):
                    finished = self.reconcile(record)
            else:
                finished = self.apply(record)
            self.assertEqual(finished.phase, "settled")
            selected = select_core_storage(self.home, vault=self.vault)
            self.assertEqual(selected.binding, current)
            with (
                selected.conversation_storage().session(readonly=True) as session,
                session.read_snapshot(),
            ):
                self.assertEqual(session.history.current(), finished.admission)
                self.assertIsNotNone(session.branes.get_brane(earlier.message_id))
                self.assertIsNone(session.branes.get_brane(later.message_id))
            self.later_message()
            self.assertEqual(self.reconcile(record), finished)

    def test_code_only_update_restores_older_native_archive_at_current_revision(self):
        self._restore_after_code_update()

    def test_code_only_recovery_reconciles_lost_native_ack_without_replay(self):
        self._restore_after_code_update(lost_ack=True)

    def test_writer_exclusion_survives_native_table_replacement(self):
        self.create()
        self.later_message()
        record = self.prepare()
        replace = archive.PreparedNativeReplacement.replace
        observations = []

        def excluded():
            with (
                open_connection(self.runtime) as other,
                self.assertRaises(TransactionAdmissionBusy),
                MySQLUnitOfWork(other).transaction(defer_unstarted=True),
            ):
                self.fail("Writer entered while personal replacement owns exclusion")
            observations.append(1)

        def observed(prepared):
            excluded()
            result = replace(prepared)
            excluded()
            return result

        with patch.object(archive.PreparedNativeReplacement, "replace", observed):
            self.assertEqual(self.apply(record).phase, "settled")
        self.assertEqual(observations, [1, 1])
        self.later_message()

    def test_preexisting_writer_prevents_replacement_and_releases_cleanly(self):
        self.create()
        self.later_message()
        record = self.prepare()
        with (
            open_connection(self.runtime) as writer,
            MySQLUnitOfWork(writer).transaction(),
            patch.object(
                archive.PreparedNativeReplacement, "replace", side_effect=AssertionError("dispatch")
            ),
            self.assertRaises(TransactionAdmissionBusy),
        ):
            self.apply(record)
        self.assert_phase(record, "prepared")
        self.assertEqual(self.apply(record).phase, "settled")

    def test_lost_native_ack_reconciles_without_replacement_replay(self):
        self.create()
        self.later_message()
        record = self.prepare()
        run = archive.MySQLTools._run
        dispatched = []

        def lose_ack(tools, kind, arguments, **kwargs):
            result = run(tools, kind, arguments, **kwargs)
            if kind == "mysql" and any(arg.startswith("--database=") for arg in arguments):
                dispatched.append(1)
                raise OSError("Synthetic lost native restore acknowledgment")
            return result

        with (
            patch.object(archive.MySQLTools, "_run", lose_ack),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "entered")
        with patch.object(
            archive.PreparedNativeReplacement, "replace", side_effect=AssertionError("replay")
        ):
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
            self.assertEqual(self.reconcile(record).phase, "settled")
        self.assertEqual(dispatched, [1])
        self.later_message()

    def test_unconfirmed_native_replacement_stays_closed_without_retry(self):
        self.create()
        later = self.later_message()
        record = self.prepare()
        with (
            patch.object(
                archive.PreparedNativeReplacement, "replace", side_effect=OSError("interrupted")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "entered")
        with (
            patch.object(
                archive.PreparedNativeReplacement, "replace", side_effect=AssertionError("replay")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.reconcile(record)
        self.assert_phase(record, "entered")
        with open_connection(self.operator) as connection:
            self.assertIsNotNone(
                row(connection, "SELECT id FROM branes WHERE id=%(1)s", (later.message_id,))
            )

    def test_wrong_review_or_damaged_native_archive_cannot_enter_replacement(self):
        self.create()
        self.later_message()
        record = self.prepare()
        path = self.directory / "core.dump"
        original = path.read_bytes()
        with patch.object(
            archive.PreparedNativeReplacement, "replace", side_effect=AssertionError("dispatch")
        ):
            with self.assertRaises(CoreStorageUnavailable):
                apply_personal_restore(
                    home=self.home,
                    restore_id=record.intent.restore_id,
                    review_digest="0" * 64,
                    native_tool_directory=Path("/native/tools"),
                    vault=self.vault,
                )
            path.write_bytes(b"Invalid MySQL native archive")
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
        self.assert_phase(record, "prepared")
        path.write_bytes(original)
        self.assertEqual(self.apply(record).phase, "settled")

    def test_intervening_native_write_keeps_replacement_unentered(self):
        self.create()
        self.later_message()
        record = self.prepare()
        with open_connection(self.operator) as connection:
            transactions = MySQLUnitOfWork(connection)
            with transactions.transaction():
                MySQLEventStore(connection, transactions).append(
                    event_type="test.out_of_band", source="test", actor_id=None, payload={}
                )
        with (
            patch.object(
                archive.PreparedNativeReplacement, "replace", side_effect=AssertionError("dispatch")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "prepared")

    def test_later_permanent_deletion_remains_hidden_after_native_restore(self):
        def service():
            return AgentSessionService(
                app_home=self.home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                storage_provider=select_core_storage(
                    self.home, vault=self.vault
                ).conversation_storage(),
            )

        arguments = dict(command_origin="local.cli", authority_scope="test:restore")
        doomed = service().create_session(**arguments, idempotency_key="create").session.session_id
        self.create()
        service().archive_session(**arguments, session_id=doomed, idempotency_key="archive")
        service().delete_archived_session(**arguments, session_id=doomed, idempotency_key="delete")
        self.apply(self.prepare())
        with (
            select_core_storage(self.home, vault=self.vault)
            .conversation_storage()
            .session(readonly=True) as session,
            session.read_snapshot(),
        ):
            identity = session.local_identity.read()
            scope = PrincipalScope(identity.principal_id, identity.private_space_id)
            self.assertIsNone(session.conversations.get_private_session(doomed, scope))
            self.assertIsNone(session.ownership.get_owned(doomed, scope))


@unittest.skipUnless(fixture.NATIVE_AVAILABLE, "Requires disposable TLS MySQL and native utilities")
class MySQLSchemaRecoveryTests(unittest.TestCase):
    setUp = MySQLPersonalRestoreTests.setUp
    create = MySQLPersonalRestoreTests.create
    later_message = MySQLPersonalRestoreTests.later_message
    prepare = MySQLPersonalRestoreTests.prepare
    apply = MySQLPersonalRestoreTests.apply

    def reconcile(self, record):
        return reconcile_personal_restore(
            home=self.home,
            restore_id=record.intent.restore_id,
            native_tool_directory=Path("/native/tools"),
            vault=self.vault,
        )

    def admin(self):
        import json
        import os
        import ssl

        import pymysql

        stage = Path(os.environ["BRANESPACE_TEST_MYSQL_FIXTURE"])
        ready = json.loads((stage / "ready.json").read_text())
        return pymysql.connect(
            host="127.0.0.1",
            port=ready["port"],
            user="root",
            password=(stage / "root-password").read_text(),
            ssl=ssl.create_default_context(cafile=ready["tls_root_certificate"]),
            autocommit=True,
            read_timeout=10,
            write_timeout=10,
        )

    def workspace(self):
        from branespace.data_layer.mysql.runtime.privileges import recovery_database

        return recovery_database(self.operator.database)

    def workspace_grant(self):
        with self.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "GRANT ALL PRIVILEGES ON `"
                + self.workspace().replace("_", r"\_")
                + "`.* TO %s@'%%'",
                (self.operator.user,),
            )
        self.addCleanup(self.remove_workspace)

    def remove_workspace(self):
        with self.admin() as connection, connection.cursor() as cursor:
            cursor.execute("DROP DATABASE IF EXISTS `" + self.workspace() + "`")

    def schema_update(self, *, before_update=None):
        import json
        from dataclasses import replace

        from branespace.app.runtime.storage.maintenance import (
            maintain_selected_core_under_maintenance,
        )
        from branespace.app.runtime.storage.selection import admitted_provider
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.data_layer.mysql.database import catalog, migrations, schema
        from branespace.data_layer.mysql.runtime import personal, provider_selection
        from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration

        original_files = catalog.resources.files
        source_profile = json.loads(
            original_files("branespace.data_layer.mysql.database")
            .joinpath("fingerprint_profile.json")
            .read_text()
        )
        source = migrations.load_migrations()
        added = migrations.MySQLMigration(
            "9999.0001",
            "recovery-marker",
            "ALTER TABLE branes ADD COLUMN recovery_marker VARCHAR(16) NOT NULL DEFAULT 'prepared'",
        )
        target = (*source, added)
        for module in (migrations, schema, personal, provider_selection):
            self.enterContext(patch.object(module, "load_migrations", return_value=target))
        candidate = replace(admitted_provider(engine="mysql"), artifact_digest="4" * 64)

        def provider(*, engine):
            self.assertEqual(engine, "mysql")
            return candidate

        provider.__wrapped__ = provider
        self.enterContext(
            patch("branespace.app.runtime.storage.selection.admitted_provider", new=provider)
        )
        declaration = migrations.MySQLRecoverySource(
            source_profile["migration_digest"],
            source_profile["catalog_digest"],
            tuple(source_profile["tables"]),
            (CoreStorageMigration(added.version, added.name, added.checksum),),
        )
        self.enterContext(patch.object(migrations, "APPROVED_RECOVERY_SOURCES", (declaration,)))
        self.enterContext(
            patch.object(personal, "APPROVED_NORMAL_UPDATE_MIGRATIONS", declaration.transformations)
        )
        if before_update is not None:
            before_update(candidate)
        with personal_storage_maintenance(self.home) as custody:
            updated = maintain_selected_core_under_maintenance(
                self.home, custody=custody, vault=self.vault
            )
        self.assertEqual(updated.applied_count, 1)
        from tests.integration.substrate.restore.mysql.test_record_lifecycle import (
            disposable_profile,
        )

        disposable_profile(self)
        return select_core_storage(self.home, vault=self.vault).binding

    def update_scope(self, candidate):
        from dataclasses import replace

        from branespace.app.runtime.custody.storage import inspect_selected_core_update

        before = self.selected.binding
        after = replace(
            before,
            artifact_digest=candidate.artifact_digest,
            selection_revision=before.selection_revision + 1,
        )
        return inspect_selected_core_update(self.home, before=before, after=after, vault=self.vault)

    def test_candidate_native_backup_captures_old_schema_and_restores_forward(self):
        from branespace.app.runtime.custody.storage import capture_selected_core_update_backup
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance

        original = self.selected.binding
        captured = []

        def capture(candidate):
            scope = self.update_scope(candidate)
            with personal_storage_maintenance(self.home) as custody:
                captured.append(
                    capture_selected_core_update_backup(
                        home=self.home,
                        custody=custody,
                        expected=scope,
                        directory=self.directory,
                        admission_directory=self.external,
                        native_tool_directory=Path("/native/tools"),
                        vault=self.vault,
                    )
                )
            self.assertEqual(captured[0].revision, original.admitted_revision)
            self.assertEqual(
                captured[0].fingerprint.migration_digest, scope.storage.applied_migration_digest
            )

        self.workspace_grant()
        current = self.schema_update(before_update=capture)
        later = self.later_message()
        finished = self.apply(self.prepare())
        self.assertEqual(finished.phase, "settled")
        selected = select_core_storage(self.home, vault=self.vault)
        self.assertEqual(selected.binding, current)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        self.later_message()

    def test_pre_update_inspection_rejects_undeclared_route_and_changed_native_schema(self):
        from branespace.app.runtime.custody.storage import inspect_selected_core_update_backup
        from branespace.data_layer.mysql.database import migrations
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.runtime.personal import backup_for_update

        def inspect(candidate):
            scope = self.update_scope(candidate)
            with (
                patch.object(migrations, "APPROVED_RECOVERY_SOURCES", ()),
                self.assertRaisesRegex(CoreStorageUnavailable, "no declared"),
            ):
                inspect_selected_core_update_backup(self.home, expected=scope, vault=self.vault)
            with self.assertRaises(CoreStorageUnavailable):
                backup_for_update(self.operator, self.runtime, scope.storage.before, scope.storage)
            with open_connection(self.operator, maintenance=True) as connection:
                execute(connection, "CREATE VIEW unreviewed_backup_view AS SELECT id FROM branes")
                try:
                    with self.assertRaises(CoreStorageUnavailable):
                        inspect_selected_core_update_backup(
                            self.home, expected=scope, vault=self.vault
                        )
                finally:
                    execute(connection, "DROP VIEW unreviewed_backup_view")
            inspect_selected_core_update_backup(self.home, expected=scope, vault=self.vault)
            self.assertFalse(self.directory.exists())
            self.assertFalse(self.external.exists())

        self.workspace_grant()
        self.schema_update(before_update=inspect)

    def _roundtrip(self, *, lost_ack=False):
        import hashlib

        from branespace.data_layer.mysql.runtime.restoration import MySQLPersonalCoreRestoration

        backup = self.create()
        before = hashlib.sha256((self.directory / "core.dump").read_bytes()).hexdigest()
        current = self.schema_update()
        self.workspace_grant()
        later = self.later_message()
        record = self.prepare()
        self.assertTrue(record.intent.recovery.prepared)
        self.assertEqual(record.intent.recovery.source, backup.revision)
        self.assertEqual(record.intent.recovery.target, current.admitted_revision)
        self.assertNotEqual(
            record.intent.recovery.prepared_fingerprint_digest, backup.fingerprint.digest
        )
        with self.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s",
                (self.workspace(),),
            )
            self.assertIsNone(cursor.fetchone())
        if lost_ack:
            original = archive.PreparedNativeReplacement.replace

            def lost(prepared):
                original(prepared)
                raise RuntimeError("Synthetic lost native acknowledgement")

            with (
                patch.object(archive.PreparedNativeReplacement, "replace", lost),
                self.assertRaisesRegex(RuntimeError, "Synthetic lost"),
            ):
                self.apply(record)
            with (
                patch.object(
                    archive.PreparedNativeReplacement,
                    "replace",
                    side_effect=AssertionError("Replay"),
                ),
                patch.object(
                    MySQLPersonalCoreRestoration,
                    "prepare_recovery",
                    side_effect=AssertionError("Prepare replay"),
                ),
            ):
                finished = self.reconcile(record)
        else:
            finished = self.apply(record)
        self.assertEqual(finished.phase, "settled")
        selected = select_core_storage(self.home, vault=self.vault)
        self.assertEqual(selected.binding, current)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.history.current(), finished.admission)
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
            self.assertEqual(
                row(connection, "SELECT recovery_marker FROM branes LIMIT 1")["recovery_marker"],
                "prepared",
            )
        self.assertEqual(
            hashlib.sha256((self.directory / "core.dump").read_bytes()).hexdigest(), before
        )
        self.later_message()
        self.assertEqual(self.reconcile(record), finished)

    def test_older_native_archive_prepares_at_current_schema_and_revision(self):
        self._roundtrip()

    def test_prepared_restore_reconciles_lost_ack_without_repeating_native_work(self):
        self._roundtrip(lost_ack=True)

    def test_schema_recovery_preserves_native_plugin_records_and_grants(self):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
        from branespace.data_layer.mysql.extensions.record_preparation import (
            MySQLRecordSchemaMaintenance,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from tests.integration.substrate.restore.mysql import test_record_fields as records
        from tests.unit.extensions.test_native_record_fields import (
            PLUGIN,
            record_declaration,
            sample_document,
        )

        self.layout = compile_record_layout(PLUGIN, record_declaration())
        self.request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (self.layout.declaration,)
        )
        MySQLRecordSchemaMaintenance(
            self.operator, self.runtime, self.selected.binding.admitted_revision
        ).prepare(self.request)
        self.storage = self.selected.conversation_storage()
        with self.storage.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
            self.principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        document = sample_document()
        version = records.MySQLNativeRecordFieldFixture.publish(self, document)
        self._roundtrip()
        self.storage = select_core_storage(self.home, vault=self.vault).conversation_storage()
        self.assertEqual(dict(records.MySQLNativeRecordFieldFixture.read(self, version)), document)

    def test_missing_workspace_authority_refuses_before_safety_capture(self):
        self.create()
        current = self.schema_update()
        with self.assertRaisesRegex(CoreStorageUnavailable, "administrator-provisioned"):
            self.prepare()
        self.assertFalse((self.root / "safety").exists())
        self.assertEqual(select_core_storage(self.home, vault=self.vault).binding, current)
        self.later_message()

    def test_unknown_route_refuses_before_safety_capture(self):
        from branespace.data_layer.mysql.database import migrations

        self.create()
        self.schema_update()
        self.workspace_grant()
        with (
            patch.object(migrations, "APPROVED_RECOVERY_SOURCES", ()),
            self.assertRaisesRegex(CoreStorageUnavailable, "no declared"),
        ):
            self.prepare()
        self.assertFalse((self.root / "safety").exists())
        self.later_message()

    def test_partial_transformation_retains_workspace_without_runtime_access_or_replay(self):
        import hashlib
        from dataclasses import replace

        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        self.create()
        before = hashlib.sha256((self.directory / "core.dump").read_bytes()).hexdigest()
        current = self.schema_update()
        self.workspace_grant()

        def interrupted(*args, **kwargs):
            raise RuntimeError("Synthetic interrupted transformation")

        with (
            patch.object(archive, "run_forward_migrations", interrupted),
            self.assertRaisesRegex(RuntimeError, "Synthetic interrupted"),
        ):
            self.prepare()
        locator = self.root / "safety" / "prepared-core.dump.workspace.json"
        self.assertTrue(locator.exists())
        self.assertFalse((self.root / "safety" / "prepared-core.dump").exists())
        with self.admin() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM `" + self.workspace() + "`.events")
            self.assertGreater(cursor.fetchone()[0], 0)
        with (
            self.assertRaises(ConversationStorageError),
            open_connection(
                replace(self.runtime, database=self.workspace()), namespace_required=False
            ),
        ):
            self.fail("Ordinary runtime opened recovery workspace")
        self.assertEqual(select_core_storage(self.home, vault=self.vault).binding, current)
        with self.assertRaises(CoreStorageUnavailable):
            self.prepare()
        self.assertEqual(
            hashlib.sha256((self.directory / "core.dump").read_bytes()).hexdigest(), before
        )
        self.later_message()

    def test_changed_prepared_bytes_refuse_before_native_replacement(self):
        self.create()
        self.schema_update()
        self.workspace_grant()
        record = self.prepare()
        with (self.root / "safety" / "prepared-core.dump").open("ab") as stream:
            stream.write(b"\n-- changed\n")
        with (
            patch.object(
                archive.PreparedNativeReplacement,
                "replace",
                side_effect=AssertionError("Replacement entered"),
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)

    def test_existing_workspace_is_preserved_and_privilege_wildcards_are_refused(self):
        from branespace.data_layer.mysql.runtime.privileges import _require_operator

        self.create()
        current = self.schema_update()
        self.workspace_grant()
        with self.admin() as connection, connection.cursor() as cursor:
            cursor.execute("CREATE DATABASE `" + self.workspace() + "`")
            cursor.execute(
                "CREATE TABLE `" + self.workspace() + "`.sentinel (id BIGINT PRIMARY KEY)"
            )
            cursor.execute("INSERT INTO `" + self.workspace() + "`.sentinel VALUES (9)")
        with self.assertRaisesRegex(CoreStorageUnavailable, "already exists"):
            self.prepare()
        with self.admin() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT id FROM `" + self.workspace() + "`.sentinel")
            self.assertEqual(cursor.fetchone()[0], 9)
            cursor.execute(
                "GRANT ALL PRIVILEGES ON `brane_recovery_%%`.* TO %s@'%%'", (self.operator.user,)
            )
        with (
            open_connection(self.operator) as connection,
            self.assertRaisesRegex(CoreStorageUnavailable, "confined"),
        ):
            _require_operator(connection, self.operator.database, recovery=True)
        self.assertEqual(select_core_storage(self.home, vault=self.vault).binding, current)
