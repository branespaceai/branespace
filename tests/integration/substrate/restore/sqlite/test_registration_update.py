"""Disposable selected-database admission followed by native registration publication."""

import json
import unittest
from contextlib import closing

from branespace.bootstrap.storage.files import read_bindings
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from tests.integration.substrate.runtime import test_core_storage_maintenance as maintenance

HOMEBREW_PRELUDE = """
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from dataclasses import replace
from uuid import uuid4
from branespace.app.runtime.custody.homebrew.checkpoint import Checkpoint, digest
from branespace.app.runtime.custody.homebrew.storage import StoragePlans
from branespace.app.runtime.custody.registrations import RegisteredConsumer
from branespace.app.runtime.desktop import application, launchd
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.bootstrap.home.installed_runtime import InstalledRuntimeMetadata, persist_installed_runtime_metadata
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
home = Path(sys.argv[1]).resolve()
user = home.parent / 'account'
user.mkdir(mode=0o700)
paths = ServicePaths(home, user, 'darwin')
paths.prepare()
identity = persist_installed_runtime_metadata(home,
    InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued())
target = home.parent / 'Branespace.app'
resources = target / 'Contents/Resources'
spec = WebShellLaunchSpec(**{key: resources / 'release' / name for key, name in application.RELEASE_FILES.items()},
    expected_compatibility_record_sha256='sha256:' + 'a' * 64, app_home=home,
    plugin_source_roots=(resources / 'plugins',))
selected = DesktopSelection(spec, identity.installation_id, resources / 'runtime/bin/python3.14')
consumer = RegisteredConsumer(paths, selected, digest(launchd.definition(paths, selected)))
checkpoint = Checkpoint(paths, str(uuid4()))
checkpoint.capture(SimpleNamespace(consumers=(consumer,), require_current=lambda: None), (home,), 'c' * 64)
checkpoint.advance('captured', 'detaching')
checkpoint.fence()
checkpoint.advance('detaching', 'detached')
checkpoint.bind('d' * 64)
spec = replace(spec, expected_compatibility_record_sha256='sha256:' + 'e' * 64)
saved = checkpoint.consumers()
"""


