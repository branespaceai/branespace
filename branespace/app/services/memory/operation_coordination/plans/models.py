from __future__ import annotations

from dataclasses import (
    dataclass,
    field,
)

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDependencyProfile,
    derive_memory_observe_binding,
    derive_memory_recall_binding,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryOperationProfileValidationError,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
    validate_memory_operation_profile_id,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OPERATION_MAX_PARTICIPANTS,
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor

MEMORY_OPERATION_PLAN_UNAVAILABLE_REASON = "Memory operation plan unavailable."


class MemoryOperationPlanError(RuntimeError):
    """Fixed host-facing failure for Memory operation-plan resolution."""


@dataclass(frozen=True, slots=True, repr=False)
class MemoryObserveParticipantSelection:
    provider_id: str
    participant_ordinal: int
    participant_required: bool
    memory_scope: MemoryScopeProfile
    recipient: MemoryRecipientProfile
    downstream_flow: MemoryDownstreamFlowProfile
    policy: MemoryPolicyProfile
    limits: MemoryLimitsProfile
    dependency: MemoryDependencyProfile

    def __post_init__(self) -> None:
        _validate_selection(self, capability_name=MEMORY_OBSERVE_CAPABILITY_NAME)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRecallParticipantSelection:
    provider_id: str
    participant_ordinal: int
    participant_required: bool
    memory_scope: MemoryScopeProfile
    recipient: MemoryRecipientProfile
    downstream_flow: MemoryDownstreamFlowProfile
    policy: MemoryPolicyProfile
    limits: MemoryLimitsProfile
    dependency: MemoryDependencyProfile

    def __post_init__(self) -> None:
        _validate_selection(self, capability_name=MEMORY_RECALL_CAPABILITY_NAME)


@dataclass(frozen=True, slots=True, repr=False)
class PreparedMemoryObserveParticipant:
    selection: MemoryObserveParticipantSelection
    caller_activation: ActivatedPluginManifestDigest
    provider: ActiveCapabilityProviderDescriptor
    provider_activation: ActivatedPluginManifestDigest
    provider_contract: ProviderContractSidecarResult
    provider_load_result: PluginRuntimeLoadResult
    handler: ProviderHandlerReference = field(repr=False, compare=False)
    binding: MemoryObserveBinding
    authority_scope: MemoryObserveAuthorityScope

    def __post_init__(self) -> None:
        _validate_prepared_participant(
            self,
            selection_type=MemoryObserveParticipantSelection,
            binding_type=MemoryObserveBinding,
            scope_type=MemoryObserveAuthorityScope,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
        )


@dataclass(frozen=True, slots=True, repr=False)
class PreparedMemoryRecallParticipant:
    selection: MemoryRecallParticipantSelection
    caller_activation: ActivatedPluginManifestDigest
    provider: ActiveCapabilityProviderDescriptor
    provider_activation: ActivatedPluginManifestDigest
    provider_contract: ProviderContractSidecarResult
    provider_load_result: PluginRuntimeLoadResult
    handler: ProviderHandlerReference = field(repr=False, compare=False)
    binding: MemoryRecallBinding
    authority_scope: MemoryRecallAuthorityScope

    def __post_init__(self) -> None:
        _validate_prepared_participant(
            self,
            selection_type=MemoryRecallParticipantSelection,
            binding_type=MemoryRecallBinding,
            scope_type=MemoryRecallAuthorityScope,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
        )


@dataclass(frozen=True, slots=True, repr=False)
class PreparedMemoryObservePlan:
    caller_activation: ActivatedPluginManifestDigest
    participants: tuple[PreparedMemoryObserveParticipant, ...]

    def __post_init__(self) -> None:
        _validate_prepared_plan(
            caller_activation=self.caller_activation,
            participants=self.participants,
            participant_type=PreparedMemoryObserveParticipant,
        )


@dataclass(frozen=True, slots=True, repr=False)
class PreparedMemoryRecallPlan:
    caller_activation: ActivatedPluginManifestDigest
    participants: tuple[PreparedMemoryRecallParticipant, ...]

    def __post_init__(self) -> None:
        _validate_prepared_plan(
            caller_activation=self.caller_activation,
            participants=self.participants,
            participant_type=PreparedMemoryRecallParticipant,
        )


