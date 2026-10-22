"""Personal SQL Server recovery through the host coordinator and native BCP."""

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


@unittest.skipUnless(fixture.NATIVE_AVAILABLE, "Requires disposable TLS SQLServer and BCP")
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

    def test_writer_exclusion_survives_native_table_replacement(self):
        self.create()
        self.later_message()
        record = self.prepare()
        replace = archive.PreparedNativeReplacement.replace
        transfer = archive.SQLServerTools.transfer
        observations = []

        def excluded():
            with (
                open_connection(self.runtime) as other,
                self.assertRaises(TransactionAdmissionBusy),
                SQLServerUnitOfWork(other).transaction(defer_unstarted=True),
            ):
                self.fail("Writer entered while personal replacement owns exclusion")
            observations.append(1)

        def observed(prepared):
            excluded()
            result = replace(prepared)
            excluded()
            return result

        def between_imports(tools, direction, destination, table, path, **kwargs):
            result = transfer(tools, direction, destination, table, path, **kwargs)
            if direction == "in" and table == "core_write_serialization":
                excluded()
            return result

        with (
            patch.object(archive.PreparedNativeReplacement, "replace", observed),
            patch.object(archive.SQLServerTools, "transfer", between_imports),
        ):
            self.assertEqual(self.apply(record).phase, "settled")
        self.assertEqual(observations, [1, 1, 1])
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

    def test_later_backup_reconstructs_missing_plugin_tables_and_native_values(self):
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

    def test_interrupted_table_reconstruction_rolls_back_without_import_or_replay(self):
        from branespace.data_layer.sqlserver.database.catalog import require_catalog
        from branespace.data_layer.sqlserver.extensions import record_recovery
        from tests.unit.extensions.test_native_record_fields import record_declaration

        early = self.directory
        self.create()
        self.prepare_record_schema((record_declaration(),))
        later = self.root / "later-archive"
        self.directory = later
        self.create()
        self.directory = early
        self.assertEqual(self.apply(self.prepare()).phase, "settled")
        record = prepare_personal_restore(
            home=self.home,
            backup_directory=later,
            safety_directory=self.root / "second-safety",
            vault=self.vault,
            clock=lambda: 1792363001,
        )
        with open_connection(self.operator) as connection:
            before = require_catalog(connection)
        execute, created, excluded = record_recovery.execute, [], []

        def interrupted(connection, statement, *args, **kwargs):
            result = execute(connection, statement, *args, **kwargs)
            if statement.startswith("CREATE TABLE "):
                created.append(statement)
                with (
                    self.assertRaises(TransactionAdmissionBusy),
                    SQLServerUnitOfWork(competing).transaction(defer_unstarted=True),
                ):
                    self.fail("Writer entered during native table reconstruction")
                excluded.append(True)
                raise OSError("Synthetic interruption after native table creation.")
            return result

        with (
            # Establish and validate the independent connection before DDL;
            # opening one inside uncommitted DDL can wait on the catalog itself.
            open_connection(self.runtime) as competing,
            patch.object(record_recovery, "execute", side_effect=interrupted),
            patch.object(archive.SQLServerTools, "transfer", side_effect=AssertionError("import")),
            self.assertRaises(archive.NativeRestoreOutcomeUnknown),
        ):
            self.apply(record)
        self.assertEqual(len(created), 1)
        self.assertEqual(excluded, [True])
        with open_connection(self.operator) as connection:
            self.assertEqual(require_catalog(connection), before)
            self.assertEqual(before["record_fields"], [])
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
        self.assert_phase(record, "entered")
        with patch.object(
            archive.PreparedNativeReplacement, "replace", side_effect=AssertionError("replay")
        ):
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
            with self.assertRaises(CoreStorageUnavailable):
                self.reconcile(record)
        self.assert_phase(record, "entered")

    def test_failed_table_removal_rolls_back_and_cannot_be_replayed(self):
        from branespace.data_layer.sqlserver.database.catalog import require_catalog
        from branespace.data_layer.sqlserver.extensions import record_recovery
        from tests.unit.extensions.test_native_record_fields import record_declaration

        self.create()
        self.prepare_record_schema((record_declaration(),))
        with open_connection(self.operator) as connection:
            before = require_catalog(connection)
        record = self.prepare()
        execute = record_recovery.execute
        removed = []

        def interrupted(connection, statement, *args, **kwargs):
            result = execute(connection, statement, *args, **kwargs)
            if statement.startswith("DROP TABLE "):
                removed.append(statement)
                raise OSError("Synthetic interruption after native table removal.")
            return result

        with (
            patch.object(record_recovery, "execute", side_effect=interrupted),
            patch.object(archive.SQLServerTools, "transfer", side_effect=AssertionError("import")),
            self.assertRaises(archive.NativeRestoreOutcomeUnknown),
        ):
            self.apply(record)
        self.assertEqual(len(removed), 1)
        with open_connection(self.operator) as connection:
            self.assertEqual(require_catalog(connection), before)
            self.assertIsNotNone(
                row(connection, "SELECT id FROM branes WHERE id=%(1)s", (self.message.message_id,))
            )
        self.assert_phase(record, "entered")
        with patch.object(
            archive.PreparedNativeReplacement,
            "replace",
            side_effect=AssertionError("replacement replay"),
        ):
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
            with self.assertRaises(CoreStorageUnavailable):
                self.reconcile(record)
        self.assert_phase(record, "entered")

    def test_partial_native_import_stays_closed_without_replay(self):
        self.create()
        self.later_message()
        record = self.prepare()
        transfer = archive.SQLServerTools.transfer
        imported = []

        def interrupted(tools, direction, destination, table, path, **kwargs):
            result = transfer(tools, direction, destination, table, path, **kwargs)
            if direction == "in":
                imported.append(table)
                raise OSError("Synthetic interruption after one native import.")
            return result

        with (
            patch.object(archive.SQLServerTools, "transfer", interrupted),
            self.assertRaises(archive.NativeRestoreOutcomeUnknown),
        ):
            self.apply(record)
        self.assertEqual(len(imported), 1)
        self.assert_phase(record, "entered")
        with patch.object(
            archive.SQLServerTools, "transfer", side_effect=AssertionError("native replay")
        ):
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
            with self.assertRaises(CoreStorageUnavailable):
                self.reconcile(record)
        self.assert_phase(record, "entered")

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
        with patch.object(
            archive.SQLServerTools, "transfer", side_effect=AssertionError("native replay")
        ):
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
            self.assertEqual(self.reconcile(record).phase, "settled")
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
