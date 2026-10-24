"""Explicit repair of incomplete selected-database captures through real SQLite.

Candidate catalogs and registration coordinates use the disposable update fixture;
archive creation, independent receipts, native exclusion and admission are real.
"""

import os
import unittest

from tests.integration.substrate.restore.sqlite import test_personal_backup as fixtures

_PARTIAL_CAPTURE = """
from branespace.data_layer.sqlite.runtime import personal_backup as adapter
from branespace.app.runtime.storage.backup_archive import read_retained_manifest
from branespace.bootstrap.storage.history import exclusive_history, read_history_binding

interruptions = []
def interrupt(*args, **kwargs):
    interruptions.append(True)
    raise OSError('Disposable capture interruption')

def interrupted(operation):
    previous = len(interruptions)
    try:
        operation()
    except (OSError, CoreStorageUnavailable):
        assert len(interruptions) == previous + 1, 'Failure preceded the injected interruption'
        return
    raise AssertionError('Injected interruption did not occur')

def recover(custody):
    personal_backup.recover_update_backups(
        attempt, (consumer,), (plan,), (expected,), {home: custody})

def current_archive():
    record = read_json(record_path)
    return attempt/('backup-capture-'+record['capture_ids'][-1])

def contents(directory):
    import hashlib
    result = {}
    for path in directory.rglob('*'):
        if path.is_file():
            with path.open('rb') as stream:
                result[str(path.relative_to(directory))] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return result
"""


