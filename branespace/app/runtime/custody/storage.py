"""Selected-database inspection and admission for an exact native update owner.

Candidate authenticity, compatibility decisions, backup readiness and the update
hold belong to the updater. Inspection neither authorizes nor executes DDL.
"""

import os
from dataclasses import dataclass, replace
from pathlib import Path

from branespace.app.runtime.storage.backup_archive import CoreBackupManifest, read_retention
from branespace.app.runtime.storage.backup_configuration import (
    current_configuration,
    verify_configuration,
)
from branespace.app.runtime.storage.backup_objects import verify_objects
from branespace.app.runtime.storage.maintenance import maintain_selected_core_under_maintenance
from branespace.app.runtime.storage.providers import CoreStorageOperationResult
from branespace.app.runtime.storage.selection import (
    _binding_descriptor,
    _selected_provider,
    select_core_storage,
)
from branespace.app.services.backups.personal import _create_selected_backup_under_maintenance
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
from branespace.bootstrap.storage.maintenance import (
    CoreStorageMaintenance,
    capture_maintenance_state,
    capture_settled_binding,
    publish_maintained_binding,
)
from branespace.bootstrap.storage.runtime import (
    StorageMaintenanceCustody,
    personal_storage_runtime,
    require_storage_maintenance,
)
from branespace.kernel.domain.substrate.storage import CoreStorageRecovery, CoreStorageUnavailable
from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMaintenanceScope


@dataclass(frozen=True, slots=True)
class SelectedStorageUpdateScope:
    intent: CoreStorageMaintenance
    storage: CoreStorageMaintenanceScope

    def __post_init__(self):
        if (
            type(self.intent) is not CoreStorageMaintenance
            or type(self.storage) is not CoreStorageMaintenanceScope
            or self.storage.before != self.intent.before.admitted_revision
            or self.storage.after != self.intent.after.admitted_revision
            or self.storage.migration_digest != self.intent.migration_digest
        ):
            raise CoreStorageUnavailable("Storage update scope differs from its exact intent.")


def inspect_selected_core_update(
    home: Path,
    *,
    before: CoreStorageBinding,
    after: CoreStorageBinding,
    vault: BootCredentialResolver | None = None,
) -> SelectedStorageUpdateScope:
    """Inspect from verified candidate code outside replaced files, before shutdown.

    Shared custody excludes supported maintenance while normal reads/writes may
    continue. The result is an observation, never a transferable custody token;
    the coordinator must revalidate under exclusive maintenance custody before
    admitting this exact intent. Root package hooks must not call this API.
    """
    _require_update_boundary(home, before, after)
    with personal_storage_runtime(home, require_existing=True):
        return _inspect(home, before, after, vault)


def inspect_selected_core_update_under_maintenance(
    home: Path,
    *,
    before: CoreStorageBinding,
    after: CoreStorageBinding,
    custody: StorageMaintenanceCustody,
    vault: BootCredentialResolver | None = None,
) -> SelectedStorageUpdateScope:
    """Reinspect exact update scope after recovering its native exclusive gate."""
    _require_update_boundary(home, before, after)
    require_storage_maintenance(custody, home)
    return _inspect(home, before, after, vault)


def capture_selected_core_update_backup(
    *,
    home: Path,
    custody: StorageMaintenanceCustody,
    expected: SelectedStorageUpdateScope,
    directory: Path,
    admission_directory: Path | None = None,
    native_tool_directory: Path | None = None,
    vault: BootCredentialResolver | None = None,
) -> CoreBackupManifest:
    """Capture the exact old store before file replacement or candidate admission.

    The native owner already settled the instance and keeps exclusion throughout.
    Candidate code uses its declared historical catalog through the adapter port;
    ordinary runtime admission is never relaxed. Publication retains a backup,
    not permission to restore or proceed with an unbound update.
    """
    if type(expected) is not SelectedStorageUpdateScope:
        raise CoreStorageUnavailable("Update backup requires its exact inspected scope.")
    before, after = expected.intent.before, expected.intent.after
    _require_update_boundary(home, before, after)
    require_storage_maintenance(custody, home)
    expected.storage.require_compatible_forward()
    if not expected.storage.database_backup_required:
        raise CoreStorageUnavailable("Update backup requires pending reviewed schema work.")
    if _inspect(home, before, after, vault) != expected:
        raise CoreStorageUnavailable("Storage update scope changed before backup.")
    services = _selected_provider(after, home, fresh=True).compose(home, after, vault)
    if services.backup_for_update is None or services.restoration is None:
        raise CoreStorageUnavailable("Selected adapter has no pre-update backup/recovery route.")
    backup = services.backup_for_update(expected.storage)
    manifest = _create_selected_backup_under_maintenance(
        home=home,
        custody=custody,
        selected=before,
        backup=backup,
        directory=directory,
        admission_directory=admission_directory,
        native_tool_directory=native_tool_directory,
    )
    restoration = services.restoration
    recovery = restoration.recovery_plan(
        source_revision=manifest.revision, fingerprint=manifest.fingerprint
    )
    if (
        type(recovery) is not CoreStorageRecovery
        or recovery.source != before.admitted_revision
        or recovery.target != after.admitted_revision
        or recovery.fingerprint_digest != manifest.fingerprint.digest
        or recovery.migration_digest != expected.storage.migration_digest
    ):
        raise CoreStorageUnavailable("Update backup differs from its declared recovery route.")
    if (
        restoration.verify_backup(
            native_tool_directory=native_tool_directory,
            archive_path=directory / "core.dump",
            archive_digest=manifest.archive_digest,
            fingerprint=manifest.fingerprint,
            tool_version=manifest.tool_version,
            recovery=recovery,
        )
        != manifest.fingerprint
    ):
        raise CoreStorageUnavailable("Update backup verification differs from its manifest.")
    read_retention(directory, manifest.retention)
    verify_objects(directory, manifest.objects)
    if verify_configuration(
        directory, manifest.configuration, before.admitted_revision
    ) != current_configuration(home, before):
        raise CoreStorageUnavailable("Update backup configuration changed during capture.")
    require_storage_maintenance(custody, home)
    if _inspect(home, before, after, vault) != expected:
        raise CoreStorageUnavailable("Storage update scope changed during backup.")
    return manifest


