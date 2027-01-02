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
        self.selected = self.enterContext(select_core_storage(self.home))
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
            self.enterContext(select_core_storage(self.home))
            .conversation_storage()
            .session(readonly=True) as session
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
            self.enterContext(select_core_storage(self.home))
            .conversation_storage()
            .session() as session,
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
        writer_lost = False
        export = adapter.export_core
        configuration = personal.capture_configuration

        def capture(snapshot, *args, **kwargs):
            observed[:] = [snapshot]
            return export(snapshot, *args, **kwargs)

        def lose_writer(*args, **kwargs):
            nonlocal writer_lost
            result = configuration(*args, **kwargs)
            observed[0]._transactions._connection.rollback()
            writer_lost = True
            return result

        with (
            patch.object(adapter, "export_core", side_effect=capture),
            patch.object(personal, "capture_configuration", side_effect=lose_writer),
            self.assertRaises((CoreStorageUnavailable, TransactionError)) as failure,
        ):
            self.create()
        if not writer_lost:
            raise failure.exception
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
                self.enterContext(select_core_storage(self.home)).conversation_storage()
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
        from unittest.mock import patch
        from uuid import uuid4

        from branespace.data_layer.common.domain_record_fields import backup_objects
        from branespace.data_layer.sqlite.extensions.domain_records import backup
        from tests.integration.domain_records import test_domain_record_commands as fixture
        from tests.support.plugins.lifecycle import install_enable_activate_plugin

        sources = self.root / "plugin-sources"
        fixture._write_plugin(sources)
        install_enable_activate_plugin(self.home, fixture.PLUGIN_ID, sources)
        (activated,) = fixture.list_activated_domain_record_types(
            app_home=self.home,
            plugin_source_roots=(sources,),
        )
        record_ids = []
        for title in ("Retained record", "Next page"):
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
                document={"title": title, "note": "Native fields"},
            )
            self.assertEqual(created.result_state, "created")
            record_ids.append(created.record_id)
        sources.rename(self.root / "offline-plugin-sources")
        with (
            patch.object(backup_objects, "_RECORD_EVENT_PAGE_SIZE", 1),
            patch.object(backup, "_record_events", wraps=backup._record_events) as pages,
        ):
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
            records = copied.execute("SELECT record_id FROM plugin_domain_record_current")
            self.assertCountEqual([row[0] for row in records], record_ids)
            sequences = copied.execute(
                "SELECT sequence FROM events WHERE source='kernel.domain_records' ORDER BY sequence"
            )
            self.assertEqual(
                [call.args[1:] for call in pages.call_args_list],
                [(0, 1)] + [(row[0], 1) for row in sequences],
            )

    def test_repeated_backup_reuses_the_enrolled_history_and_records_new_head(self):
        first = self.create()
        self.verify_completion(first)
        selected = self.enterContext(select_core_storage(self.home))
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

        from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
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


