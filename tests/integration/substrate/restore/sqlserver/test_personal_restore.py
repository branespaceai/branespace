"""Personal SQL Server recovery through the host coordinator and native database media."""

import unittest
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
from branespace.data_layer.sqlserver.database.connection import open_connection
from branespace.data_layer.sqlserver.database.schema import _initialization_lock
from branespace.data_layer.sqlserver.database.statements import row
from branespace.data_layer.sqlserver.runtime import archive
from branespace.data_layer.sqlserver.runtime.privileges import require_runtime_privileges
from branespace.data_layer.sqlserver.runtime.restoration import SQLServerPersonalRestoreLease
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from tests.integration.substrate.restore.sqlserver import test_personal_backup as fixture
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT


@unittest.skipUnless(
    fixture.NATIVE_AVAILABLE, "Requires disposable TLS SQLServer and shared native media"
)
class SQLServerPersonalRestoreTests(unittest.TestCase):
    setUp = fixture.SQLServerPersonalBackupTests.setUp
    select = fixture.SQLServerPersonalBackupTests.select
    create = fixture.SQLServerPersonalBackupTests.create
    artifact = fixture.PhysicalArtifactBackupContract.artifact

    def later_message(self):
        self.selected = self.select()
        return create_text_message(
            home=self.home,
            storage_provider=self.selected.conversation_storage(),
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            text="Synthetic later SQLServer message",
            command_origin="local.cli",
        )

    def prepare(self):
        return prepare_personal_restore(
            home=self.home,
            backup_directory=self.directory,
            safety_directory=self.root / "safety",
            native_tool_directory=None,
            vault=self.vault,
            clock=lambda: 1792363000,
        )

    def apply(self, record):
        return apply_personal_restore(
            home=self.home,
            restore_id=record.intent.restore_id,
            review_digest=record.intent.review_ack_digest,
            native_tool_directory=None,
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
            self.select()

    def test_native_database_and_files_restore_with_new_history_and_fresh_writes(self):
        content = b"Synthetic physical SQLServer backup file\0" * 50_000
        artifact = self.artifact(content)
        backup = self.create()
        later = self.later_message()
        record = self.prepare()
        self.assertEqual(record.phase, "prepared")
        with self.assertRaises(CoreStorageUnavailable):
            self.select()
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
        candidate = replace(admitted_provider(engine="sqlserver"), artifact_digest="4" * 64)

        def provider(*, engine):
            self.assertEqual(engine, "sqlserver")
            return candidate

        provider.__wrapped__ = provider
        with patch("branespace.app.runtime.storage.selection.admitted_provider", new=provider):
            with personal_storage_maintenance(self.home) as custody:
                updated = maintain_selected_core_under_maintenance(
                    self.home, custody=custody, vault=self.vault
                )
            self.assertEqual(updated.applied_count, 0)
            current = self.select().binding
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
            selected = self.select()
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

    def test_writer_exclusion_survives_native_database_replacement(self):
        self.create()
        self.later_message()
        record = self.prepare()
        finish = archive.finish_native_restoration
        observations = []

        def before_history(connection):
            finish(connection)
            with (
                open_connection(self.runtime) as other,
                self.assertRaises(TransactionAdmissionBusy),
                SQLServerUnitOfWork(other).transaction(defer_unstarted=True),
            ):
                self.fail("Writer entered before canonical history publication")
            observations.append(1)

        with patch.object(archive, "finish_native_restoration", before_history):
            self.assertEqual(self.apply(record).phase, "settled")
        self.assertEqual(observations, [1])
        self.later_message()

    def test_lost_history_ack_reconciles_without_replacement_or_access_replay(self):
        self.create()
        self.later_message()
        record = self.prepare()
        publish = SQLServerPersonalRestoreLease.publish_history
        observed = []

        def lose_ack(lease, transition, retention):
            publish(lease, transition, retention)
            observed.append(1)
            raise OSError("Synthetic lost history publication acknowledgment")

        with (
            patch.object(SQLServerPersonalRestoreLease, "publish_history", lose_ack),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assertEqual(observed, [1])
        self.assert_phase(record, "entered")
        with (
            patch.object(archive, "_restore", side_effect=AssertionError("native replay")),
            patch.object(
                archive, "finish_native_restoration", side_effect=AssertionError("access replay")
            ),
        ):
            self.assertEqual(self.reconcile(record).phase, "settled")
        self.later_message()

    def prepare_record_schema(self, declarations):
        from branespace.data_layer.sqlserver.extensions.record_preparation import (
            prepare_under_custody,
        )
        from branespace.data_layer.sqlserver.runtime.identity import inspect_core_identity
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from tests.unit.extensions.test_native_record_fields import PLUGIN

        request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, tuple(declarations)
        )
        with (
            open_connection(self.operator) as connection,
            _initialization_lock(connection, self.operator.namespace) as custody,
        ):

            def require_current(transactions):
                custody.require_held()
                self.assertEqual(
                    inspect_core_identity(
                        connection,
                        transactions,
                        expected_store_id=self.selected.binding.identity.store_id,
                    ),
                    self.selected.binding.identity,
                )

            receipt = prepare_under_custody(connection, self.runtime, request, require_current)
        return request, receipt

    def test_restore_removes_only_later_plugin_tables_and_their_grants(self):
        from branespace.data_layer.sqlserver.database.catalog import require_catalog
        from branespace.data_layer.sqlserver.database.statements import rows
        from branespace.data_layer.sqlserver.extensions.record_schema import schema_plan
        from tests.unit.extensions.test_native_record_fields import record_declaration

        target = record_declaration("target")
        retained, receipt = self.prepare_record_schema((record_declaration(reference=True), target))
        with open_connection(self.operator) as connection:
            before = require_catalog(connection)
        self.create()
        later, _ = self.prepare_record_schema((record_declaration("later", reference=True), target))
        later_tables = {
            obj.name for group in schema_plan(later).objects for obj in group if obj.kind == "table"
        } - {item["table_name"] for item in before["tables"]}
        self.assertTrue(later_tables)
        record = self.prepare()
        self.assertEqual(self.apply(record).phase, "settled")
        self.selected = self.select()
        with (
            self.selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.record_fields.require_prepared(retained), receipt)
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))
        with open_connection(self.operator) as connection:
            self.assertEqual(require_catalog(connection), before)
            objects = rows(connection, "SELECT name FROM sys.objects WHERE schema_id=SCHEMA_ID()")
            self.assertFalse(later_tables & {item["name"] for item in objects})
            self.assertFalse(
                rows(
                    connection,
                    "SELECT p.major_id FROM sys.database_permissions p "
                    "WHERE p.class=1 AND OBJECT_NAME(p.major_id) IS NULL",
                )
            )
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
        self.later_message()

    def test_archive_subset_rejects_changed_schema_or_forged_layout_ownership(self):
        from copy import deepcopy

        from branespace.data_layer.sqlserver.database.catalog import require_catalog
        from branespace.data_layer.sqlserver.extensions.record_recovery import (
            archive_record_catalog,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
        from tests.unit.extensions.test_native_record_fields import record_declaration

        self.prepare_record_schema((record_declaration(),))
        with open_connection(self.operator) as connection:
            before = require_catalog(connection)
        self.prepare_record_schema((record_declaration("later"),))
        with open_connection(self.operator) as connection:
            current = require_catalog(connection)
        self.assertEqual(
            archive_record_catalog(before, current, runtime_user=self.runtime.user), before
        )
        changed_column = deepcopy(before)
        changed_column["columns"][0]["is_nullable"] ^= 1
        changed_guard = deepcopy(before)
        changed_guard["programs"][0]["definition"] += " "
        changed_owner = deepcopy(before)
        changed_owner["record_fields"][0]["runtime_user"] = "unowned_runtime"
        missing_object = deepcopy(before)
        missing_object["tables"].pop()
        unknown_layout = deepcopy(before)
        unknown_layout["record_fields"][0]["layout_digest"] = "sha256:" + "0" * 64
        for name, candidate in (
            ("changed column", changed_column),
            ("changed guard", changed_guard),
            ("changed owner", changed_owner),
            ("missing object", missing_object),
            ("unknown layout", unknown_layout),
        ):
            with self.subTest(name=name), self.assertRaises(RecordSchemaUnavailable):
                archive_record_catalog(candidate, current, runtime_user=self.runtime.user)
        self.assertEqual(
            archive_record_catalog(current, before, runtime_user=self.runtime.user), current
        )

    def test_later_native_backup_restores_missing_plugin_tables_and_native_values(self):
        from branespace.data_layer.sqlserver.database.catalog import require_catalog
        from branespace.data_layer.sqlserver.substrate.content import (
            SQLServerStructuredContentStore,
        )
        from tests.integration.substrate.restore.sqlserver.test_native_tools import (
            publish_native_record,
        )
        from tests.unit.extensions.test_native_record_fields import (
            record_declaration,
            sample_document,
        )

        early_directory = self.directory
        self.create()
        declaration, target = record_declaration(reference=True), record_declaration("target")
        request, receipt = self.prepare_record_schema((declaration, target))
        provider = self.select().conversation_storage()
        principal, target_key = publish_native_record(
            provider, request, target, {"label": "Target"}
        )
        document = {**sample_document(), "target": target_key.record_id}
        _, key = publish_native_record(provider, request, declaration, document)
        with open_connection(self.operator) as connection:
            expected_catalog = require_catalog(connection)
        later_directory = self.root / "later-archive"
        self.directory = later_directory
        later_backup = self.create()
        self.directory = early_directory
        early_restore = self.prepare()
        self.assertEqual(self.apply(early_restore).phase, "settled")
        with open_connection(self.operator) as connection:
            self.assertEqual(require_catalog(connection)["record_fields"], [])
        later_restore = prepare_personal_restore(
            home=self.home,
            backup_directory=later_directory,
            safety_directory=self.root / "second-safety",
            vault=self.vault,
            clock=lambda: 1792363001,
        )
        self.assertEqual(self.apply(later_restore).phase, "settled")
        selected = self.select()
        self.assertEqual(selected.binding.identity, later_backup.revision.identity)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                SQLServerStructuredContentStore, "read", side_effect=AssertionError("fallback")
            ),
        ):
            self.assertEqual(session.record_fields.require_prepared(request), receipt)
            native = session.record_fields.for_private_scope(principal)
            self.assertEqual(
                dict(
                    native.read(
                        request=request, record_type_id=declaration.record_type_id, version=key.key
                    )
                ),
                document,
            )
            self.assertEqual(
                dict(
                    native.read(
                        request=request,
                        record_type_id=target.record_type_id,
                        version=target_key.key,
                    )
                ),
                {"label": "Target"},
            )
        with open_connection(self.operator) as connection:
            self.assertEqual(require_catalog(connection), expected_catalog)
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
        publish_native_record(selected.conversation_storage(), request, target, {"label": "Fresh"})
        self.later_message()

    def _workspace_failure(self, *, lost_ack):
        from branespace.data_layer.sqlserver.database.catalog import identifier, require_catalog
        from branespace.data_layer.sqlserver.runtime.privileges import recovery_database
        from tests.unit.extensions.test_native_record_fields import record_declaration

        self.create()
        self.prepare_record_schema((record_declaration(),))
        later = self.later_message()
        record = self.prepare()
        workspace = recovery_database(self.operator.database)
        with open_connection(self.operator) as connection:
            before = require_catalog(connection)
        files_before = set(self.operator.backup_media.local_directory.iterdir())
        native_restore, native_command = archive._restore, archive._command
        dispatched = []

        def restore(connection, database, *args, **kwargs):
            self.assertEqual(database, workspace, "Original database replacement was dispatched")
            dispatched.append(database)
            native_restore(connection, database, *args, **kwargs)
            if lost_ack:
                raise OSError("Synthetic workspace restore acknowledgement loss")

        def command(connection, statement, *args, **kwargs):
            result = native_command(connection, statement, *args, **kwargs)
            if statement.startswith("DBCC CHECKDB("):
                raise CoreStorageUnavailable("Synthetic native verification failure")
            return result

        with (
            patch.object(archive, "_restore", restore),
            patch.object(archive, "_command", command),
            self.assertRaises((CoreStorageUnavailable, OSError)),
        ):
            self.apply(record)
        self.assertEqual(dispatched, [workspace])
        self.assert_phase(record, "prepared")
        with open_connection(self.operator) as connection:
            self.assertEqual(require_catalog(connection), before)
            self.assertIsNotNone(
                row(connection, "SELECT id FROM branes WHERE id=%(1)s", (later.message_id,))
            )
            self.assertGreater(
                row(
                    connection,
                    "SELECT COUNT(*) AS n FROM "
                    + identifier(workspace)
                    + ".sys.objects WHERE is_ms_shipped=0",
                )["n"],
                0,
            )
        retained = set(self.operator.backup_media.local_directory.iterdir()) - files_before
        self.assertEqual(len(retained), 2)
        self.assertTrue(all(path.stat().st_size > 0 for path in retained))
        # A retained nonempty workspace requires inspection; it cannot be replayed.
        with patch.object(archive, "_restore", side_effect=AssertionError("workspace replay")):
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
            with self.assertRaises(CoreStorageUnavailable):
                self.reconcile(record)
        self.assert_phase(record, "prepared")

    def test_workspace_verification_failure_retains_media_and_preserves_original_database(self):
        self._workspace_failure(lost_ack=False)

    def test_lost_workspace_restore_ack_cannot_replay_or_touch_original_database(self):
        self._workspace_failure(lost_ack=True)

    def test_preexisting_writer_prevents_replacement_and_releases_cleanly(self):
        self.create()
        self.later_message()
        record = self.prepare()
        with (
            open_connection(self.runtime) as writer,
            SQLServerUnitOfWork(writer).transaction(),
            patch.object(
                archive.PreparedNativeReplacement, "replace", side_effect=AssertionError("dispatch")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "prepared")
        self.assertEqual(self.apply(record).phase, "settled")

    def test_lost_native_ack_reconciles_without_replacement_replay(self):
        self.create()
        self.later_message()
        record = self.prepare()
        confirm = SQLServerPersonalRestoreLease.confirm_replacement
        observed = []

        def lose_ack(lease, expected, **kwargs):
            confirm(lease, expected, **kwargs)
            observed.append(1)
            raise OSError("Synthetic lost native restore acknowledgment")

        with (
            patch.object(SQLServerPersonalRestoreLease, "confirm_replacement", lose_ack),
            self.assertRaises(archive.NativeRestoreOutcomeUnknown),
        ):
            self.apply(record)
        self.assertEqual(observed, [1])
        self.assert_phase(record, "entered")
        with patch.object(archive, "_restore", side_effect=AssertionError("native replay")):
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
            self.assertEqual(self.reconcile(record).phase, "settled")
        self.later_message()

    def test_unconfirmed_native_replacement_stays_closed_without_retry(self):
        self.create()
        later = self.later_message()
        record = self.prepare()
        native_restore, dispatched = archive._restore, []

        def interrupted(connection, database, *args, **kwargs):
            if database == self.operator.database:
                dispatched.append(database)
                raise OSError("Synthetic native replacement outcome unknown")
            return native_restore(connection, database, *args, **kwargs)

        with (
            patch.object(archive, "_restore", interrupted),
            self.assertRaises(archive.NativeRestoreOutcomeUnknown),
        ):
            self.apply(record)
        self.assertEqual(dispatched, [self.operator.database])
        self.assert_phase(record, "entered")
        with (
            patch.object(archive, "_restore", side_effect=AssertionError("native replay")),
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
                    native_tool_directory=None,
                    vault=self.vault,
                )
            path.write_bytes(b"Invalid SQLServer native archive")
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
            transactions = SQLServerUnitOfWork(connection)
            with transactions.transaction():
                SQLServerEventStore(connection, transactions).append(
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

    def test_writer_commit_rollback_and_same_owner_maintenance_custody(self):
        class CancelProbe(Exception):
            pass

        with open_connection(self.runtime) as writer, open_connection(self.operator) as owner:
            for rollback in (False, True):
                try:
                    with SQLServerUnitOfWork(writer).transaction():
                        with (
                            self.assertRaises(CoreStorageUnavailable),
                            _initialization_lock(owner, self.operator.namespace),
                        ):
                            self.fail("Maintenance crossed a current writer.")
                        if rollback:
                            raise CancelProbe()
                except CancelProbe:
                    pass
                with _initialization_lock(owner, self.operator.namespace) as lock:
                    with SQLServerUnitOfWork(owner).transaction():
                        lock.require_held()
                    lock.require_held()
                    with (
                        self.assertRaises(TransactionAdmissionBusy),
                        SQLServerUnitOfWork(writer).transaction(defer_unstarted=True),
                    ):
                        self.fail("Another writer entered maintenance.")
                with SQLServerUnitOfWork(writer).transaction():
                    pass

    def test_absent_binding_and_source_inventory_are_read_only(self):
        from branespace.data_layer.sqlserver.tools.authorization_resources import resource_uses

        def no_mutation(*_args):
            self.fail("Inventory read requested new authorization.")

        with (
            self.selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            before = session.events.head_sequence()
            journal = session.authorization_ceremony_store(
                require_parents_current=no_mutation,
                require_presenter_decision=no_mutation,
                require_coordinator_start=no_mutation,
            )
            digest = "sha256:" + "a" * 64
            self.assertIsNone(journal.get_for_binding_digest(digest))
            self.assertEqual(
                tuple(resource_uses(session._connection, session.transactions, digest)), ()
            )
            self.assertEqual(session.remote_sources.list_page(limit=2), ())
            self.assertEqual(session.events.head_sequence(), before)


@unittest.skipUnless(
    fixture.NATIVE_AVAILABLE, "requires disposable TLS SQL Server and native media"
)
class SQLServerSchemaRecoveryTests(unittest.TestCase):
    setUp = SQLServerPersonalRestoreTests.setUp
    select = SQLServerPersonalRestoreTests.select
    create = SQLServerPersonalRestoreTests.create
    artifact = SQLServerPersonalRestoreTests.artifact
    later_message = SQLServerPersonalRestoreTests.later_message
    prepare = SQLServerPersonalRestoreTests.prepare
    apply = SQLServerPersonalRestoreTests.apply
    reconcile = SQLServerPersonalRestoreTests.reconcile
    assert_phase = SQLServerPersonalRestoreTests.assert_phase

    def schema_update(self, *, before_update=None):
        import json
        from dataclasses import replace

        from branespace.app.runtime.storage.maintenance import (
            maintain_selected_core_under_maintenance,
        )
        from branespace.app.runtime.storage.selection import admitted_provider
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.data_layer.sqlserver.database import catalog, migrations, schema
        from branespace.data_layer.sqlserver.runtime import personal, provider_selection
        from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration
        from tests.integration.substrate.restore.sqlserver.test_native_tools import (
            disposable_profile,
        )

        source_profile = json.loads(
            catalog.resources.files("branespace.data_layer.sqlserver.database")
            .joinpath("fingerprint_profile.json")
            .read_text()
        )
        source = migrations.load_migrations()
        added = migrations.SQLServerMigration(
            "9999.0001",
            "recovery-marker",
            "ALTER TABLE branes ADD recovery_marker NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 "
            "NOT NULL CONSTRAINT branes_recovery_marker_default DEFAULT N'prepared'",
        )
        target = (*source, added)
        for module in (migrations, schema, personal, provider_selection):
            self.enterContext(patch.object(module, "load_migrations", return_value=target))
        candidate = replace(admitted_provider(engine="sqlserver"), artifact_digest="4" * 64)

        def provider(*, engine):
            self.assertEqual(engine, "sqlserver")
            return candidate

        provider.__wrapped__ = provider
        self.enterContext(
            patch("branespace.app.runtime.storage.selection.admitted_provider", new=provider)
        )
        declaration = migrations.SQLServerRecoverySource(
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
        disposable_profile(self)
        return self.select().binding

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

    def _roundtrip(self, *, lost_ack=False):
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
                        native_tool_directory=None,
                        vault=self.vault,
                    )
                )
            self.assertEqual(captured[0].revision, original.admitted_revision)
            self.assertEqual(
                captured[0].fingerprint.migration_digest, scope.storage.applied_migration_digest
            )

        current = self.schema_update(before_update=capture)
        later = self.later_message()
        record = self.prepare()
        self.assertTrue(record.intent.recovery.requires_preparation)
        self.assertTrue(record.intent.recovery.prepared)
        self.assertNotEqual(
            record.intent.recovery.prepared_fingerprint_digest, captured[0].fingerprint.digest
        )
        if lost_ack:
            from branespace.data_layer.sqlserver.runtime.restoration import (
                SQLServerPersonalCoreRestoration,
            )

            original_replace = archive.PreparedNativeReplacement.replace

            def lost(prepared):
                original_replace(prepared)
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
                    SQLServerPersonalCoreRestoration,
                    "prepare_recovery",
                    side_effect=AssertionError("Prepare replay"),
                ),
            ):
                finished = self.reconcile(record)
        else:
            finished = self.apply(record)
        self.assertEqual(finished.phase, "settled")
        selected = self.select()
        self.assertEqual(selected.binding, current)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.history.current(), finished.admission)
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        with open_connection(self.operator) as connection:
            self.assertEqual(
                row(
                    connection,
                    "SELECT recovery_marker FROM branes WHERE id=%(1)s",
                    (self.message.message_id,),
                )["recovery_marker"],
                "prepared",
            )
            workspace, _ = archive._workspace(connection)
            self.assertIsNotNone(workspace)
        self.later_message()
        self.assertEqual(self.reconcile(record), finished)

    def test_candidate_native_backup_captures_old_schema_and_restores_forward(self):
        self._roundtrip()

    def test_prepared_restore_reconciles_lost_ack_without_repeating_native_work(self):
        self._roundtrip(lost_ack=True)

    def test_update_inspection_rejects_undeclared_route_changed_schema_and_occupied_workspace(self):
        from branespace.app.runtime.custody.storage import inspect_selected_core_update_backup
        from branespace.data_layer.sqlserver.database import migrations
        from branespace.data_layer.sqlserver.database.statements import execute

        def inspect(candidate):
            scope = self.update_scope(candidate)
            with (
                patch.object(migrations, "APPROVED_RECOVERY_SOURCES", ()),
                self.assertRaisesRegex(CoreStorageUnavailable, "no declared"),
            ):
                inspect_selected_core_update_backup(self.home, expected=scope, vault=self.vault)
            with open_connection(self.operator, maintenance=True) as connection:
                workspace, _ = archive._workspace(connection)
                for prefix in ("", archive.identifier(workspace) + ".dbo."):
                    execute(
                        connection, "CREATE TABLE " + prefix + "unreviewed_backup_table (id INT)"
                    )
                    try:
                        with self.assertRaises(CoreStorageUnavailable):
                            inspect_selected_core_update_backup(
                                self.home, expected=scope, vault=self.vault
                            )
                    finally:
                        execute(connection, "DROP TABLE " + prefix + "unreviewed_backup_table")
            inspect_selected_core_update_backup(self.home, expected=scope, vault=self.vault)
            self.assertFalse(self.directory.exists())
            self.assertFalse(self.external.exists())

        self.schema_update(before_update=inspect)

    def test_interrupted_transformation_retains_workspace_and_never_changes_original(self):
        import hashlib
        from dataclasses import replace

        from branespace.data_layer.sqlserver.database import migrations
        from branespace.data_layer.sqlserver.runtime.privileges import recovery_database
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        self.create()
        source = self.directory / "core.dump"
        with source.open("rb") as stream:
            original_digest = hashlib.file_digest(stream, "sha256").hexdigest()
        current = self.schema_update()
        execute = migrations.execute

        def interrupted(connection, statement, *args, **kwargs):
            result = execute(connection, statement, *args, **kwargs)
            if "ADD recovery_marker" in statement:
                raise RuntimeError("Synthetic lost transformation acknowledgement")
            return result

        with (
            patch.object(migrations, "execute", interrupted),
            self.assertRaisesRegex(RuntimeError, "Synthetic lost transformation"),
        ):
            self.prepare()
        self.assertTrue((self.root / "safety" / "prepared-core.dump.workspace.json").exists())
        self.assertFalse((self.root / "safety" / "prepared-core.dump").exists())
        workspace = recovery_database(self.operator.database)
        with open_connection(self.operator, maintenance=True) as connection:
            record = row(
                connection,
                "SELECT outcome FROM "
                + archive.identifier(workspace)
                + ".dbo.core_schema_migrations WHERE version='9999.0001'",
            )
            self.assertEqual(record, {"outcome": "started"})
        with (
            self.assertRaises(ConversationStorageError),
            open_connection(replace(self.runtime, database=workspace), namespace_required=False),
        ):
            self.fail("Ordinary runtime opened recovery workspace")
        self.assertEqual(self.select().binding, current)
        with (
            patch.object(
                migrations, "run_forward_migrations", side_effect=AssertionError("DDL replay")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.prepare()
        with source.open("rb") as stream:
            self.assertEqual(hashlib.file_digest(stream, "sha256").hexdigest(), original_digest)
        self.later_message()

    def test_schema_recovery_preserves_native_plugin_relationships_and_grants(self):
        from tests.integration.substrate.restore.sqlserver.test_native_tools import (
            publish_native_record,
        )
        from tests.unit.extensions.test_native_record_fields import (
            record_declaration,
            sample_document,
        )

        declaration, target = record_declaration(reference=True), record_declaration("target")
        request, receipt = SQLServerPersonalRestoreTests.prepare_record_schema(
            self, (declaration, target)
        )
        provider = self.select().conversation_storage()
        principal, target_key = publish_native_record(
            provider, request, target, {"label": "Target"}
        )
        document = {**sample_document(), "target": target_key.record_id}
        _, key = publish_native_record(provider, request, declaration, document)
        self._roundtrip()
        with (
            self.select().conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.record_fields.require_prepared(request), receipt)
            actual = session.record_fields.for_private_scope(principal).read(
                request=request, record_type_id=declaration.record_type_id, version=key.key
            )
            self.assertEqual(dict(actual), document)
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
        publish_native_record(
            self.select().conversation_storage(), request, target, {"label": "Fresh"}
        )