class HomebrewStorageAdmissionTests(unittest.TestCase):
    """Real SQLite admission through retained Homebrew plans, without native service effects."""

    setUp = maintenance.CoreStorageMaintenanceTests.setUp
    cli = maintenance.CoreStorageMaintenanceTests.cli
    python = maintenance.CoreStorageMaintenanceTests.python
    upgrade = maintenance.CoreStorageMaintenanceTests.upgrade
    assert_settled = maintenance.CoreStorageMaintenanceTests.assert_settled

    def test_proven_old_release_restoration_does_not_erase_the_first_candidate(self):
        self.python(
            HOMEBREW_PRELUDE
            + """
from branespace.app.runtime.custody.homebrew.restore import PriorPlans
with personal_storage_maintenance(home, require_existing=True):
    old = PriorPlans(checkpoint, saved)
    old.require_admitted()
    checkpoint.advance('preparing', 'restoring')
    with patch('branespace.app.runtime.custody.storage.maintain_selected_core_under_maintenance',
               side_effect=AssertionError('restoration attempted database maintenance')):
        old.admit()
    assert checkpoint.state() == {'phase': 'admitted', 'candidate_sha256': 'd' * 64}
    assert read_bindings(home)[1] == saved[0].storage
"""
        )

    def test_advanced_storage_cannot_be_restored_to_the_old_release(self):
        self.upgrade(migration=False)
        self.python(
            HOMEBREW_PRELUDE
            + """
from branespace.app.runtime.custody.homebrew.restore import PriorPlans
from branespace.app.runtime.desktop.files import DesktopServiceError
with personal_storage_maintenance(home, require_existing=True) as custody:
    plans = StoragePlans(checkpoint, saved, spec, target, {home: custody}, repair=False)
    plans.backup()
    plans.admit()
    with patch('branespace.app.runtime.custody.storage.maintain_selected_core_under_maintenance') as mutation:
        try:
            PriorPlans(checkpoint, saved).require_admitted()
        except DesktopServiceError:
            pass
        else:
            raise AssertionError('old release accepted advanced storage')
        mutation.assert_not_called()
    assert read_bindings(home)[1].selection_revision == saved[0].storage.selection_revision + 1
"""
        )

    def test_retained_plan_admits_the_same_database_once(self):
        self.upgrade(migration=False)
        self.python(
            HOMEBREW_PRELUDE
            + """
with personal_storage_maintenance(home, require_existing=True) as custody:
    plans = StoragePlans(checkpoint, saved, spec, target, {home: custody}, repair=False)
    plans.backup()
    plans.admit()
    assert checkpoint.state()['phase'] == 'admitted'
    with patch('branespace.app.runtime.custody.homebrew.storage.admit_selected_core_update',
               side_effect=AssertionError('admission replay')):
        recovered = StoragePlans(checkpoint, saved, spec, target, {home: custody}, repair=True)
        recovered.backup()
        recovered.admit()
    assert read_bindings(home)[1].identity == saved[0].storage.identity
"""
        )
        self.assert_settled()

    def test_lost_database_acknowledgement_is_reconciled_from_canonical_receipt(self):
        self.upgrade(migration=False)
        self.python(
            HOMEBREW_PRELUDE
            + """
with personal_storage_maintenance(home, require_existing=True) as custody:
    plans = StoragePlans(checkpoint, saved, spec, target, {home: custody}, repair=False)
    plans.backup()
    with patch('branespace.app.runtime.storage.maintenance.publish_maintained_binding',
               side_effect=OSError('disposable lost acknowledgement')):
        try:
            plans.admit()
        except OSError:
            pass
        else:
            raise AssertionError('missing publication reported success')
    assert checkpoint.state()['phase'] == 'admitting'
    with patch('branespace.app.runtime.custody.storage.maintain_selected_core_under_maintenance',
               side_effect=AssertionError('database maintenance replay')):
        recovered = StoragePlans(checkpoint, saved, spec, target, {home: custody}, repair=True)
        recovered.admit()
    assert checkpoint.state()['phase'] == 'admitted'
"""
        )
        self.assert_settled()

    def test_unapproved_schema_work_does_not_change_binding_or_admit(self):
        self.upgrade(migration=False)
        probe = (
            self.source
            / "branespace/data_layer/sqlite/migrations/baseline/9999_maintenance_probe.sql"
        )
        probe.write_text("CREATE TABLE maintenance_probe (value TEXT NOT NULL);\n")
        self.python(
            HOMEBREW_PRELUDE
            + """
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
with personal_storage_maintenance(home, require_existing=True) as custody:
    with patch('branespace.app.runtime.custody.homebrew.storage.admit_selected_core_update') as admit:
        try:
            StoragePlans(checkpoint, saved, spec, target, {home: custody}, repair=False)
        except CoreStorageUnavailable:
            pass
        else:
            raise AssertionError('unapproved schema admitted')
        admit.assert_not_called()
    assert read_bindings(home)[1] == saved[0].storage
    assert checkpoint.state()['phase'] == 'preparing'
"""
        )


PUBLICATION_PRELUDE = """
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.custody import storage
from branespace.app.runtime.storage.selection import _binding_descriptor
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.maintenance import read_maintenance, stage_maintenance
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
home = Path(sys.argv[1]).resolve()
before = read_bindings(home)[1]
after = replace(before, artifact_digest=_binding_descriptor(before, home).artifact_digest,
                selection_revision=before.selection_revision + 1)
scope = storage.inspect_selected_core_update(home, before=before, after=after)
repairs = (storage.finish_selected_core_update_publication, partial(
    storage.resume_selected_core_update,
    source_migration_digest=scope.storage.applied_migration_digest))
def admit_without_publishing(custody):
    with patch('branespace.app.runtime.storage.maintenance.publish_maintained_binding',
               side_effect=OSError('disposable publication interruption')):
        try:
            storage.admit_selected_core_update(home, custody=custody, expected=scope)
        except OSError:
            pass
        else:
            raise AssertionError('Unpublished admission reported success')
    assert read_bindings(home)[1] == before and read_maintenance(home) == scope.intent
"""