@unittest.skipUnless(os.name == "posix" and os.geteuid() != 0, "ordinary native owner")
class SQLitePreUpdateBackupTests(unittest.TestCase):
    """The candidate captures the old schema before its admission or file replacement."""

    def setUp(self):
        from tests.integration.substrate.restore.custody.test_update_inspection import (
            SQLiteUpdateInspectionTests,
        )
        from tests.integration.substrate.restore.sqlite.test_personal_restore import (
            SQLiteForwardRecoveryTests,
        )
        from tests.integration.substrate.runtime.test_core_storage_maintenance import (
            CoreStorageMaintenanceTests,
        )

        for name in ("cli", "python", "upgrade"):
            setattr(self, name, getattr(CoreStorageMaintenanceTests, name).__get__(self))
        self.approve_probe = SQLiteUpdateInspectionTests.approve_probe.__get__(self)
        self.declare_recovery = SQLiteForwardRecoveryTests.declare_schema_recovery.__get__(self)
        self.restore = SQLiteForwardRecoveryTests.restore.__get__(self)
        CoreStorageMaintenanceTests.setUp(self)

    def candidate(self, body, *, expected=0):
        from tests.integration.substrate.restore.custody.test_update_inspection import PRELUDE

        return self.python(
            PRELUDE
            + """
from branespace.app.runtime.custody.storage import capture_selected_core_update_backup
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.bootstrap.storage.maintenance import capture_settled_binding
expected = inspect_selected_core_update(home, before=before, after=after)
arguments = dict(home=home, expected=expected, directory=home.parent/'backup',
                 admission_directory=home.parent/'anchor')
"""
            + body,
            expected=expected,
        )

    def prepare_candidate(self, *, recovery=True):
        self.upgrade()
        self.approve_probe()
        if recovery:
            self.declare_recovery()

    def test_candidate_native_capture_restores_at_new_schema_and_keeps_files(self):
        self.python(
            """
import sys
from pathlib import Path
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.artifacts import import_artifact
home = Path(sys.argv[1]).resolve()
selected = select_core_storage(home)
import_artifact(home=home, content=b'Synthetic pre-update file', display_name='before.bin',
                media_type='application/octet-stream', command_origin='local.cli',
                storage_provider=selected.conversation_storage(), plugin_source_roots=(Path("""
            + repr(str(CONVERSATION_PLUGIN_SOURCE_ROOT))
            + "),))\n"
        )
        self.prepare_candidate()
        self.candidate("""
from contextlib import closing
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.app.services.backups.personal import create_personal_backup_under_maintenance
from branespace.app.runtime.storage.backup_objects import verify_objects
with personal_storage_maintenance(home) as custody:
    # Ordinary capture cannot silently adopt the candidate artifact.
    try:
        create_personal_backup_under_maintenance(home=home, custody=custody,
            directory=home.parent/'ordinary', admission_directory=home.parent/'anchor')
    except CoreStorageUnavailable as error:
        assert 'Selected storage artifact changed' in str(error), str(error)
    else:
        raise AssertionError('Ordinary admission accepted an uninstalled candidate')
    manifest = capture_selected_core_update_backup(custody=custody, **arguments)
    assert manifest.revision == before.admitted_revision
    assert manifest.objects.object_count == 1
    assert verify_objects(home.parent/'backup', manifest.objects)[0] == 1
    assert capture_settled_binding(home) == before
with closing(connect_readonly_database(database_path(home))) as connection:
    assert connection.execute("SELECT name FROM sqlite_schema WHERE name='maintenance_probe'").fetchone() is None
with closing(connect_readonly_database(home.parent/'backup'/'core.dump')) as connection:
    assert connection.execute("SELECT name FROM sqlite_schema WHERE name='maintenance_probe'").fetchone() is None
print('OLD_SCHEMA_CAPTURED_BY_CANDIDATE_WITHOUT_EARLY_ADMISSION')
""")
        self.cli("storage-maintain")
        self.restore(schema=True)
        self.python("""
import sys
from pathlib import Path
from branespace.app.services.backups.personal_restore import verify_personal_backup
home = Path(sys.argv[1]).resolve()
verify_personal_backup(home=home, backup_directory=home.parent/'backup')
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.substrate.objects import ObjectId
content = b'Synthetic pre-update file'
assert LocalObjectStore(root=home/'objects').get(ObjectId.from_bytes(content)) == content
""")

    def test_undeclared_recovery_refuses_before_enrollment_or_output(self):
        self.prepare_candidate(recovery=False)
        self.candidate("""
from branespace.bootstrap.storage.history import read_history_binding
with personal_storage_maintenance(home) as custody:
    try:
        capture_selected_core_update_backup(custody=custody, **arguments)
    except CoreStorageUnavailable as error:
        assert 'no declared forward schema recovery route' in str(error), str(error)
    else:
        raise AssertionError('Undemonstrated route produced an update backup')
assert not (home.parent/'backup').exists()
assert not (home.parent/'anchor').exists()
assert read_history_binding(home, before.identity) is None
assert capture_settled_binding(home) == before
""")

    def test_changed_scope_and_missing_custody_cannot_capture(self):
        self.prepare_candidate()
        self.candidate("""
with personal_storage_maintenance(home) as custody:
    pass
try:
    capture_selected_core_update_backup(custody=custody, **arguments)
except CoreStorageUnavailable:
    pass
else:
    raise AssertionError('Expired custody captured a backup')
wrong = replace(expected, storage=replace(expected.storage, applied_count=expected.storage.applied_count-1))
with personal_storage_maintenance(home) as custody:
    try:
        capture_selected_core_update_backup(custody=custody, **dict(arguments, expected=wrong))
    except CoreStorageUnavailable:
        pass
    else:
        raise AssertionError('Changed update scope captured a backup')
assert not (home.parent/'backup').exists()
assert not (home.parent/'anchor').exists()
""")

    def test_update_capture_reuses_anchor_without_replaying_an_archive(self):
        self.python("""
import sys
from pathlib import Path
from branespace.app.services.backups.personal import create_personal_backup
home = Path(sys.argv[1]).resolve()
create_personal_backup(home=home, directory=home.parent/'earlier',
                       admission_directory=home.parent/'anchor')
""")
        self.prepare_candidate()
        self.candidate("""
from branespace.bootstrap.storage.history import read_history_binding
from branespace.app.runtime.storage.backup_archive import read_retained_manifest
from branespace.bootstrap.storage.history import exclusive_history
binding = read_history_binding(home, before.identity)
with personal_storage_maintenance(home) as custody:
    manifest = capture_selected_core_update_backup(custody=custody, **dict(arguments, admission_directory=None))
    assert manifest.fingerprint.history == binding.admission
    with exclusive_history(home, custody=custody, binding=binding) as anchor:
        assert read_retained_manifest(home.parent/'backup', anchor) == manifest
    try:
        capture_selected_core_update_backup(custody=custody, **arguments)
    except CoreStorageUnavailable as error:
        assert 'new archive directory' in str(error), str(error)
    else:
        raise AssertionError('Existing archive was overwritten')
    with exclusive_history(home, custody=custody, binding=binding) as anchor:
        assert read_retained_manifest(home.parent/'backup', anchor) == manifest
assert capture_settled_binding(home) == before
""")

    def test_damaged_capture_cannot_satisfy_the_update_prerequisite(self):
        self.prepare_candidate()
        self.candidate("""
from contextlib import closing
from unittest.mock import patch
from branespace.app.runtime.custody import storage
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
original = storage._create_selected_backup_under_maintenance
def damaged(**options):
    result = original(**options)
    with (options['directory']/'core.dump').open('r+b') as stream:
        stream.write(b'invalid native database')
    return result
with personal_storage_maintenance(home) as custody:
    with patch.object(storage, '_create_selected_backup_under_maintenance', side_effect=damaged):
        try:
            capture_selected_core_update_backup(custody=custody, **arguments)
        except CoreStorageUnavailable:
            pass
        else:
            raise AssertionError('Damaged native archive passed update capture')
    try:
        storage.admit_selected_core_update(home, custody=custody, expected=expected)
    except CoreStorageUnavailable as error:
        assert 'backup/recovery route' in str(error), str(error)
    else:
        raise AssertionError('Incomplete backup integration admitted schema work')
assert (home.parent/'backup'/'core.dump').exists()
assert capture_settled_binding(home) == before
with closing(connect_readonly_database(database_path(home))) as connection:
    assert connection.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
    assert connection.execute("SELECT name FROM sqlite_schema WHERE name='maintenance_probe'").fetchone() is None
""")


