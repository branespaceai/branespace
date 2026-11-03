"""Explicit operator composition for the selected personal storage artifact."""

from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.storage.providers import CoreStorageOperationResult
from branespace.app.runtime.storage.selection import (
    _binding_descriptor,
    _selected_provider,
    owned_storage_services,
    select_core_storage,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.maintenance import (
    CoreStorageMaintenance,
    capture_settled_binding,
    publish_maintained_binding,
    read_maintenance,
    stage_maintenance,
)
from branespace.bootstrap.storage.runtime import (
    StorageMaintenanceCustody,
    personal_storage_maintenance,
    require_storage_maintenance,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def maintain_selected_core(home: Path) -> CoreStorageOperationResult:
    """Resume only the exact pending target; never roll schema or selection backward."""
    home = resolve_home(home)
    try:
        with personal_storage_maintenance(home):
            return _maintain_selected_core(home)
    except CoreStorageUnavailable:
        raise
    except Exception as exc:
        raise CoreStorageUnavailable(
            "Core maintenance is unsettled; retain this artifact and resume the exact intent."
        ) from exc


def _maintain_selected_core(
    home: Path, *, vault: BootCredentialResolver | None = None
) -> CoreStorageOperationResult:
    _, current = read_bindings(home)
    if current is None:
        raise CoreStorageUnavailable("Core maintenance requires an initialized bound store.")
    descriptor = _binding_descriptor(current, home)
    pending = read_maintenance(home)
    if pending is not None and pending.after != current:
        if pending.before != current or pending.after.artifact_digest != descriptor.artifact_digest:
            raise CoreStorageUnavailable(
                "Resume maintenance using its exact admitted target artifact."
            )
        intent = pending
    elif current.artifact_digest == descriptor.artifact_digest:
        with select_core_storage(home, vault=vault) as selected:
            return CoreStorageOperationResult(descriptor.engine, selected._services.location, 0)
    else:
        after = replace(
            current,
            artifact_digest=descriptor.artifact_digest,
            selection_revision=current.selection_revision + 1,
        )
        with owned_storage_services(
            _selected_provider(after, home).compose(home, after, vault)
        ) as services:
            intent = CoreStorageMaintenance(current, after, services.migration_digest())
    provider = _selected_provider(intent.after, home)
    with owned_storage_services(provider.compose(home, intent.after, vault)) as services:
        if intent.migration_digest != services.migration_digest():
            raise CoreStorageUnavailable("Core maintenance migration resources changed.")
        services.require_maintenance_target()
        stage_maintenance(home, intent)
        count = services.maintain(
            intent.before.admitted_revision,
            intent.after.admitted_revision,
            intent.migration_digest,
        )
        services.bootstrap.require_ready(intent.after.identity)
        services.require_revision()
        location = services.location
    publish_maintained_binding(home, intent)
    if capture_settled_binding(home) != intent.after:
        raise CoreStorageUnavailable(
            "Core maintenance publication did not settle its exact intent."
        )
    return CoreStorageOperationResult(descriptor.engine, location, count)


def maintain_selected_core_under_maintenance(
    home: Path, *, custody: StorageMaintenanceCustody, vault: BootCredentialResolver | None = None
) -> CoreStorageOperationResult:
    """Keep an already-admitted setup operation's exclusion through publication."""
    require_storage_maintenance(custody, home)
    return _maintain_selected_core(home, vault=vault)
