"""Personal recovery through real host custody and SQLite native replacement."""

import hashlib
import os
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.conversations import create_text_message
from branespace.app.services.backups import personal_restore as coordinator
from branespace.app.services.backups.personal_restore import (
    apply_personal_restore,
    inspect_personal_restore,
    prepare_personal_restore,
    reconcile_personal_restore,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.storage.runtime import personal_storage_runtime
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.runtime.personal_restore import _PreparedReplacement
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.sqlite import test_personal_backup as backup_fixture
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT


@unittest.skipUnless(os.name == "posix", "personal archive custody currently requires POSIX")
class SQLitePersonalRestoreTests(unittest.TestCase):
    setUp = backup_fixture.SQLitePersonalBackupTests.setUp
    create = backup_fixture.SQLitePersonalBackupTests.create
    artifact = backup_fixture.SQLitePersonalBackupTests.artifact

    def later_message(self):
        self.selected = self.enterContext(select_core_storage(self.home))
        return create_text_message(
            home=self.home,
            storage_provider=self.selected.conversation_storage(),
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            text="Synthetic newer message retained for review",
            command_origin="local.cli",
        )

    def prepare(self):
        return prepare_personal_restore(
            home=self.home,
            backup_directory=self.directory,
            safety_directory=self.root / "safety",
            clock=lambda: 1792340000,
        )

    def apply(self, record):
        return apply_personal_restore(
            home=self.home,
            restore_id=record.intent.restore_id,
            review_digest=record.intent.review_ack_digest,
        )

    def test_native_database_and_files_restore_the_same_instance_with_new_history(self):
        content = b"Synthetic physical bytes\0" * 100_000
        artifact = self.artifact(content)
        backup = self.create()
        later = self.later_message()
        record = self.prepare()
        self.assertEqual(record.phase, "prepared")
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(self.home)
        review = inspect_personal_restore(home=self.home, restore_id=record.intent.restore_id)
        self.assertTrue(review["admission_matches"])
        self.assertGreater(review["event_count"], 0)
        objects = LocalObjectStore(root=self.home / "objects")
        objects.delete(ObjectId(artifact.content_object_id))
        finished = self.apply(record)
        self.assertEqual(finished.phase, "settled")
        selected = self.enterContext(select_core_storage(self.home))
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
        self.assertTrue((Path(record.intent.safety_directory) / "core.dump").is_file())
        self.assertEqual(
            reconcile_personal_restore(home=self.home, restore_id=record.intent.restore_id),
            finished,
        )

    def test_later_permanent_deletion_remains_hidden_after_restoration(self):
        from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
        from branespace.kernel.domain.governance.identity import PrincipalScope

        def service():
            selected = self.enterContext(select_core_storage(self.home))
            return AgentSessionService(
                app_home=self.home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                storage_provider=selected.conversation_storage(),
            )

        arguments = dict(command_origin="local.cli", authority_scope="test:restore")
        doomed = service().create_session(**arguments, idempotency_key="create").session.session_id
        self.create()
        service().archive_session(**arguments, session_id=doomed, idempotency_key="archive")
        service().delete_archived_session(**arguments, session_id=doomed, idempotency_key="delete")
        record = self.prepare()
        review = inspect_personal_restore(home=self.home, restore_id=record.intent.restore_id)
        self.assertTrue(any(item["kind"] == "permanent_deletion" for item in review["entries"]))
        self.apply(record)
        with (
            select_core_storage(self.home) as selected,
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            identity = session.local_identity.read()
            scope = PrincipalScope(identity.principal_id, identity.private_space_id)
            self.assertIsNone(session.conversations.get_private_session(doomed, scope))
            self.assertIsNone(session.ownership.get_owned(doomed, scope))
            self.assertNotIn(
                doomed,
                [
                    item.conversation_id
                    for item in session.conversations.list_private_sessions(
                        scope, limit=100, include_archived=True
                    )
                ],
            )

    def test_second_restore_preserves_deletions_captured_by_the_first_restore(self):
        from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
        from branespace.kernel.domain.governance.identity import PrincipalScope

        def service():
            selected = self.enterContext(select_core_storage(self.home))
            return AgentSessionService(
                app_home=self.home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                storage_provider=selected.conversation_storage(),
            )

        arguments = dict(command_origin="local.cli", authority_scope="test:repeated-restore")
        visible = (
            service().create_session(**arguments, idempotency_key="visible").session.session_id
        )
        doomed = service().create_session(**arguments, idempotency_key="doomed").session.session_id
        self.create()
        service().archive_session(**arguments, session_id=doomed, idempotency_key="archive")
        service().delete_archived_session(**arguments, session_id=doomed, idempotency_key="delete")
        first = self.apply(self.prepare())
        second = prepare_personal_restore(
            home=self.home,
            backup_directory=self.directory,
            safety_directory=self.root / "second-safety",
            clock=lambda: 1792340001,
        )
        self.assertNotEqual(second.intent.history_id, first.admission.history_id)
        review = inspect_personal_restore(home=self.home, restore_id=second.intent.restore_id)
        self.assertTrue(any(item["kind"] == "permanent_deletion" for item in review["entries"]))
        self.apply(second)
        with (
            select_core_storage(self.home) as selected,
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            identity = session.local_identity.read()
            scope = PrincipalScope(identity.principal_id, identity.private_space_id)
            self.assertIsNone(session.conversations.get_private_session(doomed, scope))
            self.assertEqual(
                [
                    item.conversation_id
                    for item in session.conversations.list_private_sessions(
                        scope, limit=1, include_archived=True
                    )
                ],
                [visible],
            )

    def assert_phase(self, record, phase):
        inspected = inspect_personal_restore(home=self.home, restore_id=record.intent.restore_id)
        self.assertEqual(inspected["phase"], phase)
        if phase != "settled":
            with self.assertRaises(CoreStorageUnavailable):
                select_core_storage(self.home)

    def test_lost_replacement_ack_is_observed_without_dispatching_twice(self):
        self.create()
        self.later_message()
        record = self.prepare()
        replace = _PreparedReplacement.replace
        dispatches = []

        def lost_ack(prepared):
            replace(prepared)
            dispatches.append(1)
            raise ConnectionError("synthetic lost native acknowledgment")

        with (
            patch.object(_PreparedReplacement, "replace", lost_ack),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "entered")
        with patch.object(_PreparedReplacement, "replace", side_effect=AssertionError("replay")):
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
            settled = reconcile_personal_restore(
                home=self.home, restore_id=record.intent.restore_id
            )
        self.assertEqual(settled.phase, "settled")
        self.assertEqual(dispatches, [1])

    def test_unconfirmed_replacement_stays_closed_and_is_never_retried(self):
        self.create()
        later = self.later_message()
        record = self.prepare()
        with (
            patch.object(
                _PreparedReplacement, "replace", side_effect=ConnectionError("interrupted")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "entered")
        with (
            patch.object(_PreparedReplacement, "replace", side_effect=AssertionError("replay")),
            self.assertRaises(CoreStorageUnavailable),
        ):
            reconcile_personal_restore(home=self.home, restore_id=record.intent.restore_id)
        self.assert_phase(record, "entered")
        with closing(connect_database(database_path(self.home))) as connection:
            self.assertIsNotNone(
                connection.execute(
                    "SELECT id FROM branes WHERE id = ?", (later.message_id,)
                ).fetchone()
            )

    def test_lost_history_ack_finishes_physical_files_without_replacement(self):
        artifact = self.artifact(b"Synthetic interrupted restore object")
        self.create()
        self.later_message()
        record = self.prepare()
        objects = LocalObjectStore(root=self.home / "objects")
        objects.delete(ObjectId(artifact.content_object_id))
        observe = coordinator.observe_restore_publication

        def lost_ack(*args):
            observe(*args)
            raise OSError("synthetic lost history acknowledgment")

        with (
            patch.object(coordinator, "observe_restore_publication", lost_ack),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "published")
        self.assertFalse(objects.exists(ObjectId(artifact.content_object_id)))
        with patch.object(_PreparedReplacement, "replace", side_effect=AssertionError("replay")):
            settled = reconcile_personal_restore(
                home=self.home, restore_id=record.intent.restore_id
            )
        self.assertEqual(settled.phase, "settled")
        self.assertEqual(
            objects.get(ObjectId(artifact.content_object_id)),
            b"Synthetic interrupted restore object",
        )

    def test_lost_final_ack_does_not_replay_files_or_replace_native_database(self):
        self.create()
        self.later_message()
        record = self.prepare()
        with (
            patch.object(
                coordinator, "settle_restore_record", side_effect=OSError("lost final ack")
            ),
            self.assertRaises(OSError),
        ):
            self.apply(record)
        selected = select_core_storage(self.home)
        with (
            patch.object(
                _PreparedReplacement, "replace", side_effect=AssertionError("native replay")
            ),
            patch.object(coordinator, "restore_objects", side_effect=AssertionError("file replay")),
        ):
            settled = reconcile_personal_restore(
                home=self.home, restore_id=record.intent.restore_id
            )
            repeated = reconcile_personal_restore(
                home=self.home, restore_id=record.intent.restore_id
            )
        self.assertEqual(settled, repeated)
        self.assertEqual(settled.phase, "settled")
        self.assertEqual(selected.binding, select_core_storage(self.home).binding)

    def test_wrong_review_or_corrupt_file_archive_cannot_enter_replacement(self):
        self.artifact(b"Synthetic guarded physical file")
        self.create()
        self.later_message()
        record = self.prepare()
        archive = self.directory / "objects.zip"
        original = archive.read_bytes()
        with patch.object(
            _PreparedReplacement, "replace", side_effect=AssertionError("unreviewed")
        ):
            with self.assertRaises(CoreStorageUnavailable):
                apply_personal_restore(
                    home=self.home, restore_id=record.intent.restore_id, review_digest="0" * 64
                )
            archive.write_bytes(b"invalid physical archive")
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
        self.assert_phase(record, "prepared")
        archive.write_bytes(original)
        self.assertEqual(self.apply(record).phase, "settled")

    def test_intervening_database_write_requires_fresh_review(self):
        self.create()
        self.later_message()
        record = self.prepare()
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute("BEGIN IMMEDIATE")
            SQLiteEventStore(connection).append(
                event_type="test.out_of_band", source="test", actor_id=None, payload={}
            )
            connection.execute("COMMIT")
        with (
            patch.object(
                _PreparedReplacement, "replace", side_effect=AssertionError("changed database")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "prepared")

    def test_running_instance_blocks_restore_preparation(self):
        self.create()
        with personal_storage_runtime(self.home), self.assertRaises(CoreStorageUnavailable):
            self.prepare()
        self.assertFalse((self.root / "safety").exists())
        self.assertEqual(self.prepare().phase, "prepared")

    def test_native_exclusion_holds_across_database_replacement_commit(self):
        self.create()
        self.later_message()
        record = self.prepare()
        replace = _PreparedReplacement.replace
        observations = []

        def require_exclusion():
            with closing(sqlite3.connect(database_path(self.home), timeout=0)) as other:
                with self.assertRaises(sqlite3.OperationalError) as caught:
                    other.execute("SELECT COUNT(*) FROM events").fetchone()
                self.assertIn("locked", str(caught.exception).lower())
            observations.append(1)

        def inspect_exclusion(prepared):
            require_exclusion()
            result = replace(prepared)
            require_exclusion()
            return result

        with patch.object(_PreparedReplacement, "replace", inspect_exclusion):
            self.assertEqual(self.apply(record).phase, "settled")
        self.assertEqual(observations, [1, 1])

    def test_corrupted_native_archive_is_refused_before_database_replacement(self):
        self.create()
        self.later_message()
        record = self.prepare()
        native = self.directory / "core.dump"
        original = native.read_bytes()
        native.write_bytes(b"invalid native archive")
        with (
            patch.object(
                _PreparedReplacement, "replace", side_effect=AssertionError("invalid archive")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "prepared")
        native.write_bytes(original)
        self.assertEqual(self.apply(record).phase, "settled")


class SQLiteForwardRecoveryTests(unittest.TestCase):
    """Fresh process/source revisions exercise the real archive and admission chain."""

    def setUp(self):
        from tests.integration.substrate.runtime.test_core_storage_maintenance import (
            CoreStorageMaintenanceTests,
        )

        self.cli = CoreStorageMaintenanceTests.cli.__get__(self)
        self.python = CoreStorageMaintenanceTests.python.__get__(self)
        self.upgrade = CoreStorageMaintenanceTests.upgrade.__get__(self)
        CoreStorageMaintenanceTests.setUp(self)
        self.python("""
import sys
from pathlib import Path
from branespace.app.services.backups.personal import create_personal_backup
home = Path(sys.argv[1]).resolve()
backup = create_personal_backup(home=home, directory=home.parent/'backup',
                               admission_directory=home.parent/'anchor')
assert backup.revision.revision == 1
""")

    def restore(self, *, lost_ack=False, schema=False):
        source = """
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.backups.personal_restore import (
    prepare_personal_restore, apply_personal_restore, reconcile_personal_restore)
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.runtime.personal_restore import _PreparedReplacement, SQLitePersonalCoreRestoration
from branespace.kernel.domain.substrate.storage import (
    CORE_HISTORY_TRANSITION_EVENT, CORE_PROVIDER_ADMITTED_EVENT)
home = Path(sys.argv[1]).resolve()
before = capture_settled_binding(home)
assert before.selection_revision == 2
record = prepare_personal_restore(home=home, backup_directory=home.parent/'backup',
                                 safety_directory=home.parent/'safety')
assert record.intent.recovery.source.revision == 1
assert record.intent.recovery.target == before.admitted_revision
arguments = dict(home=home, restore_id=record.intent.restore_id,
                 review_digest=record.intent.review_ack_digest)
"""
        if schema:
            source += """
from hashlib import file_digest
prepared_path = home.parent/'safety'/'prepared-core.dump'
assert prepared_path.is_file()
assert record.intent.recovery.requires_preparation and record.intent.recovery.prepared
assert record.intent.recovery.prepared_fingerprint_digest != record.intent.backup.fingerprint_digest
with (home.parent/'backup'/'core.dump').open('rb') as stream:
    assert file_digest(stream, 'sha256').hexdigest() == record.intent.backup.archive_digest
"""
        if lost_ack:
            source += """
original = _PreparedReplacement.replace
def lost(self):
    original(self)
    raise RuntimeError('Synthetic lost native acknowledgement')
with patch.object(_PreparedReplacement, 'replace', lost):
    try:
        apply_personal_restore(**arguments)
    except RuntimeError:
        pass
    else:
        raise AssertionError('Lost acknowledgement was accepted')
with (
    patch.object(_PreparedReplacement, 'replace', side_effect=AssertionError('Replayed restore')),
    patch.object(SQLitePersonalCoreRestoration, 'prepare_recovery',
                 side_effect=AssertionError('Repeated preparation')),
):
    result = reconcile_personal_restore(home=home, restore_id=record.intent.restore_id)
"""
        else:
            source += "result = apply_personal_restore(**arguments)\n"
        source += """
assert result.phase == 'settled'
selected = select_core_storage(home)
assert selected.binding == before
with selected.conversation_storage().session(readonly=True) as session, session.read_snapshot():
    assert session.history.current() == result.admission
with closing(connect_readonly_database(database_path(home))) as connection:
    assert connection.execute('SELECT count(*) FROM events WHERE event_type=?',
                              (CORE_PROVIDER_ADMITTED_EVENT,)).fetchone()[0] == 0
    rows = connection.execute('SELECT payload_json FROM events WHERE event_type=?',
                              (CORE_HISTORY_TRANSITION_EVENT,)).fetchall()
    assert len(rows) == 1
assert reconcile_personal_restore(home=home, restore_id=record.intent.restore_id) == result
print('RESTORED_WITH_CURRENT_ARTIFACT_AND_CANONICAL_RECOVERY')
"""
        if schema:
            source += """
with closing(connect_readonly_database(database_path(home))) as connection:
    assert connection.execute("SELECT name FROM sqlite_schema WHERE name='maintenance_probe'").fetchone() is not None
    canonical = __import__('json').loads(rows[0]['payload_json'])['recovery']
    assert canonical['prepared_fingerprint_digest'] == record.intent.recovery.prepared_fingerprint_digest
    assert canonical['source_migration_digest'] != canonical['migration_digest']
"""
        self.assertIn("RESTORED_WITH_CURRENT_ARTIFACT", self.python(source).stdout)

    def test_code_only_update_restores_prior_backup_and_allows_later_admission(self):
        self.upgrade(migration=False)
        self.cli("storage-maintain")
        self.restore()
        self.upgrade(migration=False)
        self.cli("storage-maintain")
        self.cli("init")

    def test_lost_native_acknowledgement_reconciles_without_replacing_again(self):
        self.upgrade(migration=False)
        self.cli("storage-maintain")
        self.restore(lost_ack=True)

    def test_undeclared_schema_change_refuses_before_recovery_custody(self):
        self.upgrade(migration=True)
        self.cli("storage-maintain")
        self.python("""
import sys
from pathlib import Path
from branespace.app.services.backups.personal_restore import prepare_personal_restore
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
home = Path(sys.argv[1]).resolve()
before = select_core_storage(home).binding
try:
    prepare_personal_restore(home=home, backup_directory=home.parent/'backup',
                             safety_directory=home.parent/'safety')
except CoreStorageUnavailable as error:
    assert 'no declared forward schema recovery route' in str(error), str(error)
else:
    raise AssertionError('Undeclared schema recovery was admitted')
assert not (home.parent/'safety').exists()
assert select_core_storage(home).binding == before
""")

    def declare_schema_recovery(self):
        script = (
            self.source
            / "branespace/data_layer/sqlite/migrations/substrate/9999_maintenance_probe.sql"
        )
        catalog = self.source / "branespace/data_layer/sqlite/database/recovery_catalog.py"
        digest = hashlib.sha256(script.read_bytes()).hexdigest()
        catalog.write_text(
            catalog.read_text()
            + (
                "\n# Exact synthetic declaration in the copied trusted test artifact.\n"
                "APPROVED_FORWARD_RECOVERY_MIGRATIONS = (CoreStorageMigration("
                f"'9999', 'maintenance_probe', '{digest}'),)\n"
            )
        )

    def test_schema_update_restores_preupdate_backup_at_current_schema_and_revision(self):
        self.upgrade(migration=True)
        self.declare_schema_recovery()
        self.cli("storage-maintain")
        self.restore(schema=True)
        self.cli("init")
        self.upgrade(migration=False)
        self.cli("storage-maintain")
        self.cli("init")

    def test_schema_recovery_reconciles_lost_replacement_ack_without_replay(self):
        self.upgrade(migration=True)
        self.declare_schema_recovery()
        self.cli("storage-maintain")
        self.restore(schema=True, lost_ack=True)
        self.cli("init")

    def test_changed_prepared_schema_archive_cannot_enter_replacement(self):
        self.upgrade(migration=True)
        self.declare_schema_recovery()
        self.cli("storage-maintain")
        self.python("""
import sys
from pathlib import Path
from unittest.mock import patch
from branespace.app.services.backups.personal_restore import (
    prepare_personal_restore, apply_personal_restore, inspect_personal_restore,
)
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.data_layer.sqlite.runtime.personal_restore import _PreparedReplacement
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
home = Path(sys.argv[1]).resolve()
before = capture_settled_binding(home)
record = prepare_personal_restore(home=home, backup_directory=home.parent/'backup',
                                  safety_directory=home.parent/'safety')
with (home.parent/'safety'/'prepared-core.dump').open('ab') as stream:
    stream.write(b'Synthetic changed prepared archive')
with patch.object(_PreparedReplacement, 'replace', side_effect=AssertionError('Replacement dispatched')):
    try:
        apply_personal_restore(home=home, restore_id=record.intent.restore_id,
                               review_digest=record.intent.review_ack_digest)
    except CoreStorageUnavailable as error:
        assert 'prepared recovery bytes changed' in str(error), str(error)
    else:
        raise AssertionError('Changed prepared archive was accepted')
assert capture_settled_binding(home) == before
observed = inspect_personal_restore(home=home, restore_id=record.intent.restore_id)
assert observed['phase'] == 'prepared' and observed['admission_matches']
""")

    def test_interrupted_schema_preparation_preserves_live_admission_and_never_adopts_output(self):
        self.upgrade(migration=True)
        self.declare_schema_recovery()
        self.cli("storage-maintain")
        self.python("""
import sys
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.backups.personal_restore import prepare_personal_restore
from branespace.data_layer.sqlite.runtime.personal_restore import SQLitePersonalCoreRestoration
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
home = Path(sys.argv[1]).resolve()
before = select_core_storage(home).binding
original = SQLitePersonalCoreRestoration.prepare_recovery
def interrupt(self, **kwargs):
    original(self, **kwargs)
    raise RuntimeError('Synthetic lost preparation acknowledgement')
arguments = dict(home=home, backup_directory=home.parent/'backup', safety_directory=home.parent/'safety')
with patch.object(SQLitePersonalCoreRestoration, 'prepare_recovery', interrupt):
    try:
        prepare_personal_restore(**arguments)
    except RuntimeError:
        pass
    else:
        raise AssertionError('Lost preparation acknowledgement was accepted')
assert (home.parent/'safety'/'prepared-core.dump').is_file()
assert select_core_storage(home).binding == before
with patch.object(SQLitePersonalCoreRestoration, 'prepare_recovery',
                  side_effect=AssertionError('Preparation replayed')):
    try:
        prepare_personal_restore(**arguments)
    except CoreStorageUnavailable:
        pass
    else:
        raise AssertionError('Existing recovery workspace was adopted')
assert select_core_storage(home).binding == before
""")