_UPDATE_BACKUP_JOURNAL = """
from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import patch
from branespace.app.runtime.custody import personal_backup, storage
from branespace.app.runtime.custody.registration_update import RegistrationUpdatePlan
from branespace.app.runtime.desktop.files import DesktopServiceError, read_json, write_bytes, json_bytes
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.bootstrap.home.installed_runtime import InstalledRuntimeMetadata, persist_installed_runtime_metadata
from branespace.bootstrap.storage.maintenance import capture_maintenance_state, stage_maintenance
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database, connect_readonly_database, database_path)
user = home.parent/'user'
user.mkdir(mode=0o700)
paths = ServicePaths(home, user, sys.platform)
paths.prepare()
metadata = persist_installed_runtime_metadata(home, InstalledRuntimeMetadata.create(
    shell_port=49152).mark_initial_pairing_issued())
selection = DesktopSelection(WebShellLaunchSpec(
    compatibility_record_path=home.parent/'release.json',
    expected_compatibility_record_sha256='sha256:'+'a'*64,
    compatibility_lock_path=home.parent/'lock.json', shell_archive_path=home.parent/'shell.tar.gz',
    core_wheel_path=home.parent/'core.whl', integration_contract_path=home.parent/'contract.md',
    app_home=home), metadata.installation_id, Path(sys.executable).absolute())
plan = RegistrationUpdatePlan(str(uuid4()), selection, replace(selection, spec=replace(
    selection.spec, expected_compatibility_record_sha256='sha256:'+'b'*64)), before, after, False)
consumer = SimpleNamespace(paths=paths, selection=selection)
attempt = home.parent/'attempt'
attempt.mkdir(mode=0o700)
record_path = attempt/('backup-'+selection.installation_id+'.json')
if expected.storage.database_backup_required:
    storage.inspect_selected_core_update_backup(home, expected=expected)
personal_backup.stage_update_backups(attempt, (plan,), (expected,))
capture_ids = read_json(record_path)['capture_ids']
archive = attempt/('backup-capture-'+capture_ids[-1]) if capture_ids else None
def capture(custody):
    personal_backup.capture_update_backups(attempt, (consumer,), (plan,), (expected,), {home: custody})
    return personal_backup.update_backup_arguments(attempt, plan, scope=expected)
def refuse(operation, message):
    try:
        operation()
    except (CoreStorageUnavailable, DesktopServiceError, FileNotFoundError):
        return
    raise AssertionError(message)
"""


