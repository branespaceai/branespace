"""Real native PostgreSQL replacement with host review and physical-file recovery."""

import os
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
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.native_tools import PreparedNativeReplacement
from branespace.data_layer.postgresql.database.schema import _initialization_lock
from branespace.data_layer.postgresql.runtime.personal import PostgreSQLPersonalCoreBackup
from branespace.data_layer.postgresql.runtime.privileges import require_runtime_privileges
from branespace.data_layer.postgresql.runtime.provider import compose_core_storage
from branespace.data_layer.postgresql.runtime.restoration import PostgreSQLPersonalCoreRestoration
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext
from tests.integration.memory.operations.native_vectors import postgresql_fixture as memory_fixture
from tests.integration.substrate.restore.custody import test_personal_backup as backup_fixture
from tests.integration.substrate.restore.native_vectors.fixture import VectorContainerTools
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_CONTAINER"), "Owned PostgreSQL fixture required."
)
class PostgreSQLPersonalRestoreTests(unittest.TestCase):
    remove_native_fixture = backup_fixture.PostgreSQLPersonalBackupTests.remove_native_fixture
    create = backup_fixture.PostgreSQLPersonalBackupTests.create
    artifact = backup_fixture.PhysicalArtifactBackupContract.artifact
    facts = memory_fixture.PostgreSQLMemoryFixture.facts
    initial_request = memory_fixture.PostgreSQLMemoryFixture.initial_request
    retain_initial = memory_fixture.PostgreSQLMemoryFixture.retain_initial
    native_query = memory_fixture.PostgreSQLMemoryFixture.native_query

    def setUp(self):
        backup_fixture.PostgreSQLPersonalBackupTests.setUp(self)
        self.enterContext(
            patch.object(
                PostgreSQLPersonalCoreRestoration,
                "_tools",
                return_value=VectorContainerTools(self.target.operator(self.vault)),
            )
        )

    def message(self, text):
        self.selected = select_core_storage(self.home, vault=self.vault)
        return create_text_message(
            home=self.home,
            storage_provider=self.selected.conversation_storage(),
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            text=text,
            command_origin="local.cli",
        )

    def prepare(self):
        tools = VectorContainerTools(self.target.operator(self.vault))
        with patch.object(PostgreSQLPersonalCoreBackup, "_tools", return_value=tools):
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
        content = b"Synthetic physical file\0" * 100_000
        artifact = self.artifact(content)
        earlier = self.message("Synthetic earlier message")
        backup = self.create()
        later = self.message("Synthetic newer message")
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
            self.assertIsNotNone(session.branes.get_brane(earlier.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        self.assertEqual(objects.get(ObjectId(artifact.content_object_id)), content)
        self.message("Synthetic fresh message after restoration")
        with open_connection(self.target.runtime(self.vault), readonly=True) as connection:
            require_runtime_privileges(connection, self.target.runtime(self.vault))
            self.assertIsNone(
                connection.execute(
                    "SELECT to_regclass('managed_namespace_history') AS name"
                ).fetchone()["name"]
            )
        self.assertEqual(
            self.reconcile(record),
            finished,
        )

    def _restore_after_code_update(self, *, lost_ack=False):
        from dataclasses import replace

        from branespace.app.runtime.storage.maintenance import (
            maintain_selected_core_under_maintenance,
        )
        from branespace.app.runtime.storage.selection import admitted_provider
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance

        earlier = self.message("Synthetic message before code-only update")
        backup = self.create()
        candidate = replace(admitted_provider(engine="postgresql"), artifact_digest="4" * 64)

        def provider(*, engine):
            self.assertEqual(engine, "postgresql")
            return candidate

        provider.__wrapped__ = provider
        with patch("branespace.app.runtime.storage.selection.admitted_provider", new=provider):
            with personal_storage_maintenance(self.home) as custody:
                updated = maintain_selected_core_under_maintenance(
                    self.home, custody=custody, vault=self.vault
                )
            self.assertEqual(updated.applied_count, 0)
            current = select_core_storage(self.home, vault=self.vault).binding
            later = self.message("Synthetic newer message after update")
            record = self.prepare()
            self.assertEqual(record.intent.recovery.source, backup.revision)
            self.assertEqual(record.intent.recovery.target, current.admitted_revision)
            if lost_ack:
                original = PreparedNativeReplacement.replace

                def lost(prepared):
                    original(prepared)
                    raise RuntimeError("Synthetic lost native acknowledgement")

                with (
                    patch.object(PreparedNativeReplacement, "replace", lost),
                    self.assertRaisesRegex(RuntimeError, "Synthetic lost"),
                ):
                    self.apply(record)
                with patch.object(
                    PreparedNativeReplacement, "replace", side_effect=AssertionError("Replay")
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
            self.message("Synthetic fresh write at the retained current revision")
            self.assertEqual(self.reconcile(record), finished)

    def test_code_only_update_restores_older_native_archive_at_current_revision(self):
        self._restore_after_code_update()

    def test_code_only_recovery_reconciles_lost_native_ack_without_replay(self):
        self._restore_after_code_update(lost_ack=True)

    def test_writer_exclusion_survives_native_table_replacement(self):
        self.create()
        self.message("Synthetic newer message")
        record = self.prepare()
        replace = PreparedNativeReplacement.replace
        observed = []

        def excluded():
            with open_connection(self.target.operator(self.vault)) as other:
                transactions = PostgreSQLUnitOfWork(other)
                with (
                    self.assertRaises(TransactionAdmissionBusy),
                    transactions.transaction(defer_unstarted=True),
                ):
                    self.fail("Writer body entered during replacement")
            observed.append(1)

        def replace_observed(prepared):
            excluded()
            result = replace(prepared)
            excluded()
            return result

        with patch.object(PreparedNativeReplacement, "replace", replace_observed):
            self.assertEqual(self.apply(record).phase, "settled")
        self.assertEqual(observed, [1, 1])
        self.message("Fresh write after exclusive custody is released")

    def test_native_vector_search_survives_personal_database_restore(self):
        services = compose_core_storage(
            CoreStorageContext(
                self.selected.binding.admitted_revision, self.target.to_bytes(), self.vault
            )
        )
        self.provider, self.provisioner = (
            services.conversations,
            services.memory_native_vector_layouts,
        )
        request, items, _ = self.initial_request()
        self.provisioner.prepare_initial_layout(request)
        self.retain_initial(request, items)
        self.assertEqual({result.item for result in self.native_query(request, items)}, set(items))
        self.create()
        self.message("Synthetic newer message beside native vectors")
        self.apply(self.prepare())
        self.provider = select_core_storage(self.home, vault=self.vault).conversation_storage()
        self.assertEqual({result.item for result in self.native_query(request, items)}, set(items))

    def test_active_writer_blocks_exclusive_maintenance_until_transaction_ends(self):
        with open_connection(self.target.runtime(self.vault)) as writer:
            transactions = PostgreSQLUnitOfWork(writer)
            with (
                transactions.transaction(),
                open_connection(self.target.operator(self.vault)) as owner,
                self.assertRaises(ConversationStorageError),
                _initialization_lock(owner, self.target.namespace),
            ):
                self.fail("Exclusive maintenance entered during an ordinary transaction")
            with (
                open_connection(self.target.operator(self.vault)) as owner,
                _initialization_lock(owner, self.target.namespace),
            ):
                pass
            with (
                self.assertRaisesRegex(ValueError, "synthetic rollback"),
                transactions.transaction(),
            ):
                raise ValueError("synthetic rollback")
            with (
                open_connection(self.target.operator(self.vault)) as owner,
                _initialization_lock(owner, self.target.namespace),
            ):
                pass

    def test_lost_native_ack_reconciles_without_replacement_replay(self):
        self.create()
        self.message("Synthetic newer message")
        record = self.prepare()
        run = VectorContainerTools._run
        dispatched = []

        def lost_ack(tools, kind, arguments, **kwargs):
            result = run(tools, kind, arguments, **kwargs)
            if kind == "pg_restore" and "--clean" in arguments:
                dispatched.append(1)
                raise OSError("Synthetic lost native restore acknowledgment")
            return result

        with (
            patch.object(VectorContainerTools, "_run", lost_ack),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "entered")
        with patch.object(
            PreparedNativeReplacement, "replace", side_effect=AssertionError("replay")
        ):
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
            self.assertEqual(self.reconcile(record).phase, "settled")
        self.assertEqual(dispatched, [1])
        self.message("Fresh write after exact native readback")

    def test_unconfirmed_replacement_stays_closed_without_retry(self):
        self.create()
        later = self.message("Synthetic newer message")
        record = self.prepare()
        with (
            patch.object(PreparedNativeReplacement, "replace", side_effect=OSError("interrupted")),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "entered")
        with (
            patch.object(
                PreparedNativeReplacement, "replace", side_effect=AssertionError("replay")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.reconcile(record)
        self.assert_phase(record, "entered")
        with open_connection(self.target.operator(self.vault), readonly=True) as connection:
            self.assertIsNotNone(
                connection.execute(
                    "SELECT id FROM branes WHERE id=%s", (later.message_id,)
                ).fetchone()
            )

    def test_wrong_review_or_changed_native_archive_cannot_enter_replacement(self):
        self.create()
        self.message("Synthetic newer message")
        record = self.prepare()
        archive = self.directory / "core.dump"
        original = archive.read_bytes()
        with patch.object(
            PreparedNativeReplacement, "replace", side_effect=AssertionError("dispatch")
        ):
            with self.assertRaises(CoreStorageUnavailable):
                apply_personal_restore(
                    home=self.home,
                    restore_id=record.intent.restore_id,
                    review_digest="0" * 64,
                    native_tool_directory=Path("/native/tools"),
                    vault=self.vault,
                )
            archive.write_bytes(b"Invalid native archive")
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
        self.assert_phase(record, "prepared")
        archive.write_bytes(original)
        self.assertEqual(self.apply(record).phase, "settled")

    def test_intervening_native_write_keeps_replacement_unentered(self):
        self.create()
        self.message("Synthetic newer message")
        record = self.prepare()
        with open_connection(self.target.operator(self.vault)) as connection:
            transactions = PostgreSQLUnitOfWork(connection)
            with transactions.transaction():
                PostgreSQLEventStore(connection, transactions).append(
                    event_type="test.out_of_band", source="test", actor_id=None, payload={}
                )
        with (
            patch.object(
                PreparedNativeReplacement, "replace", side_effect=AssertionError("dispatch")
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
