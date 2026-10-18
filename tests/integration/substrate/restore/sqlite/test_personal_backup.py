"""Selected SQLite personal capture through real native database and host archives."""

import hashlib
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.backup_archive import read_retained_manifest, read_retention
from branespace.app.runtime.storage.backup_configuration import verify_configuration
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.conversations import create_text_message
from branespace.app.services.backups import personal
from branespace.bootstrap.storage.history import exclusive_history, read_history_binding
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT


@unittest.skipUnless(os.name == "posix", "personal archive custody currently requires POSIX")
class SQLitePersonalBackupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        initialize_selected_core(self.home)
        self.selected = select_core_storage(self.home)
        self.message = create_text_message(
            home=self.home,
            storage_provider=self.selected.conversation_storage(),
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            text="Synthetic backup message",
            command_origin="local.cli",
        )
        self.directory, self.external = self.root / "archive", self.root / "admission"

    def create(self):
        return personal.create_personal_backup(
            home=self.home,
            directory=self.directory,
            admission_directory=self.external,
        )

    def verify_completion(self, manifest):
        binding = read_history_binding(self.home, self.selected.binding.identity)
        with (
            personal_storage_maintenance(self.home) as custody,
            exclusive_history(self.home, custody=custody, binding=binding) as anchor,
        ):
            self.assertEqual(read_retained_manifest(self.directory, anchor), manifest)
        configuration = verify_configuration(
            self.directory, manifest.configuration, manifest.revision
        )
        self.assertEqual(configuration.binding, self.selected.binding)
        with (self.directory / "core.dump").open("rb") as stream:
            self.assertEqual(
                hashlib.file_digest(stream, "sha256").hexdigest(), manifest.archive_digest
            )
        return read_retention(self.directory, manifest.retention)

    def test_selected_personal_capture_preserves_database_and_configuration(self):
        manifest = self.create()
        retained = self.verify_completion(manifest)
        self.assertEqual(retained.head_event_id, manifest.fingerprint.event_id)
        with closing(connect_readonly_database(self.directory / "core.dump")) as copied:
            self.assertEqual(copied.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(
                copied.execute(
                    "SELECT COUNT(*) FROM branes WHERE brane_type='core.message'"
                ).fetchone()[0],
                1,
            )
        with (
            select_core_storage(self.home).conversation_storage().session(readonly=True) as session
        ):
            self.assertEqual(session.history.current(), manifest.fingerprint.history)
        self.assertTrue(database_path(self.home).is_file())

    def artifact(self, content=b"Synthetic artifact"):
        from branespace.app.services.artifacts import import_artifact

        return import_artifact(
            home=self.home,
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            content=content,
            display_name="backup.bin",
            media_type="application/octet-stream",
            command_origin="local.cli",
            storage_provider=self.selected.conversation_storage(),
        )

    def test_physical_artifacts_are_archived_once_and_restore_exactly(self):
        from branespace.app.runtime.storage.backup_objects import (
            inspect_object_roster,
            restore_objects,
        )
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
        from branespace.kernel.domain.substrate.objects import ObjectId

        content = bytes(range(256)) * 16385
        first, second = self.artifact(content), self.artifact(content)
        manifest = self.create()
        self.verify_completion(manifest)
        self.assertEqual(manifest.objects.object_count, 1)
        self.assertEqual(manifest.objects.reference_count, 2)
        self.assertEqual(manifest.objects.total_bytes, len(content))
        self.assertEqual(
            set(inspect_object_roster(self.directory, manifest.objects)),
            {
                (first.artifact_id, first.content_object_id),
                (second.artifact_id, second.content_object_id),
            },
        )
        restored = self.root / "restored-files"
        from branespace.bootstrap.home.paths import ensure_home

        ensure_home(restored)
        restore_objects(restored, self.directory, manifest.objects, excluded_resources=())
        self.assertEqual(
            LocalObjectStore(root=restored / "objects").get(ObjectId(first.content_object_id)),
            content,
        )

    def test_missing_physical_file_prevents_backup_completion(self):
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
        from branespace.kernel.domain.substrate.objects import ObjectId, ObjectNotFoundError
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        imported = self.artifact()
        LocalObjectStore(root=self.home / "objects").delete(ObjectId(imported.content_object_id))
        with self.assertRaises((ObjectNotFoundError, CoreStorageUnavailable)):
            self.create()
        self.assertFalse((self.directory / "manifest.json").exists())
        with (
            select_core_storage(self.home).conversation_storage().session() as session,
            session.transaction(),
        ):
            session.events.append(
                event_type="test.backup.after_failure", source="test", actor_id=None, payload={}
            )

    def test_writer_loss_after_native_copy_cannot_retain_completion(self):
        from unittest.mock import patch

        from branespace.data_layer.sqlite.runtime import personal_backup as adapter
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.kernel.ports.substrate.transactions import TransactionError

        observed = []
        export = adapter.export_core
        configuration = personal.capture_configuration

        def capture(snapshot, *args, **kwargs):
            observed[:] = [snapshot]
            return export(snapshot, *args, **kwargs)

        def lose_writer(*args, **kwargs):
            result = configuration(*args, **kwargs)
            observed[0]._transactions._connection.rollback()
            return result

        with (
            patch.object(adapter, "export_core", side_effect=capture),
            patch.object(personal, "capture_configuration", side_effect=lose_writer),
            self.assertRaises((CoreStorageUnavailable, TransactionError)),
        ):
            self.create()
        binding = read_history_binding(self.home, self.selected.binding.identity)
        with (
            personal_storage_maintenance(self.home) as custody,
            exclusive_history(self.home, custody=custody, binding=binding) as anchor,
            self.assertRaises(CoreStorageUnavailable),
        ):
            read_retained_manifest(self.directory, anchor)

    def test_pending_command_edits_are_retained_without_replay(self):
        from uuid import uuid4

        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from tests.support.substrate.structured_content import create_managed_command

        provider = self.selected.conversation_storage()
        with provider.session() as session, session.transaction() as scope:
            profile = create_managed_command(session, scope)
        queue = PendingInputs(self.home, execution=PersonalExecutionStorage(provider))
        command = {
            "family": "ordinary",
            "submission": {
                "preset_id": profile.preset_id,
                "preset_revision": profile.preset_revision,
                "goal": [{"type": "text", "text": "Held request before backup"}],
            },
        }
        first = queue.enqueue(
            session_id=self.message.conversation_id,
            input_id=str(uuid4()),
            mode="queue",
            command=command,
        )
        edited = queue.edit(
            session_id=first.session_id,
            input_id=first.input_id,
            revision=first.revision,
            action="edit",
            text="Edited held request 🧠",
        )
        expected = queue.command(edited)
        retained = self.verify_completion(self.create())
        self.assertTrue(
            any(
                fact.kind == "input"
                and fact.record_id == first.input_id
                and fact.state == "pending"
                for fact in retained.review
            )
        )
        reopened = PendingInputs(
            self.home,
            execution=PersonalExecutionStorage(
                select_core_storage(self.home).conversation_storage()
            ),
        )
        self.assertEqual(reopened.command(edited), expected)
        with reopened.transaction(readonly=True) as store:
            self.assertEqual(store.get(first.input_id).state, "pending")

    def delete_conversation(self):
        from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService

        service = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            storage_provider=self.selected.conversation_storage(),
        )
        arguments = {"command_origin": "local.cli", "authority_scope": "test:backup"}
        created = service.create_session(**arguments, idempotency_key="create")
        session_id = created.session.session_id
        service.archive_session(**arguments, session_id=session_id, idempotency_key="archive")
        service.delete_archived_session(
            **arguments, session_id=session_id, idempotency_key="delete"
        )
        return session_id

    def test_deleted_conversation_is_retained_as_content_free_exclusion(self):
        session_id = self.delete_conversation()
        retained = self.verify_completion(self.create())
        self.assertEqual(
            tuple(item.deletion.conversation_id for item in retained.exclusions), (session_id,)
        )

    def test_plugin_business_record_stays_in_native_database_archive(self):
        from uuid import uuid4

        from tests.integration.domain_records import test_domain_record_commands as fixture
        from tests.support.plugins.lifecycle import install_enable_activate_plugin

        sources = self.root / "plugin-sources"
        fixture._write_plugin(sources)
        install_enable_activate_plugin(self.home, fixture.PLUGIN_ID, sources)
        (activated,) = fixture.list_activated_domain_record_types(
            app_home=self.home,
            plugin_source_roots=(sources,),
        )
        action = str(uuid4())
        created = fixture.create_domain_record(
            app_home=self.home,
            plugin_source_roots=(sources,),
            authority_scope="test:backup-record",
            idempotency_key=action,
            declaring_plugin_id=fixture.PLUGIN_ID,
            record_type_id=fixture.RECORD_TYPE_ID,
            declaration_digest=activated.declaration_digest,
            action_id=action,
            document={"title": "Retained record", "note": "Native fields"},
        )
        self.assertEqual(created.result_state, "created")
        sources.rename(self.root / "offline-plugin-sources")
        manifest = self.create()
        self.verify_completion(manifest)
        self.assertEqual(manifest.objects.object_count, 0)
        self.assertTrue(
            any(
                name.startswith("dr_") and count > 0
                for name, count in manifest.fingerprint.table_counts
            )
        )
        with closing(connect_readonly_database(self.directory / "core.dump")) as copied:
            self.assertEqual(
                copied.execute("SELECT record_id FROM plugin_domain_record_current").fetchone()[0],
                created.record_id,
            )

    def test_repeated_backup_reuses_the_enrolled_history_and_records_new_head(self):
        first = self.create()
        self.verify_completion(first)
        selected = select_core_storage(self.home)
        with selected.conversation_storage().session() as session, session.transaction():
            session.events.append(
                event_type="test.backup.next", source="test", actor_id=None, payload={}
            )
        self.directory = self.root / "second-archive"
        second = self.create()
        self.verify_completion(second)
        self.assertEqual(first.fingerprint.history, second.fingerprint.history)
        self.assertGreater(second.fingerprint.event_sequence, first.fingerprint.event_sequence)
        self.assertNotEqual(first.archive_digest, second.archive_digest)

    def test_attachment_metadata_must_match_the_exact_artifact_version(self):
        from branespace.data_layer.sqlite.database.manager import connect_existing_database
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        first = self.artifact(b"First physical object")
        second = self.artifact(b"Other physical object")
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute(
                "INSERT INTO captured_file_objects VALUES (?,?)",
                (first.content_object_id, first.content_size_bytes),
            )
            connection.execute(
                "INSERT INTO captured_artifact_versions VALUES (?,?,?)",
                (second.version_id, first.artifact_id, first.content_object_id),
            )
        with self.assertRaisesRegex(CoreStorageUnavailable, "canonical artifact"):
            self.create()
        self.assertFalse((self.directory / "manifest.json").exists())

    def test_deletion_exclusions_survive_history_publication_and_later_capture(self):
        from uuid import uuid4

        from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
            SQLiteConversationStorageProvider,
        )
        from branespace.data_layer.sqlite.database.manager import connect_existing_database
        from branespace.data_layer.sqlite.database.native_snapshot import native_snapshot
        from branespace.data_layer.sqlite.runtime.exclusions import (
            current_exclusions,
            publish_exclusions,
        )
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore
        from branespace.data_layer.sqlite.runtime.retained import capture_retained_tail
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryTransition,
            CoreStorageUnavailable,
        )

        self.delete_conversation()
        manifest = self.create()
        retained = self.verify_completion(manifest)
        history = retained.history
        transition = CoreHistoryTransition(
            identity=history.identity,
            restore_id=str(uuid4()),
            intent_digest="b" * 64,
            departed_history_id=history.history_id,
            departed_generation=0,
            backup_history_id=retained.backup_history_id,
            backup_event_id=retained.backup_event_id,
            backup_event_sequence=retained.backup_event_sequence,
            history_id=str(uuid4()),
            cutover_iat=2_000_000_001,
            backup_digest=manifest.archive_digest,
            fingerprint_digest=manifest.fingerprint.digest,
            tail_digest=retained.tail_digest,
            review_digest=retained.review_digest,
            exclusions_digest=retained.exclusions_digest,
            anchor_id=history.anchor_id,
            anchor_digest=history.anchor_digest,
        )
        with closing(connect_existing_database(database_path(self.home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            with transactions.transaction() as scope:
                current = SQLiteHistoryStore(connection, transactions).publish(
                    transition, scope=scope
                )
        provider = SQLiteConversationStorageProvider(
            database_path(self.home),
            expected_identity=history.identity,
            expected_revision=manifest.revision,
            expected_history=current,
        )
        with provider.session() as session, session.transaction() as scope:
            publish_exclusions(session, scope, transition=transition, retention=retained)
            publish_exclusions(session, scope, transition=transition, retention=retained)
            self.assertEqual(
                current_exclusions(session._connection, session.transactions), retained.exclusions
            )
        with native_snapshot(database_path(self.home), manifest.revision, current) as snapshot:
            next_review = capture_retained_tail(
                snapshot,
                backup_history_id=retained.backup_history_id,
                backup_event_id=retained.backup_event_id,
                backup_event_sequence=retained.backup_event_sequence,
            )
        self.assertEqual(next_review.exclusions, retained.exclusions)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute("DROP TRIGGER core_history_exclusions_no_delete")
            connection.execute("DELETE FROM core_history_deletion_exclusions")
            transactions = SQLiteUnitOfWork(connection)
            with (
                transactions.transaction(),
                self.assertRaisesRegex(CoreStorageUnavailable, "inventory"),
            ):
                current_exclusions(connection, transactions)
