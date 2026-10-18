"""Read-only database scope for an exact candidate running as the instance owner.

Candidate authenticity, compatibility decisions, backup readiness and the update
hold belong to the updater. This inspection neither authorizes nor executes DDL.
"""

import os
from dataclasses import dataclass, replace
from pathlib import Path

from branespace.app.runtime.storage.selection import _binding_descriptor, _selected_provider
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
from branespace.bootstrap.storage.maintenance import CoreStorageMaintenance, capture_settled_binding
from branespace.bootstrap.storage.runtime import personal_storage_runtime
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMaintenanceScope


@dataclass(frozen=True, slots=True)
class SelectedStorageUpdateScope:
    intent: CoreStorageMaintenance
    storage: CoreStorageMaintenanceScope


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
    with personal_storage_runtime(home, require_existing=True):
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
