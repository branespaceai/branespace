from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass

from branespace.app.services.agents.runs.sequential.memory.execution.callback_adr121 import (
    SequentialADR121MemoryRecallOwner,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SequentialMemoryObservationIdentity,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation_adapter import (
    SequentialADR121MemoryObserveOwner,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.authority import (
    _grant_sequential_memory_profile_pair_authority,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.currentness import (
    mint_sequential_adr121_memory_pair_currentness,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
    _capture_sequential_memory_prebinding_admission_for_initial_challenge,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
    _begin_sequential_memory_profile_caller_construction_pair,
    _mint_sequential_memory_profile_caller_execution_identity,
    _prepare_agent_run_sequential_memory_outer_prebinding,
)
from branespace.app.services.extensions.runtime import (
    AgentRunSequentialWorkerRuntimeFacet,
    MountedPluginRuntime,
)
from branespace.app.services.memory.operation_authority.caller_operations import (
    _finalize_sequential_memory_profile_scoped_callers,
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
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _prepare_sequential_memory_profile_plan_coordinations,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
    _retention_dependency_from_runtime,
)
from tests.support.memory.operations.operation_plans import (
    _provider_id,
)

_MEMORY_SCOPE_ID = "fixture.memory.scope.sequential.v1"
_MEMORY_RECIPIENT_ID = "agent.memory_recipient.sequential_agent.v1"
_MEMORY_DOWNSTREAM_FLOW_ID = "agent.memory_downstream_flow.sequential_bound_model.v1"
_MEMORY_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_MEMORY_LIMITS_ID = "agent.memory_limits.bounded.v1"
_MEMORY_RECALL_DEPENDENCY_ID = "agent.memory_dependency.recall.v1"
_MEMORY_OBSERVE_DEPENDENCY_ID = "agent.memory_dependency.observe.v1"


@dataclass(slots=True)
class SequentialBoundMemoryAdmission:
    outer_prebinding: object
    recall_claim: object
    observe_claim: object
    recall_admitted: object
    observe_admitted: object
    initial_challenge_prebinding: object

    def revoke(self) -> None:
        for value in (
            self.recall_admitted,
            self.observe_admitted,
            self.recall_claim,
            self.observe_claim,
            self.outer_prebinding,
        ):
            with suppress(BaseException):
                value._revoke()


@dataclass(slots=True)
class SequentialBoundMemoryCoordination:
    execution_identity: object
    recall_prepared_owner: object
    observe_prepared_owner: object
    observe_participant: object

    def revoke(self) -> None:
        for owner in (self.recall_prepared_owner, self.observe_prepared_owner):
            with suppress(BaseException):
                owner._revoke()


@dataclass(slots=True)
class SequentialBoundMemoryRuntimeOwners:
    currentness: object
    recall_owner: SequentialADR121MemoryRecallOwner
    observe_owner: SequentialADR121MemoryObserveOwner
    recall_revalidate: Callable[[], str | None]
    connection: object

    def close(self) -> None:
        with suppress(BaseException):
            self.connection.close()


def prepare_sequential_bound_memory_admission(
    *,
    fixture: object,
    mounted_runtime: MountedPluginRuntime,
    worker_facet: AgentRunSequentialWorkerRuntimeFacet,
    caller_plugin_id: str,
) -> SequentialBoundMemoryAdmission:
    profiles = {
        "memory_scope": MemoryScopeProfile(_MEMORY_SCOPE_ID),
        "recipient": MemoryRecipientProfile(_MEMORY_RECIPIENT_ID),
        "downstream_flow": MemoryDownstreamFlowProfile(_MEMORY_DOWNSTREAM_FLOW_ID),
        "policy": MemoryPolicyProfile(_MEMORY_POLICY_ID),
        "limits": MemoryLimitsProfile(_MEMORY_LIMITS_ID),
    }
    recall_selection = _MemoryRecallPrebindingSelection(
        provider_id=_provider_id(1, "recall"),
        participant_ordinal=0,
        participant_required=True,
        dependency_id=_MEMORY_RECALL_DEPENDENCY_ID,
        **profiles,
    )
    observe_selection = _MemoryObservePrebindingSelection(
        provider_id=_provider_id(1, "observe"),
        participant_ordinal=0,
        participant_required=True,
        dependency_id=_MEMORY_OBSERVE_DEPENDENCY_ID,
        retention_inference=_retention_dependency_from_runtime(mounted_runtime.loading_result),
        **profiles,
    )
    recall_selections = (recall_selection,)
    observe_selections = (observe_selection,)
    outer = _prepare_agent_run_sequential_memory_outer_prebinding(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=mounted_runtime,
        worker_facet=worker_facet,
        model_provider_id=MODEL_INFER_PROVIDER_ID,
        model_id=RETENTION_MODEL_ID,
    )
    recall_claim, observe_claim = _begin_sequential_memory_profile_caller_construction_pair(
        outer_prebinding=outer,
        recall_selections=recall_selections,
        observe_selections=observe_selections,
    )
    try:
        recall_admitted = _admit_memory_recall_profile_plan(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=mounted_runtime,
            prebinding_plan=_MemoryRecallPrebindingPlan(
                caller_plugin_id=caller_plugin_id,
                selections=recall_selections,
            ),
            admission_lease=recall_claim._begin_plan_admission(selections=recall_selections),
        )
        observe_admitted = _admit_memory_observe_profile_plan(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=mounted_runtime,
            prebinding_plan=_MemoryObservePrebindingPlan(
                caller_plugin_id=caller_plugin_id,
                selections=observe_selections,
            ),
            admission_lease=observe_claim._begin_plan_admission(selections=observe_selections),
        )
        return SequentialBoundMemoryAdmission(
            outer_prebinding=outer,
            recall_claim=recall_claim,
            observe_claim=observe_claim,
            recall_admitted=recall_admitted,
            observe_admitted=observe_admitted,
            initial_challenge_prebinding=(
                _capture_sequential_memory_prebinding_admission_for_initial_challenge(
                    outer_prebinding=outer,
                    recall_admitted=recall_admitted,
                    observe_admitted=observe_admitted,
                )
            ),
        )
    except BaseException:
        with suppress(BaseException):
            recall_claim._revoke()
        with suppress(BaseException):
            observe_claim._revoke()
        with suppress(BaseException):
            outer._revoke()
        raise


def sequential_bound_memory_binding_fields(
    admission: SequentialBoundMemoryAdmission | None,
) -> dict[str, object]:
    if admission is None:
        return {
            "memory_mode": "disabled",
            "memory_plugin_id": None,
            "memory_scope_id": None,
            "memory_scope_digest": None,
            "memory_recall_provider_id": None,
            "memory_recall_binding_digest": None,
            "memory_recall_authority_scope_digest": None,
            "memory_observe_provider_id": None,
            "memory_observe_binding_digest": None,
            "memory_observe_authority_scope_digest": None,
            "memory_recipient_id": None,
            "memory_downstream_flow_id": None,
            "memory_policy_id": None,
            "memory_limits_id": None,
            "memory_recall_dependency_id": None,
            "memory_observe_dependency_id": None,
        }
    recall = admission.recall_admitted.plan.participants[0]
    observe = admission.observe_admitted.plan.participants[0]
    if recall.provider.provider_plugin_id != observe.provider.provider_plugin_id:
        raise AssertionError("sequential fixture Memory pair is not from one plugin")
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
        "memory_downstream_flow_id": recall.selection.downstream_flow.downstream_flow_id,
        "memory_policy_id": recall.selection.policy.policy_id,
        "memory_limits_id": recall.selection.limits.limits_id,
        "memory_recall_dependency_id": recall.selection.dependency.dependency_id,
        "memory_observe_dependency_id": observe.selection.dependency.dependency_id,
    }


def finalize_sequential_bound_memory_coordination(
    *,
    fixture: object,
    mounted_runtime: MountedPluginRuntime,
    admission: SequentialBoundMemoryAdmission,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
) -> SequentialBoundMemoryCoordination:
    recall_plan = admission.recall_admitted.plan
    observe_plan = admission.observe_admitted.plan
    identity = _mint_sequential_memory_profile_caller_execution_identity(
        outer_prebinding=admission.outer_prebinding,
        binding=binding,
        authority_scope=authority_scope,
        recall_plan=recall_plan,
        observe_plan=observe_plan,
    )
    recall_seal, observe_seal = _finalize_sequential_memory_profile_scoped_callers(
        recall_claim=admission.recall_claim,
        observe_claim=admission.observe_claim,
        execution_identity=identity,
        recall_plan=recall_plan,
        observe_plan=observe_plan,
    )
    _grant_sequential_memory_profile_pair_authority(
        runtime_snapshot=mounted_runtime.loading_result,
        storage_provider=mounted_runtime.loading_result._publication_metadata.storage_provider,
        home=fixture.app_home,
        execution_identity=identity,
        recall_plan=recall_plan,
        observe_plan=observe_plan,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id=None,
    )
    recall_prepared, observe_prepared = _prepare_sequential_memory_profile_plan_coordinations(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=mounted_runtime,
        execution_identity=identity,
        recall_admitted=admission.recall_admitted,
        observe_admitted=admission.observe_admitted,
        recall_caller_seal=recall_seal,
        observe_caller_seal=observe_seal,
    )
    return SequentialBoundMemoryCoordination(
        execution_identity=identity,
        recall_prepared_owner=recall_prepared,
        observe_prepared_owner=observe_prepared,
        observe_participant=observe_plan.participants[0],
    )


def release_sequential_bound_memory_initial_generation_fence_for_test_fixture(
    *,
    admission: SequentialBoundMemoryAdmission,
    coordination: SequentialBoundMemoryCoordination,
) -> None:
    """Mirror production's post-commit initial-fence transfer for the fixture."""

    generation_fence = admission.initial_challenge_prebinding._claim_finalized_pair(
        execution_identity=coordination.execution_identity,
        recall_owner=coordination.recall_prepared_owner,
        observe_owner=coordination.observe_prepared_owner,
    )
    generation_fence.release()


def build_sequential_bound_memory_runtime_owners(
    *,
    fixture: object,
    mounted_runtime: MountedPluginRuntime,
    coordination: SequentialBoundMemoryCoordination,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    claim: object,
    request: object,
) -> SequentialBoundMemoryRuntimeOwners:
    currentness = mint_sequential_adr121_memory_pair_currentness(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=mounted_runtime,
        recall_prepared_owner=coordination.recall_prepared_owner,
        observe_prepared_owner=coordination.observe_prepared_owner,
        execution_identity=coordination.execution_identity,
        sequential_binding=binding,
        sequential_authority_scope=authority_scope,
        run_id=claim.run.id,
        host_generation_id=binding.payload["host_generation_id"],
    )
    connection = connect_existing_database(database_path(fixture.app_home))
    event_reader = SQLiteEventStore(connection)

    def revalidate_memory() -> str | None:
        result = currentness.inspect_bound_memory_pair_currentness(
            binding=binding,
            authority_scope=authority_scope,
            run_id=claim.run.id,
            host_generation_id=binding.payload["host_generation_id"],
        )
        if result.ready:
            return None
        if result.reason_code == "binding_or_authority_changed":
            return "authority_denied"
        return "unavailable"

    recall_owner = SequentialADR121MemoryRecallOwner(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=mounted_runtime,
        prepared_owner=coordination.recall_prepared_owner,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        event_reader=event_reader,
        revalidate=revalidate_memory,
        pair_currentness=currentness,
    )
    observe = coordination.observe_participant
    observe_owner = SequentialADR121MemoryObserveOwner(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=mounted_runtime,
        prepared_owner=coordination.observe_prepared_owner,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        event_reader=event_reader,
        original_input=request.text_goals,
        identity=SequentialMemoryObservationIdentity(
            invocation_id=claim.delegation.scope.payload["invocation_id"],
            job_id=claim.job.id,
            run_id=claim.run.id,
            agent_provider_id=binding.payload["agent_provider_id"],
            agent_provider_plugin_id=binding.payload["agent_provider_plugin_id"],
            binding_digest=binding.digest,
            authority_scope_digest=authority_scope.digest,
            memory_observe_provider_id=observe.provider.provider_id,
            memory_plugin_id=observe.provider.provider_plugin_id,
            memory_observe_manifest_digest=observe.provider_activation.manifest_digest,
            memory_observe_runtime_artifact_revision=(
                observe.provider_activation.runtime_artifact_revision
            ),
            memory_observe_binding_digest=observe.binding.digest,
            memory_observe_authority_scope_digest=observe.authority_scope.digest,
            memory_scope_digest=observe.binding.payload["memory_scope_digest"],
        ),
        pair_currentness=currentness,
    )
    return SequentialBoundMemoryRuntimeOwners(
        currentness=currentness,
        recall_owner=recall_owner,
        observe_owner=observe_owner,
        recall_revalidate=revalidate_memory,
        connection=connection,
    )


__all__ = [
    "SequentialBoundMemoryAdmission",
    "SequentialBoundMemoryCoordination",
    "SequentialBoundMemoryRuntimeOwners",
    "build_sequential_bound_memory_runtime_owners",
    "finalize_sequential_bound_memory_coordination",
    "prepare_sequential_bound_memory_admission",
    "release_sequential_bound_memory_initial_generation_fence_for_test_fixture",
    "sequential_bound_memory_binding_fields",
]
