"""Exact mounted-computer currentness and operation preparation for ADR-123."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from threading import RLock, get_ident
from typing import Any, NoReturn

from branespace.app.runtime.plugins.artifact_filesystem import (
    PluginRuntimeArtifactError,
)
from branespace.app.runtime.plugins.artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialComputerOperationPreparation,
    SequentialRunComputerResourcePreparation,
    sequential_run_computer_resource_matches_profile,
)
from branespace.app.services.agents.runs.sequential.execution.host.custody import (
    _sequential_exact_host_loading_result,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourcePreparationIdentity,
    MountedComputerResourceCatalog,
    PreparedComputerResource,
)
from branespace.app.services.extensions.runtime.facets.computer_facets import (
    ComputerProviderRuntimeFacet,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _MountedRuntimeNamespaceChanged,
    _MountedRuntimeParticipantChanged,
    _require_mounted_runtime_current,
)
from branespace.app.services.governance.computer_delegation_policy import (
    inspect_computer_delegation_policy,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SequentialRunDelegation,
    SequentialRunDelegationState,
    expire_sequential_run_delegation_at_access,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SequentialRunComputerExecutionIntent,
    SequentialRunComputerLimits,
    SequentialRunComputerOperationState,
    SequentialRunComputerPolicy,
    create_intent_sequential_run_computer_operation,
    sequential_run_computer_limits_from_direct,
    validate_sequential_run_computer_execution_intent_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialMoveMetadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactValidationError,
)
from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicyDenied,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.agents.sequential_computer_executions import (
    ComputerExecutionPhysicalResourceReservation,
)

from .contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionCurrentnessResult,
)

_COMMON_BINDING_FIELDS = (
    "capability_name",
    "host_generation_id",
    "provider_id",
    "provider_plugin_id",
    "activated_manifest_digest",
    "runtime_artifact_revision",
    "contract_steward_plugin_id",
    "contract_id",
    "contract_digest",
    "runtime_sidecar_steward_plugin_id",
    "runtime_sidecar_contract_id",
    "runtime_sidecar_contract_digest",
    "resource_reference",
    "provider_resource_id",
    "resource_descriptor_revision",
    "resource_descriptor_digest",
    "physical_resource_lock_id",
    "principal_class",
    "principal_digest",
    "trust_class",
    "containment",
)


class _ComputerRuntimeIdentityDrift(ValueError):
    """The healthy fresh runtime no longer contains the sealed computer facet."""


class SequentialFixtureComputerCurrentnessProof:
    """Mounted-resource proof for the internal, non-eligible Sub-goal-1 slice."""

    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_binding",
        "_catalog",
        "_direct_binding",
        "_facet_identity",
        "_identity",
        "_lock",
        "_mounted_runtime",
        "_owner_thread_id",
        "_run_binding",
        "_run_limits",
        "_run_policy",
        "_runtime_artifact_paths",
        "_run_resource",
        "_source_roots",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        direct_binding: ComputerExecutionBinding,
        run_resource: SequentialRunComputerResourcePreparation,
        run_binding: Any,
        run_policy: SequentialRunComputerPolicy,
        run_limits: SequentialRunComputerLimits,
        identity: ComputerResourcePreparationIdentity,
        facet_identity: tuple[object, ...],
        runtime_artifact_paths: tuple[str, ...],
    ) -> None:
        if _guard is not _FIXTURE_COMPUTER_PROOF_GUARD:
            raise TypeError("fixture computer currentness proofs must be host-minted.")
        self._app_home = app_home
        self._source_roots = source_roots
        self._mounted_runtime = mounted_runtime
        self._catalog = mounted_runtime.computer_resources
        self._binding = binding
        self._authority_scope = authority_scope
        self._direct_binding = direct_binding
        self._run_resource = run_resource
        self._run_binding = run_binding
        self._run_policy = run_policy
        self._run_limits = run_limits
        self._identity = identity
        self._facet_identity = facet_identity
        self._runtime_artifact_paths = runtime_artifact_paths
        self._owner_thread_id = get_ident()
        self._lock = RLock()

    def inspect_fixture_computer_currentness(
        self,
        *,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        delegation: SequentialRunDelegation,
        run_id: str,
        host_generation_id: str,
        output_flow_id: str,
        cancellation_active_operation_id: str | None = None,
        runtime_observation=None,
        storage_session=None,
        transaction_scope=None,
        resolve_resource=True,
    ) -> SequentialExecutionCurrentnessResult:
        if (
            binding is not self._binding
            or authority_scope is not self._authority_scope
            or type(delegation) is not SequentialRunDelegation
            or type(run_id) is not str
            or (
                cancellation_active_operation_id is not None
                and (
                    type(cancellation_active_operation_id) is not str
                    or delegation.active_operation_id != cancellation_active_operation_id
                )
            )
            or host_generation_id != self._direct_binding.host_generation_id
            or output_flow_id != SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID
            or type(resolve_resource) is not bool
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        try:
            scope = delegation.scope.payload
            if (
                run_id != scope["run_id"]
                or scope["computer_binding_digest"] != binding.computer_binding_digest
                or scope["physical_resource_lock_id"]
                != self._direct_binding.physical_resource_lock_id
                or scope["principal_digest"] != self._direct_binding.principal_digest
                or scope["policy_digest"] != self._run_policy.digest
                or scope["limits_digest"] != self._run_limits.digest
                or scope["computer_output_flow_id"] != SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID
                or authority_scope.payload["computer_output_flow_id"]
                != SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID
                or not _delegation_matches_run_policy(
                    delegation=delegation,
                    policy=self._run_policy.payload,
                )
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        except Exception:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        with plugin_runtime_callback_gate(), self._lock:
            # An unrelated shared quarantine is resource availability, not
            # binding drift.  Ordinary lifecycle currentness leaves that exact
            # classification to computer T1.  Cancellation must still exclude
            # only this Run's coherently proven active operation and reject any
            # other quarantine on the same physical lock.
            return self._inspect_mounted_resource(
                delegation=delegation,
                run_id=run_id,
                owned_active_operation_id=cancellation_active_operation_id,
                enforce_shared_quarantine=(cancellation_active_operation_id is not None),
                runtime_observation=runtime_observation,
                storage_session=storage_session,
                transaction_scope=transaction_scope,
                resolve_resource=resolve_resource,
                inspect_namespace=resolve_resource,
            )

    def inspect_initial_computer_currentness(
        self,
        *,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        run_policy: SequentialRunComputerPolicy,
        run_limits: SequentialRunComputerLimits,
        host_generation_id: str,
        storage_phase=None,
    ) -> SequentialExecutionCurrentnessResult:
        """Inspect the exact mounted resource before any lifecycle exists."""

        if (
            get_ident() != self._owner_thread_id
            or binding is not self._binding
            or authority_scope is not self._authority_scope
            or run_policy is not self._run_policy
            or run_limits is not self._run_limits
            or host_generation_id != self._direct_binding.host_generation_id
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        with plugin_runtime_callback_gate(), self._lock:
            try:
                if storage_phase is None:
                    policy = inspect_computer_delegation_policy(
                        storage_provider=self._run_resource._storage_provider,
                    )
                else:
                    storage_phase.require()
                    resource = self._run_resource
                    if (
                        storage_phase.owner.provider is not resource._storage_provider
                        or storage_phase.owner.history != resource._storage_history
                    ):
                        return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
                    session = storage_phase.session
                    policy = session.computer_delegation_policy.inspect()
                    if self._direct_binding.physical_resource_lock_id in (
                        session.computer_quarantine.list_quarantining_physical_resource_lock_ids()
                    ):
                        return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
                policy.policy.require_permits(
                    computer_allowance=self._run_policy.payload["computer_allowance"],
                    delegation_lifetime_seconds=(
                        self._run_policy.payload["delegation_lifetime_seconds"]
                    ),
                )
            except ComputerDelegationPolicyDenied:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            except Exception:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
            if storage_phase is not None:
                # The initializer resolves before opening its writer. Recheck
                # durable and local identity here without calling the plugin.
                return self._inspect_mounted_resource(
                    enforce_shared_quarantine=False,
                    resolve_resource=False,
                    storage_session=storage_phase.session,
                    transaction_scope=storage_phase.scope,
                    inspect_namespace=False,
                )
            return self._inspect_mounted_resource(enforce_shared_quarantine=True)

    def prepare_computer_operation(
        self,
        *,
        delegation: SequentialRunDelegation,
        run_id: str,
        operation_id: str,
        storage,
    ) -> SequentialComputerOperationPreparation:
        """Prepare one exact fresh resource under the still-current Run profile."""

        if type(operation_id) is not str or get_ident() != self._owner_thread_id:
            raise RuntimeError("sequential computer operation preparation is unavailable.")
        with plugin_runtime_callback_gate(), self._lock:
            resource = self._run_resource
            if (
                storage.provider is not resource._storage_provider
                or storage.history != resource._storage_history
            ):
                raise RuntimeError("sequential computer operation preparation is unavailable.")
            with storage.read("computer_resource.prepare") as phase:
                current = self.inspect_fixture_computer_currentness(
                    binding=self._binding,
                    authority_scope=self._authority_scope,
                    delegation=delegation,
                    run_id=run_id,
                    host_generation_id=self._direct_binding.host_generation_id,
                    output_flow_id=SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
                    storage_session=phase.session,
                    resolve_resource=False,
                )
                if current is not SEQUENTIAL_EXECUTION_CURRENT:
                    raise RuntimeError("sequential computer operation preparation is unavailable.")
                phase.session.computer_delegation_policy.inspect().policy.require_permits(
                    computer_allowance=self._run_policy.payload["computer_allowance"],
                    delegation_lifetime_seconds=self._run_policy.payload[
                        "delegation_lifetime_seconds"
                    ],
                )
                quarantine = (
                    phase.session.computer_quarantine.list_quarantining_physical_resource_lock_ids()
                )
            prepared = self._prepare_mounted_resource(durable_quarantine_ids=quarantine)
            try:
                if not _prepared_resource_matches_sealed_run_profile(
                    prepared=prepared,
                    direct_binding=self._direct_binding,
                    run_binding=self._run_binding,
                    run_policy=self._run_policy,
                    run_limits=self._run_limits,
                ):
                    raise RuntimeError("sequential computer operation preparation is unavailable.")
                remote = resource._remote_presenter_context_for_operation_approval()
                if remote is not None:
                    remote.require_current()
                return resource._fresh_operation_from(
                    prepared_resource=prepared,
                    delegation_id=delegation.delegation_id,
                    operation_id=operation_id,
                    lock=self._lock,
                )
            except BaseException:
                self._catalog.revoke_prepared_resource(prepared)
                raise

    def __copy__(self) -> NoReturn:
        raise TypeError("fixture computer currentness proof is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("fixture computer currentness proof is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("fixture computer currentness proof is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("fixture computer currentness proof is nonserializable.")

    def __repr__(self) -> str:
        return "<sequential fixture computer currentness proof>"

    def _inspect_mounted_resource(
        self,
        *,
        delegation: SequentialRunDelegation | None = None,
        run_id: str | None = None,
        owned_active_operation_id: str | None = None,
        enforce_shared_quarantine: bool,
        runtime_observation=None,
        storage_session=None,
        transaction_scope=None,
        resolve_resource=True,
        inspect_namespace=True,
    ) -> SequentialExecutionCurrentnessResult:
        prepared: PreparedComputerResource | None = None
        preparation_quarantine_ids = None
        try:
            try:
                if (
                    type(self._catalog) is not MountedComputerResourceCatalog
                    or self._mounted_runtime.computer_resources is not self._catalog
                    or self._catalog.host_generation_id != self._identity.host_generation_id
                ):
                    return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
                try:
                    with ExitStack() as read:
                        runtime_session = storage_session
                        owns_preparation_read = (
                            enforce_shared_quarantine
                            and owned_active_operation_id is None
                            and storage_session is None
                        )
                        if owns_preparation_read:
                            resource = self._run_resource
                            phase = read.enter_context(
                                resource._storage_provider.phase_session(
                                    expected_history=resource._storage_history,
                                )
                            )
                            runtime_session, _ = read.enter_context(phase.admitted_read())
                        fresh_runtime = _require_mounted_runtime_current(
                            home=self._app_home,
                            plugin_source_roots=self._source_roots,
                            mounted_runtime=self._mounted_runtime,
                            selected_plugin_ids=(self._direct_binding.provider_plugin_id,),
                            require_unchanged_activation_namespace=inspect_namespace,
                            **(
                                {}
                                if runtime_observation is None
                                else {
                                    "runtime_observation": runtime_observation,
                                }
                            ),
                            **(
                                {}
                                if runtime_session is None
                                else {
                                    "storage_session": runtime_session,
                                    "transaction_scope": transaction_scope,
                                }
                            ),
                        )
                        if enforce_shared_quarantine and owned_active_operation_id is None:
                            preparation_quarantine_ids = runtime_session.computer_quarantine.list_quarantining_physical_resource_lock_ids()
                    # No storage phase may span the resource resolver below.
                except _MountedRuntimeNamespaceChanged:
                    if storage_session is not None:
                        return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
                    # A changed namespace can introduce provider collisions;
                    # retain the original complete observation and diagnostics.
                    fresh_runtime = load_plugin_runtime_providers(
                        home=self._app_home,
                        plugin_source_roots=self._source_roots,
                        storage_provider=self._run_resource._storage_provider,
                    )
                if (
                    type(fresh_runtime) is not PluginRuntimeLoadingResult
                    or runtime_admission_unavailable_reason(
                        fresh_runtime,
                        caller_plugin_id=self._direct_binding.provider_plugin_id,
                    )
                    is not None
                ):
                    return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
                fresh_facet = _one_current_facet(
                    fresh_runtime,
                    provider_id=self._direct_binding.provider_id,
                    provider_plugin_id=self._direct_binding.provider_plugin_id,
                )
                if _facet_identity(fresh_facet) != self._facet_identity:
                    return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
                stage = verify_plugin_runtime_artifact_stage(
                    app_home=self._app_home,
                    plugin_id=self._direct_binding.provider_plugin_id,
                    runtime_artifact_revision=self._direct_binding.runtime_artifact_revision,
                )
                if (
                    tuple(artifact.path for artifact in stage.artifacts)
                    != self._runtime_artifact_paths
                ):
                    return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
                durable_quarantine_ids = (
                    self._cancellation_quarantine_snapshot(
                        delegation=delegation,
                        run_id=run_id,
                        operation_id=owned_active_operation_id,
                        storage_session=storage_session,
                        transaction_scope=transaction_scope,
                    )
                    if owned_active_operation_id is not None
                    else preparation_quarantine_ids
                    if preparation_quarantine_ids is not None
                    else ()
                )
                physical_lock_id = self._direct_binding.physical_resource_lock_id
                if physical_lock_id in durable_quarantine_ids:
                    return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
                if not resolve_resource:
                    if (
                        self._run_resource._direct_binding_for_currentness() != self._direct_binding
                        or not _sequential_binding_matches_direct(
                            sequential=self._binding.computer_binding, direct=self._direct_binding
                        )
                        or not sequential_run_computer_resource_matches_profile(
                            self._run_resource,
                            binding=self._run_binding,
                            policy=self._run_policy,
                            limits=self._run_limits,
                        )
                    ):
                        return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
                    return SEQUENTIAL_EXECUTION_CURRENT
                prepared = self._catalog.inspect_bound_resource(
                    resource_reference=self._identity.resource_reference,
                    identity=self._identity,
                    durable_quarantined_physical_resource_lock_ids=durable_quarantine_ids,
                )
                if (
                    type(prepared) is not PreparedComputerResource
                    or type(prepared.binding) is not ComputerExecutionBinding
                    or prepared.binding != self._direct_binding
                    or not _sequential_binding_matches_direct(
                        sequential=self._binding.computer_binding,
                        direct=prepared.binding,
                    )
                ):
                    return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
                if not _prepared_resource_matches_sealed_run_profile(
                    prepared=prepared,
                    direct_binding=self._direct_binding,
                    run_binding=self._run_binding,
                    run_policy=self._run_policy,
                    run_limits=self._run_limits,
                ):
                    return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            except PluginRuntimeArtifactError, RuntimeArtifactValidationError:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            except _ComputerRuntimeIdentityDrift, _MountedRuntimeParticipantChanged:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            except Exception:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
            return SEQUENTIAL_EXECUTION_CURRENT
        finally:
            if type(prepared) is PreparedComputerResource:
                self._catalog.revoke_prepared_resource(prepared)

    def _cancellation_quarantine_snapshot(
        self,
        *,
        delegation: SequentialRunDelegation | None,
        run_id: str | None,
        operation_id: str,
        storage_session,
        transaction_scope=None,
    ) -> tuple[str, ...]:
        """Exclude only this Run's coherently proven, exact active T1 owner."""

        if (
            type(delegation) is not SequentialRunDelegation
            or run_id != delegation.scope.run_id
            or delegation.active_operation_id != operation_id
        ):
            raise ValueError("active computer operation lineage is unavailable.")
        session = storage_session
        if session.admitted_history != self._run_resource._storage_history:
            raise ConversationStorageError("Computer currentness belongs to another history.")
        if transaction_scope is None:
            session.require_coherent_read()
        else:
            session.require_participant_lifetime(transaction_scope)
        operations = session.sequential_computer_operations
        operation = operations.get_operation(operation_id)
        if (
            operation is None
            or operation.state is not SequentialRunComputerOperationState.INTENT_RECORDED
        ):
            raise ValueError("active computer operation projection is unavailable.")
        event_store = session.events
        event = event_store.get_event(operation.payload["intent_event_id"])
        if (
            event is None
            or event.event_type != SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE
            or event.source != SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE
            or event.actor_id != self._binding.payload["agent_provider_plugin_id"]
        ):
            raise ValueError("active computer operation intent is unavailable.")
        intent = SequentialRunComputerExecutionIntent(event.payload)
        if (
            create_intent_sequential_run_computer_operation(
                intent=intent,
                intent_event_id=event.id,
            )
            != operation
        ):
            raise ValueError("active computer operation projection is inconsistent.")
        if any(
            candidate.payload.get("operation_id") == operation_id
            for candidate in event_store.list_events_by_type(
                event_types=(SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,),
                operation_id=operation_id,
                limit=1,
            )
        ):
            raise ValueError("active computer operation already has terminal evidence.")
        expected_reservation = ComputerExecutionPhysicalResourceReservation(
            physical_resource_lock_id=operation.payload["physical_resource_lock_id"],
            operation_schema_id=SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID,
            operation_id=operation.operation_id,
            reserved_at=operation.payload["created_at"],
        )
        if (
            operations.get_physical_resource_reservation(
                operation.payload["physical_resource_lock_id"]
            )
            != expected_reservation
        ):
            raise ValueError("active computer operation reservation is inconsistent.")
        move = session.runtime.get_move(operation.payload["move_id"])
        self._require_exact_active_operation_move(
            move,
            intent=intent,
            delegation=delegation,
            run_id=run_id,
        )
        quarantine = session.computer_quarantine
        return (
            quarantine.list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
                operation=operation,
            )
        )

    def _require_exact_active_operation_move(
        self,
        move: Move | None,
        *,
        intent: SequentialRunComputerExecutionIntent,
        delegation: SequentialRunDelegation,
        run_id: str,
    ) -> None:
        payload = intent.payload
        if (
            type(move) is not Move
            or move.id != payload["move_id"]
            or move.run_id != run_id
            or move.sequence != payload["move_sequence"]
            or move.move_type != "agent.run.computer_execution.v1"
            or move.state is not MoveState.RUNNING
        ):
            raise ValueError("active computer Move is inconsistent.")
        metadata = AgentRunSequentialMoveMetadata(move.payload).payload
        t1_delegation = _exact_cancellation_t1_delegation(
            current=delegation,
            intent=intent,
            admission_revision=metadata["delegation_revision_at_admission"],
        )
        validate_sequential_run_computer_execution_intent_delegation(
            intent,
            delegation=t1_delegation,
        )
        binding = self._binding.payload
        authority = self._authority_scope.payload
        computer = self._run_binding
        expected = (
            (metadata["invocation_id"], payload["invocation_id"]),
            (metadata["agent_provider_id"], binding["agent_provider_id"]),
            (metadata["agent_provider_plugin_id"], binding["agent_provider_plugin_id"]),
            (metadata["execution_profile"], binding["execution_profile"]),
            (metadata["binding_digest"], self._binding.digest),
            (metadata["authority_scope_schema_id"], authority["schema_id"]),
            (metadata["authority_scope_digest"], self._authority_scope.digest),
            (metadata["delegation_id"], t1_delegation.delegation_id),
            (
                metadata["delegation_scope_digest"],
                t1_delegation.delegation_scope_digest,
            ),
            (metadata["delegation_revision_at_admission"], t1_delegation.revision),
            (metadata["move_role"], "computer_execution"),
            (metadata["role_binding_digest"], self._binding.computer_binding_digest),
            (metadata["computer_provider_id"], computer["provider_id"]),
            (metadata["computer_provider_plugin_id"], computer["provider_plugin_id"]),
            (metadata["resource_reference"], computer["resource_reference"]),
            (metadata["allowance_ordinal"], payload["allowance_ordinal"]),
            (metadata["payload_persisted"], False),
            (metadata["response_data_persisted"], False),
            (payload["agent_binding_digest"], self._binding.digest),
            (payload["binding"], computer),
            (payload["policy"], self._run_policy.payload),
            (payload["limits"], self._run_limits.payload),
            (payload["physical_resource_lock_id"], self._direct_binding.physical_resource_lock_id),
            (payload["operation_id"], t1_delegation.active_operation_id),
        )
        if any(actual != wanted for actual, wanted in expected):
            raise ValueError("active computer Move lineage is inconsistent.")

    def _prepare_mounted_resource(
        self,
        *,
        durable_quarantine_ids: tuple[str, ...],
    ) -> PreparedComputerResource:
        return self._catalog.prepare_resource(
            resource_reference=self._identity.resource_reference,
            identity=self._identity,
            durable_quarantined_physical_resource_lock_ids=durable_quarantine_ids,
        )


