"""Selected-database inspection and admission for an exact native update owner.

Candidate authenticity, compatibility decisions, backup readiness and the update
hold belong to the updater. Inspection neither authorizes nor executes DDL.
"""

import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

from branespace.app.runtime.storage.backup_archive import (
    CoreBackupManifest,
    read_retained_manifest,
    read_retention,
)
from branespace.app.runtime.storage.backup_configuration import (
    verify_configuration,
)
from branespace.app.runtime.storage.backup_objects import verify_objects
from branespace.app.runtime.storage.maintenance import maintain_selected_core_under_maintenance
from branespace.app.runtime.storage.providers import CoreStorageOperationResult
from branespace.app.runtime.storage.selection import (
    _binding_descriptor,
    _selected_provider,
    owned_storage_services,
    select_core_storage,
    selected_core_binding,
)
from branespace.app.services.backups.personal import _create_selected_backup_under_maintenance
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
from branespace.bootstrap.storage.history import exclusive_history, read_history_binding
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
    with owned_storage_services(
        _selected_provider(after, home, fresh=True).compose(home, after, vault)
    ) as services:
        if services.backup_for_update is None or services.restoration is None:
            raise CoreStorageUnavailable(
                "Selected adapter has no pre-update backup/recovery route."
            )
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
    verify_selected_core_update_backup(
        home,
        custody=custody,
        expected=expected.intent,
        directory=directory,
        manifest_digest=manifest.receipt().manifest_digest,
        native_tool_directory=native_tool_directory,
        vault=vault,
    )
    if _inspect(home, before, after, vault) != expected:
        raise CoreStorageUnavailable("Storage update scope changed during backup.")
    return manifest


def inspect_selected_core_update_backup(home, *, expected, vault=None):
    """Read-only native prerequisite check before the updater disrupts a runtime."""
    if type(expected) is not SelectedStorageUpdateScope:
        raise CoreStorageUnavailable("Storage update requires its exact inspected scope.")
    _require_update_boundary(home, expected.intent.before, expected.intent.after)
    expected.storage.require_compatible_forward()
    with personal_storage_runtime(home, require_existing=True):
        if _inspect(home, expected.intent.before, expected.intent.after, vault) != expected:
            raise CoreStorageUnavailable("Storage update scope changed before backup inspection.")
        with owned_storage_services(
            _selected_provider(expected.intent.after, home, fresh=True).compose(
                home, expected.intent.after, vault
            )
        ) as services:
            if services.backup_for_update is None or services.restoration is None:
                raise CoreStorageUnavailable(
                    "Selected adapter has no pre-update backup/recovery route."
                )
            services.backup_for_update(expected.storage)


def verify_selected_core_update_backup(
    home, *, custody, expected, directory, manifest_digest, native_tool_directory=None, vault=None
):
    """Verify a retained recovery point for this exact update; never recapture it.

    The caller binds the manifest digest in its private update journal. Verification
    also works with the exact unpublished maintenance intent, without admitting it.
    """
    if (
        type(expected) is not CoreStorageMaintenance
        or type(manifest_digest) is not str
        or re.fullmatch(r"[0-9a-f]{64}", manifest_digest) is None
    ):
        raise CoreStorageUnavailable("Storage update requires an exact backup receipt.")
    before, after = expected.before, expected.after
    _require_update_boundary(home, before, after)
    require_storage_maintenance(custody, home)
    state = capture_maintenance_state(home)
    current, pending = state
    if (
        current not in (before, after)
        or pending is not None
        and pending != expected
        and pending.after != current
    ):
        raise CoreStorageUnavailable("Storage update backup belongs to another maintenance intent.")
    with owned_storage_services(
        _selected_provider(after, home, fresh=True).compose(home, after, vault)
    ) as services:
        if services.restoration is None or services.migration_digest() != expected.migration_digest:
            raise CoreStorageUnavailable("Storage update backup has no matching recovery route.")
        binding = read_history_binding(home, before.identity)
        if binding is None:
            raise CoreStorageUnavailable(
                "Storage update backup has no independent recovery custody."
            )
        with exclusive_history(home, custody=custody, binding=binding) as anchor:
            anchor_state = anchor.inspect()
            if anchor_state.phase != "ready" or anchor_state.admission != binding.admission:
                raise CoreStorageUnavailable(
                    "Storage update backup has unresolved recovery custody."
                )
            manifest = read_retained_manifest(directory, anchor)
            if (
                manifest.receipt().manifest_digest != manifest_digest
                or manifest.revision != before.admitted_revision
                or manifest.fingerprint.history != binding.admission
            ):
                raise CoreStorageUnavailable(
                    "Storage update backup differs from its retained receipt."
                )
            configuration = verify_configuration(
                directory, manifest.configuration, manifest.revision
            )
            if configuration.binding != before:
                raise CoreStorageUnavailable("Storage update backup configuration changed.")
            recovery = services.restoration.recovery_plan(
                source_revision=manifest.revision, fingerprint=manifest.fingerprint
            )
            if (
                type(recovery) is not CoreStorageRecovery
                or recovery.source != before.admitted_revision
                or recovery.target != after.admitted_revision
                or recovery.fingerprint_digest != manifest.fingerprint.digest
                or recovery.migration_digest != expected.migration_digest
            ):
                raise CoreStorageUnavailable(
                    "Update backup differs from its declared recovery route."
                )
            if (
                services.restoration.verify_backup(
                    native_tool_directory=native_tool_directory,
                    archive_path=directory / "core.dump",
                    archive_digest=manifest.archive_digest,
                    fingerprint=manifest.fingerprint,
                    tool_version=manifest.tool_version,
                    recovery=recovery,
                )
                != manifest.fingerprint
            ):
                raise CoreStorageUnavailable(
                    "Update backup verification differs from its manifest."
                )
            read_retention(directory, manifest.retention)
            verify_objects(directory, manifest.objects)
            require_storage_maintenance(custody, home)
            if capture_maintenance_state(home) != state:
                raise CoreStorageUnavailable("Storage update changed during backup verification.")
        return manifest


