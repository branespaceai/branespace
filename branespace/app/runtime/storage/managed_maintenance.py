"""Explicit drained managed upgrades through the captured adapter's maintenance port."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.maintenance import (
    CoreStorageMaintenance,
    capture_settled_binding,
    publish_maintained_binding,
    read_maintenance,
    require_settled_maintenance,
    stage_maintenance,
)
from branespace.bootstrap.storage.runtime import (
    StorageMaintenanceCustody,
    personal_storage_maintenance,
    require_storage_maintenance,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .managed import _compose, _managed_selection, select_managed_core_storage
from .selection import close_selected_storage, report_storage_cleanup_failure


@contextmanager
def inspect_managed_core_namespace(home: Path, *, vault):
    """Exact old admission for explicit inspection/drain, without admitting a runtime."""
    home = resolve_home(home)
    _, binding = read_bindings(home)
    if binding is None:
        raise CoreStorageUnavailable("Managed maintenance requires an initialized binding.")
    _managed_selection(binding, home, current_artifact=False)
    with _compose(home, binding, vault) as selected:
        pending = read_maintenance(home)
        if pending is not None and pending.after != binding:
            # An uncertain receipt can be either exact predecessor or exact target;
            # a caller must settle through maintain, not issue new drain commands.
            raise CoreStorageUnavailable("Managed maintenance must resume its pending intent.")
        selected.maintenance_storage().require_recorded_revision()
        yield selected.operator_namespace()


def maintain_managed_core(home: Path, *, vault):
    """Resume one exact target under local process and native namespace exclusion."""
    home = resolve_home(home)
    with personal_storage_maintenance(home):
        return _maintain(home, vault)


def resume_managed_core(home: Path, *, vault):
    """Explicit unchanged-artifact restart admission; never repairs or replaces history."""
    home = resolve_home(home)
    with personal_storage_maintenance(home):
        _, binding = read_bindings(home)
        if binding is None:
            raise CoreStorageUnavailable("Managed resume requires an initialized binding.")
        _managed_selection(binding, home)
        require_settled_maintenance(home, binding)
        selected = _compose(home, binding, vault)
        try:
            stamp = selected.operator_namespace().resume_after_drain()
        except BaseException as error:
            close_selected_storage(selected, error=error)
            raise
        try:
            selected.close()
        except Exception:
            report_storage_cleanup_failure()
        return stamp


def maintain_managed_core_under_maintenance(
    home: Path, *, custody: StorageMaintenanceCustody, vault
):
    """Use existing namespace drain/barriers under the native setup owner's gate."""
    require_storage_maintenance(custody, home)
    return _maintain(home, vault)


def _maintain(home, vault):
    with ExitStack() as owners:
        intent = _maintain_with_owners(home, vault, owners)
    if intent is not None:
        publish_maintained_binding(home, intent)
        if capture_settled_binding(home) != intent.after:
            raise CoreStorageUnavailable("Managed maintenance publication did not settle.")
    return select_managed_core_storage(home, vault=vault)


def _maintain_with_owners(home, vault, owners):
    _, current = read_bindings(home)
    if current is None:
        raise CoreStorageUnavailable("Managed maintenance requires an initialized binding.")
    descriptor, _ = _managed_selection(current, home, current_artifact=False)
    selected = owners.enter_context(_compose(home, current, vault))
    migration_digest = selected.maintenance_storage().migration_digest()
    pending = read_maintenance(home)
    if pending is not None and pending.after != current:
        if pending.before != current or pending.after.artifact_digest != descriptor.artifact_digest:
            raise CoreStorageUnavailable(
                "Resume managed maintenance with its exact target artifact."
            )
        intent = pending
    elif current.artifact_digest == descriptor.artifact_digest:
        return None
    else:
        intent = CoreStorageMaintenance(
            current,
            replace(
                current,
                artifact_digest=descriptor.artifact_digest,
                selection_revision=current.selection_revision + 1,
            ),
            migration_digest,
        )
    _managed_selection(intent.after, home)
    if intent.migration_digest != migration_digest:
        raise CoreStorageUnavailable("Managed migration resources differ from the staged intent.")
    before = selected
    after = owners.enter_context(_compose(home, intent.after, vault))
    namespace = after.operator_namespace()
    _, phase = namespace.inspect()
    if pending != intent:
        before.maintenance_storage().require_recorded_revision()
        if phase != "draining":
            raise CoreStorageUnavailable(
                "Explicit managed namespace drain is required before maintenance."
            )
    stage_maintenance(home, intent)
    if phase == "ready":
        # A prior native receipt and ready generation committed, but local
        # publication did not settle. Read proof only; do not rerun migration.
        after.maintenance_storage().require_recorded_revision()
        with after.runtime_storage().session(readonly=True):
            pass
    else:
        if phase not in {"draining", "migrating", "recovery"}:
            raise CoreStorageUnavailable("Managed maintenance phase is unavailable.")
        after.maintenance_storage().maintain(
            intent.before.admitted_revision,
            intent.migration_digest,
            repair=phase in {"migrating", "recovery"},
        )
    # Exact current schema/receipt and bounded runtime privileges are checked
    # again on start. No old binary admission or rollback follows this point.
    with after.runtime_storage().session(readonly=True):
        pass
    return intent