@unittest.skipUnless(os.name == "posix" and os.geteuid() != 0, "ordinary native owner")
class SQLiteUpdateBackupAdmissionTests(unittest.TestCase):
    setUp = SQLitePreUpdateBackupTests.setUp
    candidate = SQLitePreUpdateBackupTests.candidate
    prepare_candidate = SQLitePreUpdateBackupTests.prepare_candidate

    def exercise(self, body):
        self.prepare_candidate()
        return self.candidate(_UPDATE_BACKUP_JOURNAL + body)

    def test_windows_vm_schema_fixture_requires_and_verifies_real_preupdate_backup(self):
        from tests.unit.release.web_shell_delivery.windows_tasks import running_package_support

        support = running_package_support
        support.prepare_schema_candidate(self.source / "branespace")
        with self.assertRaisesRegex(AssertionError, "already prepared"):
            support.prepare_schema_candidate(self.source / "branespace")
        journal = _UPDATE_BACKUP_JOURNAL.replace(
            "attempt = home.parent/'attempt'",
            "attempt = paths.directory.parent.parent/'package-updates'/plan.update_id\n"
            "attempt.parent.mkdir(mode=0o700)",
        )
        self.candidate(
            journal
            + "\nimport importlib.util\nfixture_path = "
            + repr(str(Path(support.__file__).resolve()))
            + "\n"
            + """
spec = importlib.util.spec_from_file_location('vm_fixture', fixture_path)
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
assert expected.storage.database_backup_required
assert [(item.version, item.name) for item in expected.storage.pending] == [
    ('9999', 'windows_backup_probe')]
with personal_storage_maintenance(home) as custody:
    options = capture(custody)
    assert capture_settled_binding(home) == before
    result = storage.admit_selected_core_update(home, custody=custody, expected=expected, **options)
    assert result.applied_count == 1
assert capture_settled_binding(home) == after
result = fixture.verify_schema_backup(home, paths, before, selection.installation_id, plan.update_id)
assert result['required_backup_verified'] and result['backup_has_preupdate_schema']
assert result['updated_schema_verified']
record = read_json(record_path)
write_bytes(record_path, json_bytes({**record, 'manifest_digest': '0'*64}), replace=True)
try:
    fixture.verify_schema_backup(home, paths, before, selection.installation_id, plan.update_id)
except AssertionError:
    pass
else:
    raise AssertionError('The fixture accepted a mismatched capture receipt')
write_bytes(record_path, json_bytes(record), replace=True)
with (archive/'core.dump').open('r+b') as stream:
    stream.write(b'damaged disposable native backup')
refuse(lambda: fixture.verify_schema_backup(
    home, paths, before, selection.installation_id, plan.update_id),
    'The fixture accepted a damaged native archive')
assert capture_settled_binding(home) == after
"""
        )

    def test_package_participant_captures_before_admission_and_never_repeats_backup(self):
        self.exercise("""
import os, threading
from branespace.app.runtime.custody.direct_update import _PackageOwnerUpdate
with personal_storage_maintenance(home) as custody:
    participant = _PackageOwnerUpdate.__new__(_PackageOwnerUpdate)
    participant._owner, participant._active = (os.getpid(), threading.get_ident()), True
    participant.state, participant.attempt = 'stopped', attempt
    participant.snapshot = SimpleNamespace(consumers=(consumer,), require_current=lambda: None)
    participant.inspected = SimpleNamespace(plans=(plan,), scopes=(expected,))
    participant._storage = {home: custody}
    # This fixture exercises real storage and journals. Separate native package
    # tests establish application fingerprint, UID and registration custody.
    participant._unchanged = lambda **kw: None
    refuse(participant.publish, 'Admitted before backup')
    assert participant.backup() == 'backed_up'
    assert read_json(attempt/'state.json')['phase'] == 'backed_up'
    assert capture_settled_binding(home) == before
    assert read_json(record_path)['manifest_digest']
    refuse(participant.backup, 'Repeated backup')
    with patch('branespace.app.runtime.custody.direct_update.publish_registration_update'):
        assert participant.publish() == 'selected'
    assert capture_settled_binding(home) == after
""")

    def test_package_repair_rechecks_native_custody_scope_and_recovers_lost_backup_ack(self):
        self.exercise("""
import os, threading
from branespace.app.runtime.custody.direct_repair import _PackageOwnerRepair
write = personal_backup.write_bytes
def lost(path, data, **kwargs):
    if path == record_path and kwargs.get('replace'):
        raise OSError('lost fixture receipt')
    return write(path, data, **kwargs)
with personal_storage_maintenance(home) as custody:
    with patch.object(personal_backup, 'write_bytes', side_effect=lost):
        try:
            capture(custody)
        except OSError:
            pass
        else:
            raise AssertionError('Receipt was not interrupted')
    participant = _PackageOwnerRepair.__new__(_PackageOwnerRepair)
    participant._owner, participant._active = (os.getpid(), threading.get_ident()), True
    participant.state, participant.attempt = 'stopped', attempt
    participant.snapshot = SimpleNamespace(consumers=(consumer,), require_current=lambda: None)
    # A running owner's initial inspection cannot open storage until native
    # maintenance custody has been recovered; its scope is deliberately absent.
    participant.inspected = SimpleNamespace(plans=(plan,), scopes=(None,))
    participant._storage, participant._unchanged = {home: custody}, lambda **kw: None
    with patch.object(storage, 'capture_selected_core_update_backup', side_effect=AssertionError('Recapture')):
        assert participant.backup() == 'backed_up'
    assert read_json(record_path)['manifest_digest']
    assert capture_settled_binding(home) == before
    refuse(participant.backup, 'Repeated repair backup command')
""")

    def test_windows_participant_captures_before_schema_admission(self):
        self.exercise("""
import os, threading
from branespace.app.runtime.custody.updates import _WindowsPackagePreparation
with personal_storage_maintenance(home) as custody:
    participant = _WindowsPackagePreparation.__new__(_WindowsPackagePreparation)
    participant.owner, participant.active = (os.getpid(), threading.get_ident()), True
    participant.state, participant.attempt = 'stopped', attempt
    participant.installed = home.parent/'application'
    participant.scopes = (expected,)
    participant.preparation = SimpleNamespace(
        snapshot=SimpleNamespace(consumers=(consumer,), require_current=lambda: None),
        plans=(plan,), storage={home: custody}, update_id=plan.update_id, selection_digest='c'*64)
    refuse(participant.admit, 'Admitted before backup')
    with patch('branespace.app.runtime.custody.application.windows_update_reservation'), \
         patch('branespace.app.runtime.web_shell.release_custody.verify_web_shell_release'):
        assert participant.hold() == 'held'
        assert participant.backup() == 'backed_up'
        assert participant.hold() == 'held'
        assert capture_settled_binding(home) == before
        assert read_json(record_path)['backup_required'] and read_json(record_path)['manifest_digest']
        refuse(participant.backup, 'Repeated Windows backup')
        assert participant.admit() == 'admitted'
    assert capture_settled_binding(home) == after
    assert read_json(attempt/'state.json')['phase'] == 'storage_admitted'
    with closing(connect_readonly_database(database_path(home))) as connection:
        assert connection.execute("SELECT name FROM sqlite_schema WHERE name='maintenance_probe'").fetchone()
""")

    def test_recorded_native_backup_admits_schema_and_restores_forward(self):
        self.exercise("""
with personal_storage_maintenance(home) as custody:
    options = capture(custody)
    assert capture_settled_binding(home) == before
    assert read_json(record_path)['backup_required']
    result = storage.admit_selected_core_update(home, custody=custody, expected=expected, **options)
    assert result.applied_count == 1
    assert capture_settled_binding(home) == after
    with patch.object(storage, 'maintain_selected_core_under_maintenance', side_effect=AssertionError('Replayed DDL')):
        observed = storage.admit_selected_core_update(home, custody=custody, expected=expected, **options)
        assert observed.applied_count == 0
from branespace.app.services.backups.personal_restore import prepare_personal_restore, apply_personal_restore
record = prepare_personal_restore(home=home, backup_directory=archive, safety_directory=home.parent/'safety')
assert record.intent.recovery.requires_preparation and record.intent.recovery.prepared
restored = apply_personal_restore(home=home, restore_id=record.intent.restore_id,
                                 review_digest=record.intent.review_ack_digest)
assert restored.phase == 'settled'
assert select_core_storage(home).binding == after
with closing(connect_readonly_database(database_path(home))) as connection:
    assert connection.execute("SELECT name FROM sqlite_schema WHERE name='maintenance_probe'").fetchone()
""")

    def test_lost_database_admission_ack_publishes_without_repeating_mutation(self):
        self.exercise("""
with personal_storage_maintenance(home) as custody:
    options = capture(custody)
    with patch('branespace.app.runtime.storage.maintenance.publish_maintained_binding',
               side_effect=OSError('Synthetic lost admission acknowledgement')):
        try:
            storage.admit_selected_core_update(home, custody=custody, expected=expected, **options)
        except OSError:
            pass
        else:
            raise AssertionError('Lost acknowledgement reported success')
    assert capture_maintenance_state(home) == (before, expected.intent)
    options = personal_backup.update_backup_arguments(attempt, plan, publication=expected.intent)
    with patch.object(storage, 'maintain_selected_core_under_maintenance',
                      side_effect=AssertionError('Replayed migration')):
        result = storage.resume_selected_core_update(home, custody=custody, expected=expected.intent, **options)
    assert result.applied_count == 0 and capture_settled_binding(home) == after
""")

    def test_unstarted_intent_resumes_once_using_the_original_backup(self):
        self.exercise("""
with personal_storage_maintenance(home) as custody:
    options = capture(custody)
    stage_maintenance(home, expected.intent)
    with patch.object(storage, 'capture_selected_core_update_backup', side_effect=AssertionError('Recaptured backup')):
        options = personal_backup.update_backup_arguments(attempt, plan, publication=expected.intent)
        result = storage.resume_selected_core_update(home, custody=custody, expected=expected.intent, **options)
    assert result.applied_count == 1 and capture_settled_binding(home) == after
""")

    def test_missing_corrupt_or_foreign_receipt_cannot_admit(self):
        self.exercise("""
with personal_storage_maintenance(home) as custody:
    refuse(lambda: personal_backup.update_backup_arguments(attempt, plan, scope=expected), 'Missing capture accepted')
    options = capture(custody)
    saved = read_json(record_path)
    refuse(lambda: personal_backup.stage_update_backups(attempt, (plan,), (expected,)), 'Capture receipt overwritten')
    assert read_json(record_path) == saved
    foreign = replace(plan, update_id=str(uuid4()))
    refuse(lambda: personal_backup.update_backup_arguments(attempt, foreign, scope=expected),
           'Foreign attempt accepted')
    for altered in ({}, dict(options, backup_manifest_digest='f'*64)):
        refuse(lambda: storage.admit_selected_core_update(home, custody=custody, expected=expected, **altered),
               'Unbound backup admitted DDL')
    with (archive/'core.dump').open('r+b') as stream:
        stream.write(b'Corrupt native archive')
    refuse(lambda: storage.admit_selected_core_update(home, custody=custody, expected=expected, **options),
           'Corrupt archive admitted DDL')
assert capture_maintenance_state(home) == (before, None)
with closing(connect_readonly_database(database_path(home))) as connection:
    assert connection.execute("SELECT name FROM sqlite_schema WHERE name='maintenance_probe'").fetchone() is None
""")

    def test_uncertain_backup_ack_is_retained_without_recapture(self):
        self.exercise("""
original = personal_backup.write_bytes
def lost(path, raw, **kwargs):
    if path == record_path and kwargs.get('replace'):
        raise OSError('Synthetic lost receipt publication')
    return original(path, raw, **kwargs)
with personal_storage_maintenance(home) as custody:
    with patch.object(personal_backup, 'write_bytes', side_effect=lost):
        try:
            capture(custody)
        except OSError:
            pass
        else:
            raise AssertionError('Lost capture publication reported success')
    assert (archive/'core.dump').is_file()
    assert read_json(record_path)['manifest_digest'] is None
    refuse(lambda: personal_backup.update_backup_arguments(attempt, plan, scope=expected),
           'Unrecorded capture accepted')
    from branespace.data_layer.sqlite.runtime.personal_backup import SQLitePersonalCoreBackup
    with patch.object(SQLitePersonalCoreBackup, 'capture', side_effect=AssertionError('Recaptured archive')):
        refuse(lambda: capture(custody), 'Uncertain archive recaptured')
assert capture_settled_binding(home) == before
""")

    def test_partial_ddl_or_migration_receipts_never_become_code_only_repair(self):
        self.exercise("""
with personal_storage_maintenance(home) as custody:
    options = capture(custody)
    stage_maintenance(home, expected.intent)
    with closing(connect_existing_database(database_path(home))) as connection:
        connection.execute('CREATE TABLE maintenance_probe (value TEXT NOT NULL)')
    with patch.object(storage, 'maintain_selected_core_under_maintenance',
                      side_effect=AssertionError('Replayed partial DDL')):
        refuse(lambda: storage.resume_selected_core_update(home, custody=custody, expected=expected.intent, **options),
               'Unreceipted partial DDL replayed')
    # Simulate committed migration receipts without the final canonical admission.
    from branespace.data_layer.sqlite.database.manager import load_migrations, run_migrations
    with closing(connect_existing_database(database_path(home))) as connection:
        connection.execute('DROP TABLE maintenance_probe')
        run_migrations(connection, load_migrations())
    with patch.object(storage, 'maintain_selected_core_under_maintenance',
                      side_effect=AssertionError('Replayed uncertain schema')):
        missing_archive = {'source_migration_digest': expected.storage.applied_migration_digest}
        for supplied in (options, missing_archive):
            refuse(lambda: storage.resume_selected_core_update(
                home, custody=custody, expected=expected.intent, **supplied),
                   'Completed DDL without canonical admission was considered code-only')
assert capture_maintenance_state(home) == (before, expected.intent)
""")

    def test_code_only_record_needs_no_backup_or_recovery_anchor(self):
        self.upgrade(migration=False)
        self.candidate(
            _UPDATE_BACKUP_JOURNAL
            + """
from branespace.bootstrap.storage.history import read_history_binding
with personal_storage_maintenance(home) as custody:
    with patch.object(storage, 'capture_selected_core_update_backup', side_effect=AssertionError('Unneeded backup')):
        options = capture(custody)
    assert options == {'source_migration_digest': expected.storage.migration_digest}
    assert read_history_binding(home, before.identity) is None
    assert archive is None and not list(attempt.glob('backup-capture-*'))
    stage_maintenance(home, expected.intent)
    result = storage.resume_selected_core_update(home, custody=custody, expected=expected.intent, **options)
    assert result.applied_count == 0 and capture_settled_binding(home) == after
"""
        )
