"""One exact optional acquisition source on the already selected computer.

The catalog owns supervisor custody and resource currentness. This adapter
never opens paths or calls a provider in the host process. Read authority and
durable Move settlement belong to the caller's independent approval ceremony.
"""

from __future__ import annotations

from contextlib import suppress
from threading import get_ident

from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.app.services.computer_executions.custody.primitives import (
    PhysicalResourceGateAcquireState,
    PhysicalResourceGateOperationHandoff,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
    COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id

from .resource_profile import SequentialRunComputerResourcePreparation


class ComputerArtifactSourceUnavailable(RuntimeError):
    """No acquisition was admitted or dispatched."""


class PreparedComputerArtifactSource:
    def __init__(self, *, resource, process_gates):
        if (
            type(resource) is not SequentialRunComputerResourcePreparation
            or type(process_gates) is not ComputerExecutionProcessGates
        ):
            raise ComputerArtifactSourceUnavailable("computer_artifact_source_invalid")
        resource._require_thread()
        prepared = resource._prepared_resource_for_currentness()
        facet = object.__getattribute__(prepared, "_resource").facet
        selected = facet.artifact_acquisition_provider_id
        if selected is None:
            raise ComputerArtifactSourceUnavailable("computer_artifact_source_unsupported")
        binding = prepared.binding
        # This explicit same-release link was independently validated against the
        # critical registry descriptor and exact acquisition sidecar at loading.
        self.projection = freeze_json_like(
            {
                "schema_id": "agent.run.computer_artifact_source.v1",
                "schema_version": 1,
                "computer_binding_digest": binding.binding_digest,
                "host_generation_id": binding.host_generation_id,
                "resource_reference": binding.resource_reference,
                "computer_provider_id": binding.provider_id,
                "computer_provider_plugin_id": binding.provider_plugin_id,
                "acquisition_provider_id": selected,
                "acquisition_provider_plugin_id": binding.provider_plugin_id,
                "activated_manifest_digest": binding.activated_manifest_digest,
                "runtime_artifact_revision": binding.runtime_artifact_revision,
                "capability_name": COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME,
                "contract_steward_plugin_id": COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID,
                "contract_id": COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
                "contract_digest": COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
            }
        )
        self.confined_posix_folder_reads = (
            facet.supervisor_launch_recipe.confined_posix_folder_reads
        )
        self.binding_digest = tool_value_digest(
            "agent.run.computer_artifact_source.v1", self.projection
        )
        self._resource, self._gates = resource, process_gates
        self._identity = object.__getattribute__(prepared, "_identity")
        self._thread = get_ident()
        self._operations = set()

    def prepare(self, operation_id):
        """Reserve and freeze a fresh exact child without dispatching a read."""
        require_correlation_id(operation_id)
        if self._thread != get_ident() or operation_id in self._operations:
            raise ComputerArtifactSourceUnavailable("computer_artifact_source_used")
        resource = self._resource
        resource._require_thread()
        physical = PhysicalResourceGateOperationHandoff()
        handoff = ComputerResourceOperationHandoff()
        prepared = None
        try:
            acquired = self._gates.try_acquire_physical_resource(
                physical_resource_lock_id=resource.physical_resource_lock_id,
                operation_id=operation_id,
                handoff=physical,
            )
            if acquired.state is not PhysicalResourceGateAcquireState.ACQUIRED:
                raise ComputerArtifactSourceUnavailable("computer_artifact_source_busy")
            with (
                resource._storage_provider.session(readonly=True) as storage,
                storage.read_snapshot(),
            ):
                storage.history.require_current(resource._storage_history)
                quarantine = (
                    storage.computer_quarantine.list_quarantining_physical_resource_lock_ids()
                )
            prepared = resource._catalog.prepare_resource(
                resource_reference=resource.binding["resource_reference"],
                identity=self._identity,
                durable_quarantined_physical_resource_lock_ids=quarantine,
            )
            facet = object.__getattribute__(prepared, "_resource").facet
            if facet.artifact_acquisition_provider_id != self.projection["acquisition_provider_id"]:
                raise ComputerArtifactSourceUnavailable("computer_artifact_source_changed")
            resource._catalog.freeze_prepared_resource(
                preparation=prepared,
                operation_id=operation_id,
                durable_quarantined_physical_resource_lock_ids=quarantine,
                handoff=handoff,
            )
            self._operations.add(operation_id)
            return ComputerArtifactOperationSource(
                source=self, prepared=prepared, physical=physical, handoff=handoff
            )
        except BaseException:
            with suppress(BaseException):
                handoff.close_proven_pre_t1()
                physical.close_proven_pre_t1()
            raise


class ComputerArtifactOperationSource:
    """Exact pre-effect custody, then known settlement or quarantine."""

    def __init__(self, *, source, prepared, physical, handoff):
        self._source, self._prepared = source, prepared
        self._physical, self._handoff = physical, handoff
        self._claimed = False
        self._closed = False

    def acquire(self, *, request, maximum_bytes, deadline_monotonic_ns, cancellation_requested):
        if self._claimed or self._closed:
            raise ComputerArtifactSourceUnavailable("computer_artifact_operation_used")
        self._claimed = True
        self._physical.claim()
        self._handoff.claim()
        return self._handoff.acquire_artifact(
            request=request,
            maximum_bytes=maximum_bytes,
            deadline_monotonic_ns=deadline_monotonic_ns,
            cancellation_requested=cancellation_requested,
        )

    def close_pre_effect(self):
        if self._closed:
            return
        if self._claimed:
            raise ComputerArtifactSourceUnavailable("computer_artifact_operation_started")
        self._handoff.close_proven_pre_t1()
        self._physical.close_proven_pre_t1()
        self._closed = True

    def close_settled(self):
        if self._closed or not self._claimed:
            raise ComputerArtifactSourceUnavailable("computer_artifact_operation_unsettled")
        self._physical.close_after_confirmed_t2()
        self._closed = True

    def quarantine(self):
        if self._closed:
            return
        self._physical.quarantine_post_t1()
        self._source._resource._catalog.retain_process_local_quarantine(self._prepared)
        self._physical.abandon_post_t1()
        self._closed = True