@unittest.skipUnless(os.name == "posix" and os.geteuid() != 0, "ordinary native owner")
class BackupCaptureRepairTests(unittest.TestCase):
    setUp = fixtures.SQLitePreUpdateBackupTests.setUp
    candidate = fixtures.SQLitePreUpdateBackupTests.candidate
    prepare_candidate = fixtures.SQLitePreUpdateBackupTests.prepare_candidate

    def exercise(self, body):
        fixtures.SQLiteUpdateBackupAdmissionTests.exercise(self, _PARTIAL_CAPTURE + body)

    def test_native_partial_output_is_preserved_and_only_explicit_repair_can_capture_again(self):
        self.exercise("""
def partial(snapshot, destination, **kwargs):
    with destination.open('xb') as stream:
        stream.write(b'Unconfirmed native output')
    destination.chmod(0o600)
    interrupt()
with personal_storage_maintenance(home) as custody:
    with patch.object(adapter, 'export_core', side_effect=partial):
        interrupted(lambda: capture(custody))
    original_record = read_json(record_path)
    old_files = contents(archive)
    with patch.object(adapter.SQLitePersonalCoreBackup, 'capture', side_effect=AssertionError('Automatic retry')):
        refuse(lambda: capture(custody), 'Repeated the uncertain original capture')
    assert read_json(record_path) == original_record
    with patch.object(storage, 'capture_selected_core_update_backup',
                      wraps=storage.capture_selected_core_update_backup) as started:
        recover(custody)
    assert started.call_count == 1
    record = read_json(record_path)
    assert record['capture_ids'][:-1] == original_record['capture_ids']
    assert current_archive() != archive and contents(archive) == old_files
    options = personal_backup.update_backup_arguments(attempt, plan, scope=expected)
    assert options['backup_directory'] == current_archive()
    storage.admit_selected_core_update(home, custody=custody, expected=expected, **options)
    assert capture_settled_binding(home) == after
    assert contents(archive) == old_files
""")

    def test_failed_repair_keeps_every_capture_and_does_not_loop(self):
        self.exercise("""
with personal_storage_maintenance(home) as custody:
    with patch.object(personal_backup.personal, 'publish_manifest', side_effect=interrupt):
        interrupted(lambda: capture(custody))
    original_record, original_files = read_json(record_path), contents(archive)
    with patch.object(personal_backup.personal, 'publish_manifest', side_effect=interrupt), \
         patch.object(storage, 'capture_selected_core_update_backup',
                      wraps=storage.capture_selected_core_update_backup) as started:
        interrupted(lambda: recover(custody))
    assert started.call_count == 1
    second_record, second_archive = read_json(record_path), current_archive()
    assert second_record['capture_ids'][:-1] == original_record['capture_ids']
    assert second_record['manifest_digest'] is None
    second_files = contents(second_archive)
    assert contents(archive) == original_files and second_archive != archive
    assert capture_settled_binding(home) == before
    assert personal_backup.inspect_update_backup(attempt, plan, scope=expected) == second_record
    with patch.object(storage, 'capture_selected_core_update_backup',
                      wraps=storage.capture_selected_core_update_backup) as started:
        recover(custody)
    assert started.call_count == 1
    assert read_json(record_path)['capture_ids'][:-1] == second_record['capture_ids']
    assert current_archive() not in (archive, second_archive)
    assert contents(archive) == original_files and contents(second_archive) == second_files
    assert read_json(record_path)['manifest_digest']
""")

    def test_independently_retained_but_damaged_capture_cannot_be_replaced(self):
        self.exercise("""
write = personal_backup.write_bytes
def lose_ack(path, raw, **options):
    if path == record_path and options.get('replace'):
        interrupt()
    return write(path, raw, **options)
with personal_storage_maintenance(home) as custody:
    with patch.object(personal_backup, 'write_bytes', side_effect=lose_ack):
        interrupted(lambda: capture(custody))
    binding = read_history_binding(home, before.identity)
    with exclusive_history(home, custody=custody, binding=binding) as anchor:
        assert read_retained_manifest(archive, anchor)
    with (archive/'core.dump').open('ab') as stream:
        stream.write(b'Changed after retained completion')
    original = read_json(record_path)
    with patch.object(storage, 'capture_selected_core_update_backup', side_effect=AssertionError('Recapture')):
        refuse(lambda: recover(custody), 'Damaged retained archive accepted')
    assert read_json(record_path) == original
    assert capture_settled_binding(home) == before
""")

    def test_capture_id_validation_and_indirect_output_refuse_before_capture(self):
        self.exercise("""
with personal_storage_maintenance(home) as custody:
    with patch.object(personal_backup.personal, 'publish_manifest', side_effect=interrupt):
        interrupted(lambda: capture(custody))
    original = read_json(record_path)
    invalid = (None, [], original['capture_ids'] * 2, ['../foreign'], [False],
               ['AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA'], original['capture_ids'][0])
    with patch.object(storage, 'capture_selected_core_update_backup', side_effect=AssertionError('Recapture')):
        for captures in invalid:
            write_bytes(record_path, json_bytes(dict(original, capture_ids=captures)), replace=True)
            refuse(lambda: recover(custody), 'Invalid capture identities accepted')
        write_bytes(record_path, json_bytes(original), replace=True)
        write_bytes(archive/'manifest.json', b'{')
        refuse(lambda: recover(custody), 'Malformed unretained manifest accepted')
        (archive/'manifest.json').unlink()
        saved = archive.with_name('retained-output')
        archive.rename(saved)
        archive.symlink_to(saved, target_is_directory=True)
        refuse(lambda: recover(custody), 'Indirect prior output accepted')
    assert read_json(record_path) == original and capture_settled_binding(home) == before
""")

    def test_changed_migration_catalog_refuses_before_recording_another_capture(self):
        self.exercise("""
from branespace.data_layer.sqlite.database.manager import load_migrations, run_migrations
with personal_storage_maintenance(home) as custody:
    with patch.object(personal_backup.personal, 'publish_manifest', side_effect=interrupt):
        interrupted(lambda: capture(custody))
    original = read_json(record_path)
    with closing(connect_existing_database(database_path(home))) as connection:
        run_migrations(connection, load_migrations())
    with patch.object(storage, 'capture_selected_core_update_backup', side_effect=AssertionError('Recapture')):
        refuse(lambda: recover(custody), 'Changed source schema accepted')
    assert read_json(record_path) == original and capture_settled_binding(home) == before
""")

    def test_released_storage_custody_cannot_create_a_recovery_capture(self):
        self.exercise("""
with personal_storage_maintenance(home) as custody:
    with patch.object(personal_backup.personal, 'publish_manifest', side_effect=interrupt):
        interrupted(lambda: capture(custody))
original = read_json(record_path)
with patch.object(storage, 'capture_selected_core_update_backup', side_effect=AssertionError('Recapture')):
    refuse(lambda: recover(custody), 'Released maintenance custody accepted')
assert read_json(record_path) == original and capture_settled_binding(home) == before
""")

    def test_package_repair_retains_partial_output_and_rechecks_its_native_storage_scope(self):
        self.exercise("""
import os, threading
from branespace.app.runtime.custody.direct_repair import _PackageOwnerRepair
with personal_storage_maintenance(home) as custody:
    with patch.object(personal_backup.personal, 'publish_manifest', side_effect=interrupt):
        interrupted(lambda: capture(custody))
    original, old_files = read_json(record_path), contents(archive)
    participant = _PackageOwnerRepair.__new__(_PackageOwnerRepair)
    participant._owner, participant._active = (os.getpid(), threading.get_ident()), True
    participant.state, participant.attempt = 'stopped', attempt
    participant.snapshot = SimpleNamespace(consumers=(consumer,), require_current=lambda: None)
    participant.inspected = SimpleNamespace(plans=(plan,), scopes=(None,))
    participant._storage, participant._unchanged = {home: custody}, lambda **kw: None
    with patch.object(storage, 'capture_selected_core_update_backup',
                      wraps=storage.capture_selected_core_update_backup) as started:
        assert participant.backup() == 'backed_up'
        refuse(participant.backup, 'Repeated participant backup command')
    assert started.call_count == 1
    assert read_json(record_path)['capture_ids'][:-1] == original['capture_ids']
    assert read_json(record_path)['manifest_digest']
    assert contents(archive) == old_files and current_archive() != archive
    assert capture_settled_binding(home) == before
""")

    def test_windows_early_repair_retains_partial_capture_before_storage_admission(self):
        self.exercise("""
import os, threading
from contextlib import nullcontext
from branespace.app.runtime.custody.native_resume import WindowsPackageRepair
with personal_storage_maintenance(home) as custody:
    with patch.object(personal_backup.personal, 'publish_manifest', side_effect=interrupt):
        interrupted(lambda: capture(custody))
    original, old_files = read_json(record_path), contents(archive)
    assert original['backup_required'] and original['manifest_digest'] is None
    participant = WindowsPackageRepair.__new__(WindowsPackageRepair)
    participant.owner, participant.active = (os.getpid(), threading.get_ident()), True
    participant.state, participant.attempt = 'stopped', attempt
    participant._persisted_phase, participant.request = 'backing_up', b'disposable request'
    intent = {'disposable': True}
    participant.pending = SimpleNamespace(
        plans=(plan,), backups=(original,), prepublication=True,
        snapshot=SimpleNamespace(consumers=(consumer,)), retained=(None, intent))
    participant.preparation = SimpleNamespace(storage={home: custody})
    participant.scopes, participant.intents = (expected,), (expected.intent,)
    # Native checkpoint and idle-account proof have separate Windows coverage;
    # capture provenance, exclusive storage custody and schema admission are real.
    participant._pending_record = lambda: nullcontext()
    def unchanged():
        assert capture_settled_binding(home) == before
    participant._unchanged = unchanged
    write_bytes(attempt/'request', participant.request)
    write_bytes(attempt/'intent.json', json_bytes(intent))
    write_bytes(attempt/'state.json', json_bytes({
        'schema': 'branespace.package_owner_update_state.v1', 'phase': 'backing_up'}))
    with patch.object(storage, 'capture_selected_core_update_backup',
                      wraps=storage.capture_selected_core_update_backup) as started:
        assert participant.backup() == 'backed_up'
        refuse(participant.backup, 'Repeated the explicit Windows backup command')
    assert started.call_count == 1
    assert read_json(record_path)['capture_ids'][:-1] == original['capture_ids']
    assert read_json(record_path)['manifest_digest']
    assert contents(archive) == old_files and current_archive() != archive
    assert capture_settled_binding(home) == before
    options = personal_backup.update_backup_arguments(attempt, plan, scope=expected)
    storage.admit_selected_core_update(home, custody=custody, expected=expected, **options)
    assert capture_settled_binding(home) == after
    assert contents(archive) == old_files
""")