class SelectedDatabasePublicationRepairTests(unittest.TestCase):
    setUp = maintenance.CoreStorageMaintenanceTests.setUp
    cli = maintenance.CoreStorageMaintenanceTests.cli
    python = maintenance.CoreStorageMaintenanceTests.python
    upgrade = maintenance.CoreStorageMaintenanceTests.upgrade

    def test_uncommitted_code_only_admission_resumes_once_from_exact_intent(self):
        self.upgrade(migration=False)
        self.python(
            PUBLICATION_PRELUDE
            + """
with personal_storage_maintenance(home, require_existing=True) as custody:
    stage_maintenance(home, scope.intent)
    with patch.object(storage, 'maintain_selected_core_under_maintenance',
                      wraps=storage.maintain_selected_core_under_maintenance) as maintain:
        result = storage.resume_selected_core_update(
            home, custody=custody, expected=scope.intent,
            source_migration_digest=scope.storage.applied_migration_digest)
        assert result.applied_count == 0
        maintain.assert_called_once()
        assert storage.admit_selected_core_update(home, custody=custody, expected=scope) == result
        maintain.assert_called_once()
assert read_bindings(home)[1] == after
"""
        )
        self.cli("init")
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM events WHERE event_type='kernel.storage.provider_admitted.v1'"
                ).fetchone()[0],
                1,
            )

    def test_unknown_outcome_does_not_infer_an_uncommitted_admission(self):
        self.upgrade(migration=False)
        self.python(
            PUBLICATION_PRELUDE
            + """
with personal_storage_maintenance(home, require_existing=True) as custody:
    stage_maintenance(home, scope.intent)
    with (
        patch('branespace.data_layer.sqlite.runtime.provider.inspect_personal_maintenance',
              side_effect=CoreStorageUnavailable('disposable unavailable observation')),
        patch.object(storage, 'maintain_selected_core_under_maintenance') as maintain,
        patch.object(storage, 'publish_maintained_binding') as publish,
    ):
        try:
            storage.resume_selected_core_update(
                home, custody=custody, expected=scope.intent,
                source_migration_digest=scope.storage.applied_migration_digest)
        except CoreStorageUnavailable:
            pass
        else:
            raise AssertionError('Unknown outcome inferred as uncommitted')
        maintain.assert_not_called()
        publish.assert_not_called()
assert read_bindings(home)[1] == before
"""
        )

    def test_retained_intent_cannot_bypass_schema_backup_requirement(self):
        self.upgrade()
        self.python(
            PUBLICATION_PRELUDE
            + """
with personal_storage_maintenance(home, require_existing=True) as custody:
    stage_maintenance(home, scope.intent)
    with (
        patch('branespace.data_layer.sqlite.runtime.provider_selection.APPROVED_NORMAL_UPDATE_MIGRATIONS',
              scope.storage.pending),
        patch.object(storage, 'maintain_selected_core_under_maintenance') as maintain,
        patch.object(storage, 'publish_maintained_binding') as publish,
    ):
        try:
            storage.resume_selected_core_update(
                home, custody=custody, expected=scope.intent,
                source_migration_digest=scope.storage.applied_migration_digest)
        except CoreStorageUnavailable as error:
            assert 'backup/recovery route' in str(error)
        else:
            raise AssertionError('Retained intent bypassed required schema backup')
        maintain.assert_not_called()
        publish.assert_not_called()
assert read_bindings(home)[1] == before
"""
        )
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            self.assertIsNone(
                connection.execute(
                    "SELECT name FROM sqlite_master WHERE name='maintenance_probe'"
                ).fetchone()
            )

    def test_lost_commit_acknowledgement_is_reconciled_without_second_maintenance(self):
        self.upgrade(migration=False)
        self.python(
            PUBLICATION_PRELUDE
            + """
with personal_storage_maintenance(home, require_existing=True) as custody:
    stage_maintenance(home, scope.intent)
    with patch('branespace.app.runtime.storage.maintenance.publish_maintained_binding',
               side_effect=OSError('disposable lost admission acknowledgement')):
        try:
            storage.resume_selected_core_update(
                home, custody=custody, expected=scope.intent,
                source_migration_digest=scope.storage.applied_migration_digest)
        except OSError:
            pass
        else:
            raise AssertionError('Incomplete publication reported success')
    with patch.object(storage, 'maintain_selected_core_under_maintenance',
                      side_effect=AssertionError('maintenance replay')):
        result = storage.resume_selected_core_update(
            home, custody=custody, expected=scope.intent,
            source_migration_digest=scope.storage.applied_migration_digest)
        assert result.applied_count == 0
assert read_bindings(home)[1] == after
"""
        )

    def test_exact_canonical_admission_finishes_without_database_maintenance(self):
        self.upgrade(migration=False)
        self.python(
            PUBLICATION_PRELUDE
            + """
with personal_storage_maintenance(home, require_existing=True) as custody:
    admit_without_publishing(custody)
    with patch.object(storage, 'maintain_selected_core_under_maintenance',
                      side_effect=AssertionError('maintenance replay')):
        result = storage.resume_selected_core_update(
            home, custody=custody, expected=scope.intent,
            source_migration_digest=scope.storage.applied_migration_digest)
        assert result.applied_count == 0
assert read_bindings(home)[1] == after
"""
        )
        self.cli("init")
        self.assertEqual(read_bindings(self.home)[1].identity, self.before.identity)
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM events WHERE event_type='kernel.storage.provider_admitted.v1'"
                ).fetchone()[0],
                1,
            )

    def test_failed_proof_owner_close_keeps_admitted_binding_unpublished(self):
        self.upgrade(migration=False)
        self.python(
            PUBLICATION_PRELUDE
            + """
from types import SimpleNamespace
original_provider = storage._selected_provider
closed = []
def failing_close_provider(*args, **kwargs):
    provider = original_provider(*args, **kwargs)
    def compose(*compose_args):
        services = provider.compose(*compose_args)
        def close():
            services.close()
            closed.append(True)
            raise CoreStorageUnavailable('disposable unconfirmed closure')
        return replace(services, close=close)
    return SimpleNamespace(eligibility=provider.eligibility, compose=compose)
with personal_storage_maintenance(home, require_existing=True) as custody:
    admit_without_publishing(custody)
    with patch.object(storage, '_selected_provider', side_effect=failing_close_provider), \
         patch.object(storage, 'publish_maintained_binding') as publish:
        try:
            storage.finish_selected_core_update_publication(
                home, custody=custody, expected=scope.intent)
        except CoreStorageUnavailable:
            pass
        else:
            raise AssertionError('Unconfirmed closure published admission')
        publish.assert_not_called()
    assert closed == [True]
    assert read_bindings(home)[1] == before and read_maintenance(home) == scope.intent
"""
        )

    def test_uncommitted_intent_and_released_custody_cannot_publish(self):
        self.upgrade(migration=False)
        self.python(
            PUBLICATION_PRELUDE
            + """
with patch.object(storage, 'publish_maintained_binding') as publish:
    with personal_storage_maintenance(home, require_existing=True) as custody:
        stage_maintenance(home, scope.intent)
        try:
            storage.finish_selected_core_update_publication(
                home, custody=custody, expected=scope.intent)
        except CoreStorageUnavailable:
            pass
        else:
            raise AssertionError('Uncommitted database admission published')
    with patch.object(storage, '_selected_provider') as provider:
        for repair in repairs:
            try:
                repair(home, custody=custody, expected=scope.intent)
            except CoreStorageUnavailable:
                pass
            else:
                raise AssertionError('Released custody published admission')
        provider.assert_not_called()
    publish.assert_not_called()
assert read_bindings(home)[1] == before
"""
        )

    def test_changed_intent_or_candidate_cannot_publish_an_admitted_revision(self):
        self.upgrade(migration=False)
        self.python(
            PUBLICATION_PRELUDE
            + """
with personal_storage_maintenance(home, require_existing=True) as custody:
    admit_without_publishing(custody)
    changed = replace(scope.intent, migration_digest='a' * 64)
    with patch.object(storage, 'publish_maintained_binding') as publish:
        with patch.object(storage, '_selected_provider') as provider:
            for repair in repairs:
                try:
                    repair(home, custody=custody, expected=changed)
                except CoreStorageUnavailable:
                    pass
                else:
                    raise AssertionError('Different pending intent published')
            provider.assert_not_called()
        path = Path('branespace/__init__.py')
        path.write_text(path.read_text() + '\\n# Changed after canonical admission.\\n')
        for repair in repairs:
            try:
                repair(home, custody=custody, expected=scope.intent)
            except CoreStorageUnavailable:
                pass
            else:
                raise AssertionError('Changed candidate published admission')
        publish.assert_not_called()
assert read_bindings(home)[1] == before
"""
        )