def _validate_selection(
    selection: MemoryObserveParticipantSelection | MemoryRecallParticipantSelection,
    *,
    capability_name: str,
) -> None:
    try:
        validate_memory_operation_profile_id("provider_id", selection.provider_id)
    except MemoryOperationProfileValidationError:
        raise _plan_unavailable() from None
    if (
        type(selection.participant_ordinal) is not int
        or selection.participant_ordinal < 0
        or selection.participant_ordinal >= MEMORY_OPERATION_MAX_PARTICIPANTS
        or type(selection.participant_required) is not bool
        or type(selection.memory_scope) is not MemoryScopeProfile
        or type(selection.recipient) is not MemoryRecipientProfile
        or type(selection.downstream_flow) is not MemoryDownstreamFlowProfile
        or type(selection.policy) is not MemoryPolicyProfile
        or type(selection.limits) is not MemoryLimitsProfile
        or type(selection.dependency) is not MemoryDependencyProfile
        or selection.dependency.memory_capability_name != capability_name
    ):
        raise _plan_unavailable()


def _validate_selection_tuple(
    selections: object,
    *,
    selection_type: type[MemoryObserveParticipantSelection]
    | type[MemoryRecallParticipantSelection],
) -> None:
    if type(selections) is not tuple or len(selections) > MEMORY_OPERATION_MAX_PARTICIPANTS:
        raise _plan_unavailable()
    if any(type(selection) is not selection_type for selection in selections):
        raise _plan_unavailable()
    provider_ids = tuple(selection.provider_id for selection in selections)
    ordinals = tuple(selection.participant_ordinal for selection in selections)
    if len(provider_ids) != len(set(provider_ids)) or len(ordinals) != len(set(ordinals)):
        raise _plan_unavailable()


def _validate_prepared_participant(
    prepared: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    *,
    selection_type: type[MemoryObserveParticipantSelection]
    | type[MemoryRecallParticipantSelection],
    binding_type: type[MemoryObserveBinding] | type[MemoryRecallBinding],
    scope_type: type[MemoryObserveAuthorityScope] | type[MemoryRecallAuthorityScope],
    capability_name: str,
) -> None:
    if (
        type(prepared) not in (PreparedMemoryObserveParticipant, PreparedMemoryRecallParticipant)
        or type(prepared.selection) is not selection_type
        or type(prepared.caller_activation) is not ActivatedPluginManifestDigest
        or type(prepared.provider) is not ActiveCapabilityProviderDescriptor
        or type(prepared.provider_activation) is not ActivatedPluginManifestDigest
        or type(prepared.provider_contract) is not ProviderContractSidecarResult
        or type(prepared.provider_load_result) is not PluginRuntimeLoadResult
        or type(prepared.handler) is not ProviderHandlerReference
        or type(prepared.binding) is not binding_type
        or type(prepared.authority_scope) is not scope_type
        or prepared.provider.capability_name != capability_name
        or prepared.selection.provider_id != prepared.provider.provider_id
        or prepared.provider_activation.plugin_id != prepared.provider.provider_plugin_id
        or prepared.provider_contract.provider_id != prepared.provider.provider_id
        or prepared.provider_contract.provider_plugin_id != prepared.provider.provider_plugin_id
        or prepared.provider_contract.capability_name != capability_name
        or prepared.provider_contract.activated_manifest_digest
        != prepared.provider_activation.manifest_digest
        or prepared.provider_contract.runtime_artifact_revision
        != prepared.provider_activation.runtime_artifact_revision
        or prepared.handler.provider_id != prepared.provider.provider_id
        or prepared.handler.provider_plugin_id != prepared.provider.provider_plugin_id
        or prepared.handler.capability_name != capability_name
        or not prepared.handler.accepts_context
        or prepared.provider.risk_class is not RiskClass.HIGH
        or prepared.provider_activation.runtime_artifact_revision is None
        or prepared.selection.dependency.owner_activation != prepared.provider_activation
        or prepared.binding.caller_plugin_id != prepared.caller_activation.plugin_id
        or prepared.binding.provider_id != prepared.provider.provider_id
        or prepared.binding.provider_plugin_id != prepared.provider.provider_plugin_id
        or prepared.authority_scope.payload["binding_digest"] != prepared.binding.digest
        or prepared.provider_load_result.state is not PluginRuntimeLoadState.LOADED
        or prepared.provider_load_result.plugin_id != prepared.provider.provider_plugin_id
        or prepared.provider_load_result.provider_ids.count(prepared.provider.provider_id) != 1
        or prepared.provider_load_result.provider_handler_ids.count(prepared.provider.provider_id)
        != 1
        or prepared.provider_load_result.provider_contract_sidecars.count(
            prepared.provider_contract
        )
        != 1
    ):
        raise _plan_unavailable()
    selection = prepared.selection
    try:
        if type(prepared) is PreparedMemoryObserveParticipant:
            expected_binding = derive_memory_observe_binding(
                caller_activation=prepared.caller_activation,
                provider=prepared.provider,
                provider_activation=prepared.provider_activation,
                provider_contract=prepared.provider_contract,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=selection.policy,
                limits=selection.limits,
                dependency=selection.dependency,
            )
            expected_scope = MemoryObserveAuthorityScope.from_binding(expected_binding)
        else:
            expected_binding = derive_memory_recall_binding(
                caller_activation=prepared.caller_activation,
                provider=prepared.provider,
                provider_activation=prepared.provider_activation,
                provider_contract=prepared.provider_contract,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=selection.policy,
                limits=selection.limits,
                dependency=selection.dependency,
            )
            expected_scope = MemoryRecallAuthorityScope.from_binding(expected_binding)
    except Exception:
        raise _plan_unavailable() from None
    if prepared.binding != expected_binding or prepared.authority_scope != expected_scope:
        raise _plan_unavailable()


