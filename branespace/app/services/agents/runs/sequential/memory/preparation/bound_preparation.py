"""Private composition owner for one exact bound-Memory sequential preparation."""

from __future__ import annotations

from contextlib import ExitStack, nullcontext, suppress
from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
    SequentialResponseConstructionBoundMemoryInitialOwner,
    _mint_sequential_response_construction_bound_memory_initial_owner,
)
from branespace.app.services.agents.runs.sequential.construction.memory.preparation_handoff import (
    _deposit_response_construction_memory_preparation_from_source,
    _memory_initial_owner_handoff_owns,
    _memory_preparation_handoff_owns,
    _publish_response_construction_memory_initial_owner_from_source,
    _publish_response_construction_memory_preparation_from_source,
    _SequentialResponseConstructionMemoryPreparationHandoff,
)
from branespace.app.services.agents.runs.sequential.execution.host.custody import (
    _sequential_exact_host_loading_result,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.extensions.runtime.facets.requirement_normalization import (
    AgentRunSequentialWorkerRuntimeFacet,
)
from branespace.app.services.governance.permissions.storage import runtime_authority_transaction
from branespace.app.services.memory.operation_authority.authority_commands import (
    AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON,
    MemoryOperationAuthorityOutcomeUnknown,
)
from branespace.app.services.memory.operation_authority.caller_operations import (
    _finalize_sequential_memory_profile_scoped_callers,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveProfileCallerConstructionClaim,
    _MemoryRecallProfileCallerConstructionClaim,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _AdmittedMemoryObserveProfilePlan,
    _AdmittedMemoryRecallProfilePlan,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_coordination.plans.retention_dependencies import (
    _resolve_memory_retention_dependency_from_settings,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _prepare_sequential_memory_profile_plan_coordinations,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareResult,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .authority import (
    _grant_sequential_memory_profile_pair_authority,
    current_pair_snapshot,
)
from .initial_owner import (
    SequentialBoundMemoryInitialOwner,
    SequentialMemoryPrebindingAdmissionCustody,
    _capture_sequential_memory_prebinding_admission_for_initial_challenge,
    _mint_sequential_bound_memory_initial_owner,
)
from .outer_prebinding import (
    _AgentRunSequentialMemoryOuterPrebinding,
    _begin_sequential_memory_profile_caller_construction_pair,
    _mint_sequential_memory_profile_caller_execution_identity,
    _prepare_agent_run_sequential_memory_outer_prebinding,
)

__all__: tuple[str, ...] = ()

_MEMORY_RECIPIENT_ID = "agent.memory_recipient.sequential_agent.v1"
_MEMORY_DOWNSTREAM_FLOW_ID = "agent.memory_downstream_flow.sequential_bound_model.v1"
_MEMORY_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_MEMORY_LIMITS_ID = "agent.memory_limits.bounded.v1"
_MEMORY_RECALL_DEPENDENCY_ID = "agent.memory_dependency.recall.v1"
_MEMORY_OBSERVE_DEPENDENCY_ID = "agent.memory_dependency.observe.v1"


class _SequentialBoundMemoryPreparation:
    """Own the existing exact ADR-121 pair until initial-owner transfer."""

    __slots__ = (
        "_initial_prebinding",
        "_observe_admitted",
        "_observe_claim",
        "_outer",
        "_owned",
        "_recall_admitted",
        "_recall_claim",
        "_state",
        "_source_completion_fence",
        "_source_completion_owner",
        "_source_completion_receipt",
    )

    def __init__(
        self,
        *,
        outer: _AgentRunSequentialMemoryOuterPrebinding,
        recall_claim: _MemoryRecallProfileCallerConstructionClaim,
        observe_claim: _MemoryObserveProfileCallerConstructionClaim,
        recall_admitted: _AdmittedMemoryRecallProfilePlan,
        observe_admitted: _AdmittedMemoryObserveProfilePlan,
        initial_prebinding: SequentialMemoryPrebindingAdmissionCustody,
    ) -> None:
        if (
            type(outer) is not _AgentRunSequentialMemoryOuterPrebinding
            or type(recall_claim) is not _MemoryRecallProfileCallerConstructionClaim
            or type(observe_claim) is not _MemoryObserveProfileCallerConstructionClaim
            or type(recall_admitted) is not _AdmittedMemoryRecallProfilePlan
            or type(observe_admitted) is not _AdmittedMemoryObserveProfilePlan
            or type(initial_prebinding) is not SequentialMemoryPrebindingAdmissionCustody
        ):
            raise TypeError
        self._outer = outer
        self._recall_claim = recall_claim
        self._observe_claim = observe_claim
        self._recall_admitted = recall_admitted
        self._observe_admitted = observe_admitted
        self._initial_prebinding = initial_prebinding
        self._owned = [
            outer,
            recall_claim,
            observe_claim,
            recall_admitted,
            observe_admitted,
        ]
        self._state = "ready"
        self._source_completion_owner = None
        self._source_completion_fence = None
        self._source_completion_receipt = None

    def binding_fields(self) -> dict[str, Any]:
        """Derive the final correlated group only from both admitted plans."""

        # These immutable plan facts remain readable after transfer. They confer
        # no authority; the initial or Run owner retains the actual pair custody.
        if self._state not in {"ready", "transferred"}:
            raise RuntimeError
        recall_plan = self._recall_admitted.plan
        observe_plan = self._observe_admitted.plan
        recall_plan.__post_init__()
        observe_plan.__post_init__()
        if len(recall_plan.participants) != 1 or len(observe_plan.participants) != 1:
            raise RuntimeError
        recall = recall_plan.participants[0]
        observe = observe_plan.participants[0]
        if (
            type(recall) is not PreparedMemoryRecallParticipant
            or type(observe) is not PreparedMemoryObserveParticipant
            or recall.provider.provider_plugin_id != observe.provider.provider_plugin_id
        ):
            raise RuntimeError
        return {
            "memory_mode": "bound",
            "memory_plugin_id": recall.provider.provider_plugin_id,
            "memory_scope_id": recall.selection.memory_scope.memory_scope_id,
            "memory_scope_digest": recall.binding.payload["memory_scope_digest"],
            "memory_recall_provider_id": recall.provider.provider_id,
            "memory_recall_binding_digest": recall.binding.digest,
            "memory_recall_authority_scope_digest": recall.authority_scope.digest,
            "memory_observe_provider_id": observe.provider.provider_id,
            "memory_observe_binding_digest": observe.binding.digest,
            "memory_observe_authority_scope_digest": observe.authority_scope.digest,
            "memory_recipient_id": recall.selection.recipient.recipient_id,
            "memory_downstream_flow_id": (recall.selection.downstream_flow.downstream_flow_id),
            "memory_policy_id": recall.selection.policy.policy_id,
            "memory_limits_id": recall.selection.limits.limits_id,
            "memory_recall_dependency_id": recall.selection.dependency.dependency_id,
            "memory_observe_dependency_id": observe.selection.dependency.dependency_id,
        }

    def disclosure_evidence(self):
        """Detach semantic disclosure proof from the exact admitted Memory pair.

        This contains no private generation pin or execution authority. Kernel
        derivation independently joins every digest to the exact Run binding.
        """
        from branespace.kernel.domain.tools.agent.authority.disclosure import (
            FunctionToolMemoryDisclosureEvidence,
        )

        self.binding_fields()
        recall = self._recall_admitted.plan.participants[0]
        observe = self._observe_admitted.plan.participants[0]
        query = recall.selection.dependency.query_embedding
        document = observe.selection.dependency.document_embedding
        return FunctionToolMemoryDisclosureEvidence(
            recall_binding=recall.binding,
            observe_binding=observe.binding,
            recall_dependency=recall.selection.dependency.payload,
            observe_dependency=observe.selection.dependency.payload,
            query_embedding_dependency=None if query is None else query.payload,
            document_embedding_dependency=None if document is None else document.payload,
        )

    def finalize_initial_owner(
        self,
        *,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        prepare_result: SequentialRunPrepareResult,
        request: AgentRunRequest,
        command_origin: str,
        remote=None,
        expected_turn=None,
    ) -> SequentialBoundMemoryInitialOwner:
        """Finalize and transfer the exact pair into challenge-affine custody."""

        if self._state != "ready" or command_origin not in {
            LOCAL_CLI_COMMAND_ORIGIN,
            LOCAL_HTTP_COMMAND_ORIGIN,
            "remote.channel",
        }:
            raise RuntimeError
        if command_origin == "remote.channel":
            from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority

            if (
                type(remote) is not _RemoteTurnAuthority
                or authority_scope.payload["initiator"] != remote.initiator.payload
            ):
                raise RuntimeError
            remote.require_current()
        elif remote is not None:
            raise RuntimeError
        try:
            authority_runtime = _sequential_exact_host_loading_result(
                mounted_runtime=mounted_runtime, app_home=app_home, source_roots=source_roots
            )
            if authority_runtime is None:
                raise RuntimeError
            recall_plan = self._recall_admitted.plan
            observe_plan = self._observe_admitted.plan
            from branespace.app.services.extensions.runtime.mounted.observations import (
                observe_runtime_publications,
            )

            with ExitStack() as preparation:
                current = None
                if remote is None and expected_turn is not None:
                    current = preparation.enter_context(
                        current_pair_snapshot(
                            app_home,
                            authority_runtime,
                            recall_plan,
                            observe_plan,
                        )
                    )
                with ExitStack() as grants:
                    session, transaction = None if current is None else current.session, None
                    if remote is None and current is None:
                        session, transaction = grants.enter_context(
                            runtime_authority_transaction(
                                home=app_home,
                                runtime_loading_result=authority_runtime,
                                storage_provider=authority_runtime._publication_metadata.storage_provider,
                            )
                        )
                    if session is not None:
                        from branespace.app.services.agents.runs.function_tools.preparation.initial_observation import (
                            require_preparing_turn,
                        )

                        require_preparing_turn(session, expected_turn)
                    with observe_runtime_publications(
                        self._outer._runtime_publications(),
                        storage_session=session,
                        transaction_scope=transaction,
                    ) as observed:
                        execution_identity = self._own(
                            _mint_sequential_memory_profile_caller_execution_identity(
                                outer_prebinding=self._outer,
                                binding=binding,
                                authority_scope=authority_scope,
                                recall_plan=recall_plan,
                                observe_plan=observe_plan,
                                runtime_observation=observed,
                            )
                        )
                        recall_seal, observe_seal = (
                            _finalize_sequential_memory_profile_scoped_callers(
                                recall_claim=self._recall_claim,
                                observe_claim=self._observe_claim,
                                recall_plan=recall_plan,
                                observe_plan=observe_plan,
                                execution_identity=execution_identity,
                                runtime_observation=observed,
                            )
                        )
                    self._own(recall_seal)
                    self._own(observe_seal)
                    if remote is None:
                        _grant_sequential_memory_profile_pair_authority(
                            storage_provider=authority_runtime._publication_metadata.storage_provider,
                            home=app_home,
                            execution_identity=execution_identity,
                            recall_plan=recall_plan,
                            observe_plan=observe_plan,
                            command_origin=command_origin,
                            actor_id=None,
                            runtime_snapshot=authority_runtime,
                            _storage_session=session,
                            _transaction_scope=transaction,
                            **({"_existing_pair": current} if current is not None else {}),
                        )
                # A genuine grant write still needs acknowledged cleanup and a fresh read.
                # An already-active pair and its host-only finalization share one snapshot.
                publication = authority_runtime._publication_metadata
                if current is None:
                    phase = preparation.enter_context(
                        publication.storage_provider.phase_session(
                            readonly=True,
                            expected_history=publication.history,
                        )
                    )
                    session, history = preparation.enter_context(phase.admitted_read())
                    if history != publication.history:
                        raise RuntimeError
                    if expected_turn is not None:
                        from branespace.app.services.agents.runs.function_tools.preparation.initial_observation import (
                            require_preparing_turn,
                        )

                        require_preparing_turn(session, expected_turn)
                else:
                    session = current.session
                recall_prepared, observe_prepared = (
                    _prepare_sequential_memory_profile_plan_coordinations(
                        home=app_home,
                        plugin_source_roots=source_roots,
                        mounted_runtime=mounted_runtime,
                        execution_identity=execution_identity,
                        recall_admitted=self._recall_admitted,
                        observe_admitted=self._observe_admitted,
                        recall_caller_seal=recall_seal,
                        observe_caller_seal=observe_seal,
                        storage_session=session,
                    )
                )
                self._own(recall_prepared)
                self._own(observe_prepared)
                owner = _mint_sequential_bound_memory_initial_owner(
                    app_home=app_home,
                    plugin_source_roots=source_roots,
                    mounted_runtime=mounted_runtime,
                    prebinding_admission=self._initial_prebinding,
                    recall_prepared_owner=recall_prepared,
                    observe_prepared_owner=observe_prepared,
                    execution_identity=execution_identity,
                    binding=binding,
                    authority_scope=authority_scope,
                    prepare_result=prepare_result,
                    request=request,
                    storage_session=session,
                )
            self._state = "transferred"
            return owner
        except TransactionOutcomeUnknownError as error:
            self.revoke()
            raise MemoryOperationAuthorityOutcomeUnknown(
                AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON
            ) from error
        except BaseException:
            self.revoke()
            raise

    def finalize_response_construction_initial_owner(
        self,
        *,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        prepare_result: SequentialRunResponseConstructionPrepareResult,
        request: AgentRunRequest,
        command_origin: str,
        _publication_handoff: _SequentialResponseConstructionMemoryPreparationHandoff | None = None,
    ) -> SequentialResponseConstructionBoundMemoryInitialOwner:
        """Finalize the unchanged ADR-121 pair into exact selected-v2 custody."""

        if (
            self._state != "ready"
            or command_origin
            not in {
                LOCAL_CLI_COMMAND_ORIGIN,
                LOCAL_HTTP_COMMAND_ORIGIN,
            }
            or type(_publication_handoff)
            is not _SequentialResponseConstructionMemoryPreparationHandoff
        ):
            raise RuntimeError
        owner: SequentialResponseConstructionBoundMemoryInitialOwner | None = None
        try:
            authority_runtime = _sequential_exact_host_loading_result(
                mounted_runtime=mounted_runtime, app_home=app_home, source_roots=source_roots
            )
            if authority_runtime is None:
                raise RuntimeError
            recall_plan = self._recall_admitted.plan
            observe_plan = self._observe_admitted.plan
            execution_identity = self._own(
                _mint_sequential_memory_profile_caller_execution_identity(
                    outer_prebinding=self._outer,
                    binding=binding,
                    authority_scope=authority_scope,
                    recall_plan=recall_plan,
                    observe_plan=observe_plan,
                )
            )
            recall_seal, observe_seal = _finalize_sequential_memory_profile_scoped_callers(
                recall_claim=self._recall_claim,
                observe_claim=self._observe_claim,
                recall_plan=recall_plan,
                observe_plan=observe_plan,
                execution_identity=execution_identity,
            )
            self._own(recall_seal)
            self._own(observe_seal)
            _grant_sequential_memory_profile_pair_authority(
                storage_provider=authority_runtime._publication_metadata.storage_provider,
                runtime_snapshot=authority_runtime,
                home=app_home,
                execution_identity=execution_identity,
                recall_plan=recall_plan,
                observe_plan=observe_plan,
                command_origin=command_origin,
                actor_id=None,
            )
            recall_prepared, observe_prepared = (
                _prepare_sequential_memory_profile_plan_coordinations(
                    home=app_home,
                    plugin_source_roots=source_roots,
                    mounted_runtime=mounted_runtime,
                    execution_identity=execution_identity,
                    recall_admitted=self._recall_admitted,
                    observe_admitted=self._observe_admitted,
                    recall_caller_seal=recall_seal,
                    observe_caller_seal=observe_seal,
                )
            )
            self._own(recall_prepared)
            self._own(observe_prepared)
            owner = _mint_sequential_response_construction_bound_memory_initial_owner(
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                prebinding_admission=self._initial_prebinding,
                recall_prepared_owner=recall_prepared,
                observe_prepared_owner=observe_prepared,
                execution_identity=execution_identity,
                binding=binding,
                authority_scope=authority_scope,
                prepare_result=prepare_result,
                request=request,
                _publication_handoff=_publication_handoff,
            )
            if _publication_handoff is not None and not (
                _publish_response_construction_memory_initial_owner_from_source(
                    _publication_handoff,
                    preparation=self,
                    owner=owner,
                )
            ):
                raise RuntimeError
            self._state = "owner_published"
            return owner
        except BaseException:
            if _publication_handoff is not None and (
                (
                    owner is None
                    and _memory_preparation_handoff_owns(
                        _publication_handoff,
                        preparation=self,
                    )
                )
                or (
                    owner is not None
                    and _memory_initial_owner_handoff_owns(
                        _publication_handoff,
                        preparation=self,
                        owner=owner,
                    )
                )
            ):
                if owner is not None:
                    self._state = "owner_published"
                raise
            self.revoke()
            raise

    def _complete_response_construction_initial_owner_publication(
        self,
        *,
        owner: SequentialResponseConstructionBoundMemoryInitialOwner,
    ) -> None:
        """Disarm the source only after the exact destination retained the owner."""

        if type(owner) is not SequentialResponseConstructionBoundMemoryInitialOwner:
            raise RuntimeError from None
        fence, receipt = owner._source_generation_fence_for_preparation_ack()
        if self._state == "owner_published":
            self._source_completion_owner = owner
            self._source_completion_fence = fence
            self._source_completion_receipt = receipt
            self._state = "source_ack_pending"
        if (
            self._state not in {"source_ack_pending", "transferred"}
            or self._source_completion_receipt is not receipt
            or (
                self._source_completion_owner is not None
                and self._source_completion_owner is not owner
            )
            or (
                self._source_completion_fence is not None
                and self._source_completion_fence is not fence
            )
        ):
            raise RuntimeError from None
        if self._state == "source_ack_pending":
            self._initial_prebinding._acknowledge_response_construction_initial_owner_transfer(
                fence=fence,
                receipt=receipt,
            )
            self._state = "transferred"
        self._clear_response_construction_source_aliases()

    def _own(self, owner: Any) -> Any:
        self._owned.append(owner)
        return owner

    def revoke(self) -> None:
        """Revoke every live pretransfer component in reverse construction order."""

        if self._state in {"revoked", "transferred"}:
            return
        self._state = "revoked"
        for owner in reversed(self._owned):
            with suppress(BaseException):
                object.__getattribute__(owner, "_revoke")()

    def _revoke_for_response_construction_preparation_handoff(self) -> None:
        """Retry the retained outer/pair aggregate before clearing aliases."""

        if self._state == "transferred":
            self._clear_response_construction_source_aliases()
            return
        if self._state == "revoked" and self._outer is None:
            return
        if self._state not in {
            "ready",
            "owner_published",
            "source_ack_pending",
            "cleanup_pending",
        }:
            raise RuntimeError from None
        self._state = "cleanup_pending"
        outer = self._outer
        if type(outer) is not _AgentRunSequentialMemoryOuterPrebinding:
            raise RuntimeError from None
        outer._revoke_for_response_construction_preparation_handoff()
        self._clear_response_construction_source_aliases()
        self._source_completion_receipt = None
        self._state = "revoked"

    def _clear_response_construction_source_aliases(self) -> None:
        self._owned = []
        self._outer = None
        self._recall_claim = None
        self._observe_claim = None
        self._recall_admitted = None
        self._observe_admitted = None
        self._initial_prebinding = None
        self._source_completion_owner = None
        self._source_completion_fence = None

    def __repr__(self) -> str:
        return "<sequential bound Memory preparation>"


def _bound_memory_selections(
    values: tuple[object, object, object] | None,
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    host_observations=None,
) -> tuple[_MemoryRecallPrebindingSelection, _MemoryObservePrebindingSelection] | None:
    if values is None:
        return None
    if (
        type(values) is not tuple
        or len(values) != 3
        or any(type(value) is not str or not value for value in values)
    ):
        raise ValueError
    recall_provider_id, observe_provider_id, memory_scope_id = values
    retention_inference = _resolve_memory_retention_dependency_from_settings(
        home=app_home,
        plugin_source_roots=source_roots,
        runtime_snapshot=runtime_snapshot,
        memory_observe_provider_id=observe_provider_id,
        host_observations=host_observations,
    )
    profiles = {
        "memory_scope": MemoryScopeProfile(memory_scope_id),
        "recipient": MemoryRecipientProfile(_MEMORY_RECIPIENT_ID),
        "downstream_flow": MemoryDownstreamFlowProfile(_MEMORY_DOWNSTREAM_FLOW_ID),
        "policy": MemoryPolicyProfile(_MEMORY_POLICY_ID),
        "limits": MemoryLimitsProfile(_MEMORY_LIMITS_ID),
    }
    return (
        _MemoryRecallPrebindingSelection(
            provider_id=recall_provider_id,
            participant_ordinal=0,
            participant_required=True,
            dependency_id=_MEMORY_RECALL_DEPENDENCY_ID,
            **profiles,
        ),
        _MemoryObservePrebindingSelection(
            provider_id=observe_provider_id,
            participant_ordinal=0,
            participant_required=True,
            dependency_id=_MEMORY_OBSERVE_DEPENDENCY_ID,
            retention_inference=retention_inference,
            **profiles,
        ),
    )


def _prepare_sequential_bound_memory(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    worker_facet: AgentRunSequentialWorkerRuntimeFacet,
    model_provider_id: str,
    model_id: str,
    recall_selection: _MemoryRecallPrebindingSelection,
    observe_selection: _MemoryObservePrebindingSelection,
    _publication_handoff: _SequentialResponseConstructionMemoryPreparationHandoff | None = None,
    host_observations=None,
) -> _SequentialBoundMemoryPreparation:
    owners: list[object] = []
    prepared: _SequentialBoundMemoryPreparation | None = None
    transferred = False
    try:
        outer = _prepare_agent_run_sequential_memory_outer_prebinding(
            home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            worker_facet=worker_facet,
            model_provider_id=model_provider_id,
            model_id=model_id,
            _response_construction_handoff=_publication_handoff,
            host_observations=host_observations,
        )
        owners.append(outer)

        def host_runtime():
            return (
                nullcontext(None)
                if host_observations is None
                else host_observations.host_runtime(outer._runtime_publications())
            )

        # One preparation stage owns these pure construction handoffs.
        # Provider effects and Run custody retain their separate fresh readers.
        with host_runtime():
            with host_runtime() as observed:
                caller_activation = outer._caller_activation_for_exact_mounted_runtime(
                    mounted_runtime=mounted_runtime,
                    app_home=app_home,
                    source_roots=source_roots,
                    runtime_observation=observed,
                )
                recall_selections = (recall_selection,)
                observe_selections = (observe_selection,)
                recall_claim, observe_claim = (
                    _begin_sequential_memory_profile_caller_construction_pair(
                        outer_prebinding=outer,
                        recall_selections=recall_selections,
                        observe_selections=observe_selections,
                        runtime_observation=observed,
                    )
                )
            owners.extend((recall_claim, observe_claim))
            with host_runtime() as observed:
                recall_lease = recall_claim._begin_plan_admission(
                    selections=recall_selections, runtime_observation=observed
                )
            recall_admitted = _admit_memory_recall_profile_plan(
                home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                prebinding_plan=_MemoryRecallPrebindingPlan(
                    caller_plugin_id=caller_activation.plugin_id,
                    selections=recall_selections,
                ),
                admission_lease=recall_lease,
                _retain_for_response_construction=_publication_handoff is not None,
                host_observations=host_observations,
            )
            owners.append(recall_admitted)
            with host_runtime() as observed:
                observe_lease = observe_claim._begin_plan_admission(
                    selections=observe_selections, runtime_observation=observed
                )
            observe_admitted = _admit_memory_observe_profile_plan(
                home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                prebinding_plan=_MemoryObservePrebindingPlan(
                    caller_plugin_id=caller_activation.plugin_id,
                    selections=observe_selections,
                ),
                admission_lease=observe_lease,
                _retain_for_response_construction=_publication_handoff is not None,
                host_observations=host_observations,
            )
            owners.append(observe_admitted)
            initial_prebinding = (
                _capture_sequential_memory_prebinding_admission_for_initial_challenge(
                    outer_prebinding=outer,
                    recall_admitted=recall_admitted,
                    observe_admitted=observe_admitted,
                    publication=mounted_runtime.loading_result._publication_metadata,
                )
            )
            prepared = _SequentialBoundMemoryPreparation(
                outer=outer,
                recall_claim=recall_claim,
                observe_claim=observe_claim,
                recall_admitted=recall_admitted,
                observe_admitted=observe_admitted,
                initial_prebinding=initial_prebinding,
            )
            if _publication_handoff is not None:
                if not _deposit_response_construction_memory_preparation_from_source(
                    _publication_handoff,
                    preparation=prepared,
                ):
                    raise RuntimeError
                if not _publish_response_construction_memory_preparation_from_source(
                    _publication_handoff,
                    preparation=prepared,
                ):
                    raise RuntimeError
            transferred = True
            return prepared

    finally:
        if not transferred and not (
            prepared is not None
            and _publication_handoff is not None
            and _memory_preparation_handoff_owns(
                _publication_handoff,
                preparation=prepared,
            )
        ):
            for owner in reversed(owners):
                with suppress(BaseException):
                    object.__getattribute__(owner, "_revoke")()


_CONSUMPTION_DISPATCH = (("binding_fields", _SequentialBoundMemoryPreparation.binding_fields),)