def _require_update_backup(home, custody, scope, directory, digest, vault):
    if directory is None or digest is None:
        raise CoreStorageUnavailable(
            "Storage update requires a demonstrated backup/recovery route."
        )
    manifest = verify_selected_core_update_backup(
        home,
        custody=custody,
        expected=scope.intent,
        directory=directory,
        manifest_digest=digest,
        vault=vault,
    )
    if manifest.fingerprint.migration_digest != scope.storage.applied_migration_digest:
        raise CoreStorageUnavailable(
            "Partial schema work cannot reuse the pre-update backup as readiness."
        )
    with owned_storage_services(
        _selected_provider(scope.intent.after, home, fresh=True).compose(
            home, scope.intent.after, vault
        )
    ) as services:
        if services.backup_for_update is None:
            raise CoreStorageUnavailable("Selected adapter cannot validate the pre-update schema.")
        services.backup_for_update(scope.storage)


def admit_selected_core_update(
    home: Path,
    *,
    custody: StorageMaintenanceCustody,
    expected: SelectedStorageUpdateScope,
    source_migration_digest: str | None = None,
    backup_directory: Path | None = None,
    backup_manifest_digest: str | None = None,
    vault: BootCredentialResolver | None = None,
) -> CoreStorageOperationResult:
    """Admit a reviewed candidate under the native updater's existing custody.

    The caller owns application replacement and binds the exact pre-update backup
    in its private journal. Required recovery evidence cannot be substituted by an
    arbitrary archive path or waived by a storage scope.
    """
    if type(expected) is not SelectedStorageUpdateScope:
        raise CoreStorageUnavailable("Storage update requires its exact inspected scope.")
    if (
        source_migration_digest is not None
        and source_migration_digest != expected.storage.applied_migration_digest
    ):
        raise CoreStorageUnavailable("Storage update differs from its recorded source schema.")
    before, after = expected.intent.before, expected.intent.after
    _require_update_boundary(home, before, after)
    require_storage_maintenance(custody, home)
    expected.storage.require_compatible_forward()
    current = capture_settled_binding(home)
    if current == after:
        # Observe an already completed admission without executing maintenance
        # again. A pending but unpublished intent is rejected by capture above.
        if _binding_descriptor(after, home, fresh=True).artifact_digest != after.artifact_digest:
            raise CoreStorageUnavailable("Storage candidate changed after update admission.")
        if expected.storage.database_backup_required:
            manifest = verify_selected_core_update_backup(
                home,
                custody=custody,
                expected=expected.intent,
                directory=backup_directory,
                manifest_digest=backup_manifest_digest,
                vault=vault,
            )
            if manifest.fingerprint.migration_digest != expected.storage.applied_migration_digest:
                raise CoreStorageUnavailable("Storage update backup has another source schema.")
        with select_core_storage(home, vault=vault) as selected:
            return CoreStorageOperationResult(selected.engine, selected._services.location, 0)
    inspected = _inspect(home, before, after, vault)
    if inspected != expected:
        raise CoreStorageUnavailable("Storage update scope changed before admission.")
    if expected.storage.database_backup_required:
        _require_update_backup(
            home, custody, expected, backup_directory, backup_manifest_digest, vault
        )
    require_storage_maintenance(custody, home)
    result = maintain_selected_core_under_maintenance(home, custody=custody, vault=vault)
    if (
        result.applied_count != len(expected.storage.pending)
        or capture_settled_binding(home) != after
        or selected_core_binding(home, vault=vault) != after
    ):
        raise CoreStorageUnavailable("Exact storage update admission was not confirmed.")
    return result