def _validate_prepared_plan(
    *,
    caller_activation: ActivatedPluginManifestDigest,
    participants: object,
    participant_type: type[PreparedMemoryObserveParticipant]
    | type[PreparedMemoryRecallParticipant],
) -> None:
    if (
        type(caller_activation) is not ActivatedPluginManifestDigest
        or type(participants) is not tuple
    ):
        raise _plan_unavailable()
    if len(participants) > MEMORY_OPERATION_MAX_PARTICIPANTS or any(
        type(participant) is not participant_type for participant in participants
    ):
        raise _plan_unavailable()
    provider_ids = tuple(participant.selection.provider_id for participant in participants)
    ordinals = tuple(participant.selection.participant_ordinal for participant in participants)
    if (
        len(provider_ids) != len(set(provider_ids))
        or len(ordinals) != len(set(ordinals))
        or any(participant.caller_activation != caller_activation for participant in participants)
    ):
        raise _plan_unavailable()


def _prepared_participant_matches(
    current: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    prepared: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
) -> bool:
    if type(current) is not type(prepared) or current != prepared:
        return False
    try:
        current_handler = current.handler
        prepared_handler = prepared.handler
        return (
            type(current_handler) is ProviderHandlerReference
            and type(prepared_handler) is ProviderHandlerReference
            and current_handler.provider_id == prepared_handler.provider_id
            and current_handler.provider_plugin_id == prepared_handler.provider_plugin_id
            and current_handler.capability_name == prepared_handler.capability_name
            and current_handler.accepts_context is prepared_handler.accepts_context
            and current_handler.handler is prepared_handler.handler
        )
    except Exception:
        return False


def _prepared_plan_matches(
    current: PreparedMemoryObservePlan | PreparedMemoryRecallPlan,
    prepared: PreparedMemoryObservePlan | PreparedMemoryRecallPlan,
) -> bool:
    if (
        type(current) is not type(prepared)
        or current.caller_activation != prepared.caller_activation
        or len(current.participants) != len(prepared.participants)
    ):
        return False
    return all(
        _prepared_participant_matches(current_participant, prepared_participant)
        for current_participant, prepared_participant in zip(
            current.participants,
            prepared.participants,
            strict=True,
        )
    )


def _observe_contract_identity() -> tuple[str, str, str]:
    return (
        MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_OBSERVE_CONTRACT_ID,
        MEMORY_OBSERVE_CONTRACT_DIGEST,
    )


def _recall_contract_identity() -> tuple[str, str, str]:
    return (
        MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_RECALL_CONTRACT_ID,
        MEMORY_RECALL_CONTRACT_DIGEST,
    )


def _plan_unavailable() -> MemoryOperationPlanError:
    return MemoryOperationPlanError(MEMORY_OPERATION_PLAN_UNAVAILABLE_REASON)
