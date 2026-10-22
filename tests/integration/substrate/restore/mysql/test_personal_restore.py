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