_FIXTURE_COMPUTER_PROOF_GUARD = object()

# Production-neutral name for the same exact mounted-resource proof.  The old
# fixture spelling remains an alias while existing Sub-goal-1 callers migrate.
SequentialComputerCurrentnessProof = SequentialFixtureComputerCurrentnessProof


def _mint_sequential_fixture_computer_currentness_from_prepared_resource(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_resource: PreparedComputerResource,
    run_resource: SequentialRunComputerResourcePreparation,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
) -> SequentialFixtureComputerCurrentnessProof:
    """Mint fixture proof only from one catalog-created, freshly prepared resource."""

    try:
        home = resolve_home(app_home)
        roots = _canonical_source_roots(plugin_source_roots)
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or type(prepared_resource) is not PreparedComputerResource
            or type(run_resource) is not SequentialRunComputerResourcePreparation
            or type(binding) is not SequentialAgentRunBinding
            or type(authority_scope) is not SequentialAgentRunAuthorityScope
        ):
            raise ValueError
        catalog = mounted_runtime.computer_resources
        direct = prepared_resource.binding
        run_binding = run_resource.binding
        run_policy = run_resource.policy
        run_limits = run_resource.limits
        if (
            type(catalog) is not MountedComputerResourceCatalog
            or type(direct) is not ComputerExecutionBinding
            or catalog.host_generation_id != direct.host_generation_id
            or not _sequential_binding_matches_direct(
                sequential=binding.computer_binding,
                direct=direct,
            )
            or not sequential_run_computer_resource_matches_profile(
                run_resource,
                binding=run_binding,
                policy=run_policy,
                limits=run_limits,
            )
            or run_binding != binding.computer_binding
            or run_resource._direct_binding_for_currentness() != direct
            or binding.payload["host_generation_id"] != direct.host_generation_id
            or authority_scope.payload["binding_digest"] != binding.digest
            or authority_scope.payload["computer_output_flow_id"]
            != SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID
        ):
            raise ValueError
        mounted_loading = _sequential_exact_host_loading_result(
            mounted_runtime=mounted_runtime,
            app_home=home,
            source_roots=roots,
        )
        if (
            type(mounted_loading) is not PluginRuntimeLoadingResult
            or mounted_loading is not mounted_runtime.loading_result
        ):
            raise ValueError
        facet = _one_current_facet(
            mounted_loading,
            provider_id=direct.provider_id,
            provider_plugin_id=direct.provider_plugin_id,
        )
        recipe = facet.supervisor_launch_recipe
        if recipe is None:
            raise ValueError
        identity = ComputerResourcePreparationIdentity(
            host_generation_id=direct.host_generation_id,
            resource_reference=direct.resource_reference,
            physical_resource_lock_id=direct.physical_resource_lock_id,
            binding_digest=direct.binding_digest,
            policy_digest=direct.policy_digest,
            limits_digest=direct.limits_digest,
        )
        proof = SequentialFixtureComputerCurrentnessProof(
            _guard=_FIXTURE_COMPUTER_PROOF_GUARD,
            app_home=home,
            source_roots=roots,
            mounted_runtime=mounted_runtime,
            binding=binding,
            authority_scope=authority_scope,
            direct_binding=direct,
            run_resource=run_resource,
            run_binding=run_binding,
            run_policy=run_policy,
            run_limits=run_limits,
            identity=identity,
            facet_identity=_facet_identity(facet),
            runtime_artifact_paths=recipe.runtime_artifact_paths,
        )
        initial = proof._inspect_mounted_resource(enforce_shared_quarantine=True)
        if initial is not SEQUENTIAL_EXECUTION_CURRENT:
            raise ValueError
        return proof
    except Exception:
        raise RuntimeError("fixture computer currentness proof is unavailable.") from None