class SelectedDatabaseRegistrationUpdateTests(unittest.TestCase):
    setUp = maintenance.CoreStorageMaintenanceTests.setUp
    cli = maintenance.CoreStorageMaintenanceTests.cli
    python = maintenance.CoreStorageMaintenanceTests.python
    upgrade = maintenance.CoreStorageMaintenanceTests.upgrade

    def test_exact_admission_and_registration_reconcile_without_replaying_either(self):
        self.upgrade(migration=False)
        result = self.python(
            """
import json, sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from branespace.app.runtime.custody.registration_update import (
    RegistrationUpdatePlan, publish_registration_update, registration_update_pending,
)
from branespace.app.runtime.custody.registrations import registered_consumers
from branespace.app.runtime.custody.storage import (
    inspect_selected_core_update, inspect_selected_core_update_under_maintenance,
    admit_selected_core_update,
)
from branespace.app.runtime.desktop.files import write_bytes
from branespace.app.runtime.desktop.launchd import definition
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, save, load
from branespace.app.runtime.storage.selection import _binding_descriptor
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.bootstrap.home.installed_runtime import InstalledRuntimeMetadata, persist_installed_runtime_metadata
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
home = Path(sys.argv[1]).resolve()
before = read_bindings(home)[1]
after = replace(before, artifact_digest=_binding_descriptor(before, home).artifact_digest,
                selection_revision=before.selection_revision + 1)
scope = inspect_selected_core_update(home, before=before, after=after)
user = home.parent / 'user'
user.mkdir(mode=0o700)
paths = ServicePaths(home, user)
paths.prepare()
app = user / 'Applications/Branespace.app'
resources = app / 'Contents/Resources'
resources.mkdir(parents=True)
metadata = persist_installed_runtime_metadata(home, InstalledRuntimeMetadata.create(
    shell_port=49152).mark_initial_pairing_issued())
selected = DesktopSelection(WebShellLaunchSpec(
    compatibility_record_path=resources / 'release/record.json',
    expected_compatibility_record_sha256='sha256:' + 'a' * 64,
    compatibility_lock_path=resources / 'release/lock.json',
    shell_archive_path=resources / 'release/shell.tar.gz',
    core_wheel_path=resources / 'release/core.whl',
    integration_contract_path=resources / 'release/contract.md', app_home=home,
), metadata.installation_id, resources / 'runtime/bin/python3.14')
save(paths, selected)
write_bytes(paths.plist, definition(paths, selected))
replacement = replace(selected, spec=replace(selected.spec,
    expected_compatibility_record_sha256='sha256:' + 'b' * 64))
plan = RegistrationUpdatePlan(str(uuid4()), selected, replacement, before, after, False)
original_definition = paths.plist.read_bytes()
# Synthetic release coordinates isolate this real DB/registration composition;
# application authenticity and bundled-runtime verification are separate tests.
with patch('branespace.app.runtime.custody.registration_update.verify_web_shell_release'):
    with registered_consumers(paths, app) as inventory, personal_storage_maintenance(home) as custody:
        assert inspect_selected_core_update_under_maintenance(
            home, before=before, after=after, custody=custody) == scope
        admitted = admit_selected_core_update(home, custody=custody, expected=scope)
        assert admitted.applied_count == 0
        assert publish_registration_update(inventory, plan, custody=custody) == 'selected'
        inventory.require_current()
    try:
        inspect_selected_core_update_under_maintenance(
            home, before=before, after=after, custody=custody)
    except CoreStorageUnavailable:
        pass
    else:
        raise AssertionError('Released maintenance custody inspected an update')
    times = (paths.selection.stat().st_mtime_ns,
             (paths.directory / 'registration-update.json').stat().st_mtime_ns)
    with registered_consumers(paths, app) as inventory, personal_storage_maintenance(home) as custody:
        assert publish_registration_update(inventory, plan, custody=custody) == 'selected'
    assert times == (paths.selection.stat().st_mtime_ns,
                     (paths.directory / 'registration-update.json').stat().st_mtime_ns)
assert paths.plist.read_bytes() == original_definition
assert load(paths) == replacement and registration_update_pending(paths)
assert read_bindings(home)[1] == after
print(json.dumps({'state': 'selected', 'revision': after.selection_revision,
                  'installation_id': metadata.installation_id}))
"""
        )
        self.assertEqual(json.loads(result.stdout)["state"], "selected")
        self.assertEqual(read_bindings(self.home)[1].identity, self.before.identity)
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM events WHERE event_type='kernel.storage.provider_admitted.v1'"
                ).fetchone()[0],
                1,
            )