def admit_selected_core_update(
    home: Path,
    *,
    custody: StorageMaintenanceCustody,
    expected: SelectedStorageUpdateScope,
    vault: BootCredentialResolver | None = None,
) -> CoreStorageOperationResult:
    """Admit a code-only candidate under the native updater's existing custody.

    The caller must already own verified application replacement and this exact
    update. A scope is not authority. No browser, plugin or root hook calls this
    operation. Schema-changing updates remain closed until their backup and
    recovery prerequisites are integrated; this cannot waive them.
    """
    if type(expected) is not SelectedStorageUpdateScope:
        raise CoreStorageUnavailable("Storage update requires its exact inspected scope.")
    before, after = expected.intent.before, expected.intent.after
    _require_update_boundary(home, before, after)
    require_storage_maintenance(custody, home)
    expected.storage.require_compatible_forward()
    if expected.storage.database_backup_required:
        raise CoreStorageUnavailable(
            "Storage update requires a demonstrated backup/recovery route."
        )
    current = capture_settled_binding(home)
    if current == after:
        # Observe an already completed admission without executing maintenance
        # again. A pending but unpublished intent is rejected by capture above.
        if _binding_descriptor(after, home, fresh=True).artifact_digest != after.artifact_digest:
            raise CoreStorageUnavailable("Storage candidate changed after update admission.")
        selected = select_core_storage(home, vault=vault)
        return CoreStorageOperationResult(selected.engine, selected._services.location, 0)
    inspected = _inspect(home, before, after, vault)
    if inspected != expected:
        raise CoreStorageUnavailable("Storage update scope changed before admission.")
    require_storage_maintenance(custody, home)
    result = maintain_selected_core_under_maintenance(home, custody=custody, vault=vault)
    if (
        result.applied_count != 0
        or capture_settled_binding(home) != after
        or select_core_storage(home, vault=vault).binding != after
    ):
        raise CoreStorageUnavailable("Exact storage update admission was not confirmed.")
    return result


def resume_selected_core_update(
    home: Path,
    *,
    custody: StorageMaintenanceCustody,
    expected: CoreStorageMaintenance,
    vault: BootCredentialResolver | None = None,
) -> CoreStorageOperationResult:
    """Continue only a proven uncommitted code-only admission, or publish its receipt.

    The exact retained intent and live exclusive gate are necessary, but do not
    prove the database outcome. The adapter must prove either the prior canonical
    revision with no pending schema work, or the completed candidate revision.
    Failure of both read-only proofs retains the update without another mutation.
    """
    if type(expected) is not CoreStorageMaintenance:
        raise CoreStorageUnavailable("Storage repair requires its exact retained intent.")
    before, after = expected.before, expected.after
    _require_update_boundary(home, before, after)
    require_storage_maintenance(custody, home)
    if capture_maintenance_state(home) != (before, expected):
        raise CoreStorageUnavailable("Storage repair intent changed before inspection.")
    try:
        inspected = _inspect(home, before, after, vault, maintenance=expected)
    except CoreStorageUnavailable:
        # This is another read-only proof, not an inference from inspection failure.
        # Only the exact canonical candidate receipt can authorize publication.
        return finish_selected_core_update_publication(
            home, custody=custody, expected=expected, vault=vault
        )
    if inspected.intent != expected:
        raise CoreStorageUnavailable("Storage repair scope differs from its retained intent.")
    inspected.storage.require_compatible_forward()
    if inspected.storage.database_backup_required:
        raise CoreStorageUnavailable(
            "Storage update requires a demonstrated backup/recovery route."
        )
    require_storage_maintenance(custody, home)
    result = maintain_selected_core_under_maintenance(home, custody=custody, vault=vault)
    if (
        result.applied_count != 0
        or capture_settled_binding(home) != after
        or select_core_storage(home, vault=vault).binding != after
    ):
        raise CoreStorageUnavailable("Exact resumed storage admission was not confirmed.")
    return result


