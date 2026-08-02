"""Private exact Core authority inputs for sequential lifecycle consumption."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from branespace.app.services.agent_runs.sequential.initial_memory_owner import (
    SequentialBoundMemoryInitialOwner,
)
from branespace.app.services.agent_runs.sequential.session_challenge_initialization import (
    _capture_sequential_run_consumption_authority_snapshot,
    _SequentialConsumptionActivationExpectation,
    _SequentialConsumptionGrantExpectation,
    _SequentialRunConsumptionAuthoritySnapshot,
)
from branespace.app.services.memory.operation_authority.authority_checks import (
    _embedding_grant_expectation,
    _memory_observe_grant_expectation,
    _memory_recall_grant_expectation,
    _retention_inference_grant_expectation,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_observe_execution_profile,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.models.inference.bound_invocations import (
    _PresealedModelInferenceChild,
)
from branespace.app.services.plugin_runtime import ActivatedPluginManifestDigest
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME

_AUTHORITY_UNAVAILABLE = "sequential consumption authority unavailable."


def _seal_sequential_run_consumption_authority(
    *,
    app_home: Path,
    prepare_result: SequentialRunPrepareResult,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    model_child: _PresealedModelInferenceChild,
    memory_owner: SequentialBoundMemoryInitialOwner | None,
) -> _SequentialRunConsumptionAuthoritySnapshot:
    """Seal every selected activation, grant, and physical-lock predicate."""

    activations, grants = _consumption_authority_expectations(
        prepare_result=prepare_result,
        binding=binding,
        authority_scope=authority_scope,
        model_child=model_child,
        memory_owner=memory_owner,
    )
    return _capture_sequential_run_consumption_authority_snapshot(
        app_home=app_home,
        activations=activations,
        grants=grants,
        binding_digest=binding.digest,
        physical_resource_lock_id=binding.computer_binding["physical_resource_lock_id"],
    )


def _consumption_authority_expectations(
    *,
    prepare_result: SequentialRunPrepareResult,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    model_child: _PresealedModelInferenceChild,
    memory_owner: SequentialBoundMemoryInitialOwner | None,
) -> tuple[
    tuple[_SequentialConsumptionActivationExpectation, ...],
    tuple[_SequentialConsumptionGrantExpectation, ...],
]:
    bound = binding.payload
    if (
        type(model_child) is not _PresealedModelInferenceChild
        or model_child.caller_activation.plugin_id != bound["agent_provider_plugin_id"]
        or model_child.caller_activation.manifest_digest != bound["agent_manifest_digest"]
        or model_child.caller_activation.runtime_artifact_revision
        != bound["agent_runtime_artifact_revision"]
        or model_child.provider_activation.plugin_id != bound["model_provider_plugin_id"]
        or model_child.provider_activation.manifest_digest != bound["model_manifest_digest"]
        or model_child.provider_activation.runtime_artifact_revision
        != bound["model_runtime_artifact_revision"]
    ):
        raise ValueError(_AUTHORITY_UNAVAILABLE)
    agent_code = SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
    computer_code = SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED
    memory_code = SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
    computer = bound["computer_binding"]
    activations = [
        _activation_expectation(model_child.caller_activation, agent_code),
        _activation_expectation(model_child.provider_activation, agent_code),
        _activation_expectation(
            ActivatedPluginManifestDigest(
                plugin_id=computer["provider_plugin_id"],
                manifest_digest=computer["activated_manifest_digest"],
                runtime_artifact_revision=computer["runtime_artifact_revision"],
            ),
            computer_code,
        ),
    ]
    grants = [
        _SequentialConsumptionGrantExpectation(
            grant=ScopedPermissionGrant(
                caller_plugin_id=model_child.caller_activation.plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=model_child.authority_scope.schema_id,
                authority_scope_digest=model_child.authority_scope.digest,
            ),
            authority_scope=model_child.authority_scope.payload,
            invalidation_code=agent_code,
        )
    ]
    if memory_owner is not None:
        recall, observe = memory_owner._exact_plans_for_consumption_fence(
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=authority_scope,
        )
        memory_activations, memory_grants = _memory_authority_expectations(
            recall=recall,
            observe=observe,
            invalidation_code=memory_code,
        )
        activations.extend(memory_activations)
        grants.extend(memory_grants)
    elif bound["memory_mode"] != "disabled":
        raise ValueError(_AUTHORITY_UNAVAILABLE)
    return tuple(activations), tuple(grants)


def _memory_authority_expectations(
    *,
    recall: PreparedMemoryRecallPlan,
    observe: PreparedMemoryObservePlan,
    invalidation_code: SequentialRunSupervisedChallengeInvalidationCode,
) -> tuple[
    list[_SequentialConsumptionActivationExpectation],
    list[_SequentialConsumptionGrantExpectation],
]:
    if (
        type(recall) is not PreparedMemoryRecallPlan
        or type(observe) is not PreparedMemoryObservePlan
    ):
        raise ValueError(_AUTHORITY_UNAVAILABLE)
    recall.__post_init__()
    observe.__post_init__()
    activations = [
        _activation_expectation(recall.caller_activation, invalidation_code),
        _activation_expectation(observe.caller_activation, invalidation_code),
    ]
    grants: list[_SequentialConsumptionGrantExpectation] = []
    for participant in recall.participants:
        activations.extend(
            _memory_participant_activations(
                participant=participant,
                invalidation_code=invalidation_code,
            )
        )
        grants.append(
            _grant_expectation(
                _memory_recall_grant_expectation(participant),
                invalidation_code,
            )
        )
        embedding = participant.selection.dependency.query_embedding
        if embedding is not None:
            grants.append(
                _grant_expectation(
                    _embedding_grant_expectation(embedding),
                    invalidation_code,
                )
            )
    for participant in observe.participants:
        activations.extend(
            _memory_participant_activations(
                participant=participant,
                invalidation_code=invalidation_code,
            )
        )
        profile = _resolve_memory_observe_execution_profile(participant=participant)
        if not profile.persistence_admitted:
            continue
        grants.append(
            _grant_expectation(
                _memory_observe_grant_expectation(participant),
                invalidation_code,
            )
        )
        dependency = participant.selection.dependency
        if dependency.retention_inference is not None:
            grants.append(
                _grant_expectation(
                    _retention_inference_grant_expectation(
                        dependency.retention_inference,
                    ),
                    invalidation_code,
                )
            )
        if dependency.document_embedding is not None:
            grants.append(
                _grant_expectation(
                    _embedding_grant_expectation(dependency.document_embedding),
                    invalidation_code,
                )
            )
    return activations, grants


def _memory_participant_activations(
    *,
    participant: object,
    invalidation_code: SequentialRunSupervisedChallengeInvalidationCode,
) -> list[_SequentialConsumptionActivationExpectation]:
    caller = getattr(participant, "caller_activation", None)
    provider = getattr(participant, "provider_activation", None)
    dependency = getattr(getattr(participant, "selection", None), "dependency", None)
    owner = getattr(dependency, "owner_activation", None)
    if any(type(value) is not ActivatedPluginManifestDigest for value in (caller, provider, owner)):
        raise ValueError(_AUTHORITY_UNAVAILABLE)
    values = [caller, provider, owner]
    retention = getattr(dependency, "retention_inference", None)
    if retention is not None:
        values.extend((retention.caller_activation, retention.provider_activation))
    for embedding in (
        getattr(dependency, "query_embedding", None),
        getattr(dependency, "document_embedding", None),
    ):
        if embedding is None:
            continue
        embedded = embedding.binding
        if (
            embedded.caller_plugin_id != owner.plugin_id
            or embedded.caller_activated_manifest_digest != owner.manifest_digest
        ):
            raise ValueError(_AUTHORITY_UNAVAILABLE)
        values.append(
            ActivatedPluginManifestDigest(
                plugin_id=embedded.provider_plugin_id,
                manifest_digest=embedded.provider_activated_manifest_digest,
                runtime_artifact_revision=embedded.provider_runtime_artifact_revision,
            )
        )
    return [_activation_expectation(value, invalidation_code) for value in values]


def _activation_expectation(
    activation: ActivatedPluginManifestDigest,
    invalidation_code: SequentialRunSupervisedChallengeInvalidationCode,
) -> _SequentialConsumptionActivationExpectation:
    return _SequentialConsumptionActivationExpectation(
        activation=activation,
        invalidation_code=invalidation_code,
    )


def _grant_expectation(
    expectation: tuple[ScopedPermissionGrant, object],
    invalidation_code: SequentialRunSupervisedChallengeInvalidationCode,
) -> _SequentialConsumptionGrantExpectation:
    grant, authority_scope = expectation
    if type(grant) is not ScopedPermissionGrant or not isinstance(authority_scope, Mapping):
        raise ValueError(_AUTHORITY_UNAVAILABLE)
    return _SequentialConsumptionGrantExpectation(
        grant=grant,
        authority_scope=authority_scope,
        invalidation_code=invalidation_code,
    )


__all__: tuple[str, ...] = ()
