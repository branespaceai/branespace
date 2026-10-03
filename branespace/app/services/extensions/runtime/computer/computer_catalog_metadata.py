"""Read-only projections owned by the mounted computer catalog."""

from branespace.kernel.domain.computer.resources.resource_descriptors import (
    inspect_computer_resource,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    revalidate_computer_selection_id,
)


def selection_provider_plugin_id(self, selection_id):
    """Read retained selection ownership only; never initialize or certify readiness."""
    selection_id = revalidate_computer_selection_id(selection_id)
    with self._lock:
        self._ensure_running_locked()
        if not self._initialized:
            return None
        matches = {
            resource.binding.provider_plugin_id
            for resource in self._resources_by_reference.values()
            if resource.selection_id == selection_id
        }
        return next(iter(matches)) if len(matches) == 1 else None


def inspection_records(self, durable_quarantine_ids):
    with self._lock:
        self._ensure_running_locked()
        self._ensure_initialized_locked()
        quarantine_ids = self._effective_quarantine_locked(durable_quarantine_ids)
        records = (
            inspect_computer_resource(
                resource.mounted_resource.descriptor,
                resource_quarantined=resource.binding.physical_resource_lock_id in quarantine_ids,
                handler_present=resource.facet.handler_registered,
                supervisor_available=not self._supervisor_tainted
                and (not self._host_identity_invalidated)
                and (not resource.contribution_invalidated)
                and (not resource.identity_invalidated)
                and resource.binding.physical_resource_lock_id not in quarantine_ids
                and self._observe_ready_proxy_for_inspection_locked(resource),
            )
            for resource in self._resources_by_reference.values()
        )
        return tuple(sorted(records, key=lambda record: record.descriptor.resource_reference))