def _mint_sequential_computer_currentness_from_prepared_resource(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_resource: PreparedComputerResource,
    run_resource: SequentialRunComputerResourcePreparation,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
) -> SequentialComputerCurrentnessProof:
    """Production-neutral mint for one exact freshly prepared resource."""

    return _mint_sequential_fixture_computer_currentness_from_prepared_resource(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        prepared_resource=prepared_resource,
        run_resource=run_resource,
        binding=binding,
        authority_scope=authority_scope,
    )


def _one_current_facet(
    runtime: PluginRuntimeLoadingResult,
    *,
    provider_id: str,
    provider_plugin_id: str,
) -> ComputerProviderRuntimeFacet:
    matches = tuple(
        facet
        for facet in runtime.computer_provider_runtime_facets
        if getattr(facet, "provider_id", None) == provider_id
        and getattr(facet, "provider_plugin_id", None) == provider_plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not ComputerProviderRuntimeFacet:
        raise _ComputerRuntimeIdentityDrift
    return matches[0]


def _exact_cancellation_t1_delegation(
    *,
    current: SequentialRunDelegation,
    intent: SequentialRunComputerExecutionIntent,
    admission_revision: int,
) -> SequentialRunDelegation:
    """Recover only the exact post-T1 state hidden by one lawful expiry."""

    if (
        type(current) is not SequentialRunDelegation
        or type(intent) is not SequentialRunComputerExecutionIntent
        or type(admission_revision) is not int
        or current.active_operation_id is None
    ):
        raise ValueError("active computer T1 delegation lineage is unavailable.")
    if current.state in {
        SequentialRunDelegationState.ACTIVE,
        SequentialRunDelegationState.EXHAUSTED,
    }:
        if admission_revision != current.revision:
            raise ValueError("active computer T1 delegation revision drifted.")
        return current
    if (
        current.state is not SequentialRunDelegationState.EXPIRED
        or admission_revision != current.revision - 1
    ):
        raise ValueError("active computer T1 delegation revision drifted.")

    prior = replace(
        current,
        state=SequentialRunDelegationState.ACTIVE,
        revision=admission_revision,
        state_changed_at=intent.recorded_at,
    )
    reproduced = expire_sequential_run_delegation_at_access(
        prior,
        expected_revision=admission_revision,
        observed_at=current.state_changed_at,
    )
    if reproduced != current:
        raise ValueError("expired computer T1 delegation lineage is inconsistent.")
    return prior


def _facet_identity(facet: ComputerProviderRuntimeFacet) -> tuple[object, ...]:
    if type(facet) is not ComputerProviderRuntimeFacet:
        raise TypeError
    sidecar = facet.contract_sidecar
    recipe = facet.supervisor_launch_recipe
    if recipe is None:
        raise ValueError
    return (
        facet.provider,
        facet.activated_manifest_digest,
        facet.runtime_artifact_revision,
        sidecar,
        recipe.provider_id,
        recipe.provider_plugin_id,
        recipe.capability_name,
        recipe.activated_manifest_digest,
        recipe.runtime_artifact_revision,
        recipe.runtime_artifact_paths,
        recipe.runtime_entrypoint,
        recipe.contract_sidecar_identity,
    )


def _sequential_binding_matches_direct(
    *,
    sequential: Any,
    direct: ComputerExecutionBinding,
) -> bool:
    try:
        platform_family = "windows" if direct.platform_family == "windows" else "posix"
        return sequential["platform_family"] == platform_family and all(
            sequential[field_name] == getattr(direct, field_name)
            for field_name in (_COMMON_BINDING_FIELDS)
        )
    except Exception:
        return False


def _prepared_resource_matches_sealed_run_profile(
    *,
    prepared: PreparedComputerResource,
    direct_binding: ComputerExecutionBinding,
    run_binding: Any,
    run_policy: SequentialRunComputerPolicy,
    run_limits: SequentialRunComputerLimits,
) -> bool:
    """Compare fresh mounted facts with immutable Run-profile snapshots."""

    try:
        if (
            type(prepared) is not PreparedComputerResource
            or type(prepared.binding) is not ComputerExecutionBinding
            or type(direct_binding) is not ComputerExecutionBinding
            or type(run_policy) is not SequentialRunComputerPolicy
            or type(run_limits) is not SequentialRunComputerLimits
            or prepared.binding != direct_binding
            or not _sequential_binding_matches_direct(
                sequential=run_binding,
                direct=prepared.binding,
            )
            or run_binding["policy_digest"] != run_policy.digest
            or run_binding["limits_digest"] != run_limits.digest
            or run_policy.payload["limits_digest"] != run_limits.digest
        ):
            return False
        fresh_limits = sequential_run_computer_limits_from_direct(
            prepared.mounted_resource.descriptor.limits,
            platform_family=prepared.binding.platform_family,
        )
    except Exception:
        return False
    return fresh_limits == run_limits


def _delegation_matches_run_policy(
    *,
    delegation: SequentialRunDelegation,
    policy: Any,
) -> bool:
    try:
        scope = delegation.scope.payload
        return (
            scope["predicate_count"] == policy["predicate_count"]
            and scope["allowance_total"] == policy["computer_allowance"]
            and scope["command_origin"] in tuple(policy["allowed_origins"])
            and _delegation_lifetime_seconds(scope) == policy["delegation_lifetime_seconds"]
        )
    except Exception:
        return False


def _delegation_lifetime_seconds(scope: Any) -> int:
    from datetime import datetime

    consumed_at = datetime.fromisoformat(scope["consumed_at"].replace("Z", "+00:00"))
    expires_at = datetime.fromisoformat(scope["expires_at"].replace("Z", "+00:00"))
    return int((expires_at - consumed_at).total_seconds())


def _canonical_source_roots(value: Any) -> tuple[Path, ...]:
    if type(value) is not tuple or any(not isinstance(root, Path) for root in value):
        raise ValueError
    roots = tuple(root.expanduser().resolve() for root in value)
    if len(roots) != len(set(roots)):
        raise ValueError
    return roots


_CURRENTNESS_INSPECTION_IMPLEMENTATIONS = tuple(
    (name, getattr(SequentialComputerCurrentnessProof, name))
    for name in (
        "inspect_fixture_computer_currentness",
        "_inspect_mounted_resource",
        "_prepare_mounted_resource",
    )
)
