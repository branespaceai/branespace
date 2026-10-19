"""Selected-database inspection and admission for an exact native update owner.

Candidate authenticity, compatibility decisions, backup readiness and the update
hold belong to the updater. Inspection neither authorizes nor executes DDL.
"""

import os
from dataclasses import dataclass, replace
from pathlib import Path

from branespace.app.runtime.storage.maintenance import maintain_selected_core_under_maintenance
from branespace.app.runtime.storage.providers import CoreStorageOperationResult
from branespace.app.runtime.storage.selection import (
    _binding_descriptor,
    _selected_provider,
    select_core_storage,
)
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
from branespace.bootstrap.storage.maintenance import CoreStorageMaintenance, capture_settled_binding
from branespace.bootstrap.storage.runtime import (
    StorageMaintenanceCustody,
    personal_storage_runtime,
    require_storage_maintenance,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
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
    if not home.is_absolute() or home.resolve(strict=True) != home:
        raise CoreStorageUnavailable("Storage update requires a canonical existing home.")


def _inspect(home, before, after, vault):
    if capture_settled_binding(home) != before:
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
        or capture_settled_binding(home) != before
    ):
        raise CoreStorageUnavailable("Storage update scope changed during inspection.")
    return SelectedStorageUpdateScope(
        CoreStorageMaintenance(before, after, scope.migration_digest),
        scope,
    )