def finish_selected_core_update_publication(
    home: Path,
    *,
    custody: StorageMaintenanceCustody,
    expected: CoreStorageMaintenance,
    vault: BootCredentialResolver | None = None,
) -> CoreStorageOperationResult:
    """Publish an exact pending boot binding only after canonical admission proof.

    This explicit repair does not enter provider maintenance, execute DDL, or
    admit an uncommitted revision. Unknown or incomplete database work stays held.
    """
    if type(expected) is not CoreStorageMaintenance:
        raise CoreStorageUnavailable("Storage publication requires its exact retained intent.")
    _require_update_boundary(home, expected.before, expected.after)
    require_storage_maintenance(custody, home)
    if capture_maintenance_state(home) != (expected.before, expected):
        raise CoreStorageUnavailable("Storage publication intent changed before repair.")
    after = expected.after
    descriptor = _binding_descriptor(after, home, fresh=True)
    if descriptor.artifact_digest != after.artifact_digest:
        raise CoreStorageUnavailable("Storage publication candidate changed.")
    services = _selected_provider(after, home, fresh=True).compose(home, after, vault)
    if services.migration_digest() != expected.migration_digest:
        raise CoreStorageUnavailable("Storage publication migration resources changed.")
    services.bootstrap.require_ready(after.identity)
    services.require_revision()  # Canonical identity, history, schema and admission receipts.
    require_storage_maintenance(custody, home)
    if _binding_descriptor(after, home, fresh=True) != descriptor or capture_maintenance_state(
        home
    ) != (expected.before, expected):
        raise CoreStorageUnavailable("Storage publication changed during receipt inspection.")
    publish_maintained_binding(home, expected)
    selected = select_core_storage(home, vault=vault)
    if selected.binding != after:
        raise CoreStorageUnavailable("Storage publication did not settle its exact revision.")
    return CoreStorageOperationResult(selected.engine, selected._services.location, 0)


def _require_update_boundary(home, before, after):
    if os.name == "posix" and (os.geteuid() == 0 or os.geteuid() != os.getuid()):
        raise CoreStorageUnavailable("Storage update inspection requires the instance OS user.")
    if (
        type(before) is not CoreStorageBinding
        or type(after) is not CoreStorageBinding
        or after.artifact_digest == before.artifact_digest
        or after
        != replace(
            before,
            artifact_digest=after.artifact_digest,
            selection_revision=before.selection_revision + 1,
        )
    ):
        raise CoreStorageUnavailable("Storage update must preserve its exact selected database.")
    if not home.is_absolute():
        raise CoreStorageUnavailable("Storage update requires a canonical existing home.")
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import private_directory

        with private_directory(home):
            pass
    elif home.resolve(strict=True) != home:
        raise CoreStorageUnavailable("Storage update requires a canonical existing home.")


def _inspection_binding(home, maintenance):
    if maintenance is None:
        return capture_settled_binding(home)
    binding, intent = capture_maintenance_state(home)
    if intent != maintenance:
        raise CoreStorageUnavailable("Storage repair intent changed during inspection.")
    return binding


def _inspect(home, before, after, vault, *, maintenance=None):
    if _inspection_binding(home, maintenance) != before:
        raise CoreStorageUnavailable("Storage selection changed before update inspection.")
    descriptor = _binding_descriptor(after, home, fresh=True)
    if descriptor.artifact_digest != after.artifact_digest:
        raise CoreStorageUnavailable("Storage candidate differs from the reviewed artifact.")
    services = _selected_provider(after, home, fresh=True).compose(home, after, vault)
    if services.inspect_maintenance is None:
        raise CoreStorageUnavailable("Selected adapter cannot inspect normal update scope.")
    scope = services.inspect_maintenance(before.admitted_revision, after.admitted_revision)
    if (
        type(scope) is not CoreStorageMaintenanceScope
        or scope.before != before.admitted_revision
        or scope.after != after.admitted_revision
        or scope.migration_digest != services.migration_digest()
        or _binding_descriptor(after, home, fresh=True) != descriptor
        or _inspection_binding(home, maintenance) != before
    ):
        raise CoreStorageUnavailable("Storage update scope changed during inspection.")
    return SelectedStorageUpdateScope(
        CoreStorageMaintenance(before, after, scope.migration_digest),
        scope,
    )