def resume_selected_core_update(
    home: Path,
    *,
    custody: StorageMaintenanceCustody,
    expected: CoreStorageMaintenance,
    source_migration_digest: str,
    backup_directory: Path | None = None,
    backup_manifest_digest: str | None = None,
    vault: BootCredentialResolver | None = None,
) -> CoreStorageOperationResult:
    """Continue only a proven uncommitted admission, or publish its exact receipt.

    The source catalog comes from the original private update journal, never from
    reclassifying a partially applied schema. The exact retained intent and live
    exclusive gate do not alone prove the database outcome. The adapter must prove
    either the prior canonical revision with its untouched pre-update schema, or
    the completed candidate revision.
    Failure of both read-only proofs retains the update without another mutation.
    """
    if (
        type(expected) is not CoreStorageMaintenance
        or type(source_migration_digest) is not str
        or re.fullmatch(r"[0-9a-f]{64}", source_migration_digest) is None
    ):
        raise CoreStorageUnavailable("Storage repair requires its exact retained intent.")
    before, after = expected.before, expected.after
    _require_update_boundary(home, before, after)
    require_storage_maintenance(custody, home)
    if capture_maintenance_state(home) != (before, expected):
        raise CoreStorageUnavailable("Storage repair intent changed before inspection.")
    backup_required = source_migration_digest != expected.migration_digest
    if backup_required:
        if backup_directory is None or backup_manifest_digest is None:
            raise CoreStorageUnavailable(
                "Storage update requires a demonstrated backup/recovery route."
            )
        manifest = verify_selected_core_update_backup(
            home,
            custody=custody,
            expected=expected,
            directory=backup_directory,
            manifest_digest=backup_manifest_digest,
            vault=vault,
        )
        if manifest.fingerprint.migration_digest != source_migration_digest:
            raise CoreStorageUnavailable("Storage update backup has another source schema.")
    elif backup_directory is not None or backup_manifest_digest is not None:
        raise CoreStorageUnavailable("Code-only repair has unexpected schema backup evidence.")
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
    if inspected.storage.applied_migration_digest != source_migration_digest:
        raise CoreStorageUnavailable("Partial schema work differs from the recorded source schema.")
    if backup_required:
        _require_update_backup(
            home, custody, inspected, backup_directory, backup_manifest_digest, vault
        )
    require_storage_maintenance(custody, home)
    result = maintain_selected_core_under_maintenance(home, custody=custody, vault=vault)
    if (
        result.applied_count != len(inspected.storage.pending)
        or capture_settled_binding(home) != after
        or selected_core_binding(home, vault=vault) != after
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
    provider = _selected_provider(after, home, fresh=True)
    with owned_storage_services(provider.compose(home, after, vault)) as services:
        if services.migration_digest() != expected.migration_digest:
            raise CoreStorageUnavailable("Storage publication migration resources changed.")
        services.bootstrap.require_ready(after.identity)
        services.require_revision()  # Canonical identity, history, schema and admission receipts.
        result = CoreStorageOperationResult(provider.eligibility.engine, services.location, 0)
    # Full readiness and owner closure must precede publication. The caller's
    # maintenance exclusion still protects these exact proof and binding facts.
    require_storage_maintenance(custody, home)
    if _binding_descriptor(after, home, fresh=True) != descriptor or capture_maintenance_state(
        home
    ) != (expected.before, expected):
        raise CoreStorageUnavailable("Storage publication changed during receipt inspection.")
    publish_maintained_binding(home, expected)
    if capture_settled_binding(home) != after:
        raise CoreStorageUnavailable("Storage publication did not settle its exact revision.")
    return result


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
    with owned_storage_services(
        _selected_provider(after, home, fresh=True).compose(home, after, vault)
    ) as services:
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
