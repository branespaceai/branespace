"""Value-only validators used by the sequential Memory outer proof."""

from __future__ import annotations

from branespace.app.runtime.agent_run_worker_recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
)

__all__: tuple[str, ...] = ()


def _validate_sequential_selection_pair(
    *,
    recall_selections: object,
    observe_selections: object,
) -> None:
    if (
        type(recall_selections) is not tuple
        or len(recall_selections) != 1
        or type(recall_selections[0]) is not _MemoryRecallPrebindingSelection
        or type(observe_selections) is not tuple
        or len(observe_selections) != 1
        or type(observe_selections[0]) is not _MemoryObservePrebindingSelection
    ):
        raise ValueError
    recall = recall_selections[0]
    observe = observe_selections[0]
    recall.__post_init__()
    observe.__post_init__()
    if (
        recall.participant_ordinal != 0
        or recall.participant_required is not True
        or observe.participant_ordinal != 0
        or observe.participant_required is not True
        or recall.memory_scope != observe.memory_scope
        or recall.recipient != observe.recipient
        or recall.downstream_flow != observe.downstream_flow
        or recall.policy != observe.policy
        or recall.limits != observe.limits
        or recall.recipient.recipient_id != "agent.memory_recipient.sequential_agent.v1"
        or recall.downstream_flow.downstream_flow_id
        != "agent.memory_downstream_flow.sequential_bound_model.v1"
        or recall.policy.policy_id != "agent.memory_policy.persistence_admitted.v1"
        or recall.limits.limits_id != "agent.memory_limits.bounded.v1"
        or recall.dependency_id != "agent.memory_dependency.recall.v1"
        or observe.dependency_id != "agent.memory_dependency.observe.v1"
        or observe.retention_inference is not None
    ):
        raise ValueError


def _worker_recipe_identity(
    recipe: AgentRunSequentialWorkerLaunchRecipe,
) -> tuple[object, ...]:
    if type(recipe) is not AgentRunSequentialWorkerLaunchRecipe:
        raise ValueError
    return (
        recipe.provider_id,
        recipe.provider_plugin_id,
        recipe.execution_profile,
        recipe.facet_id,
        recipe.activated_manifest_digest,
        recipe.runtime_artifact_revision,
        recipe.runtime_artifact_paths,
        recipe.staged_module_name,
        recipe.handler_name,
        recipe.contract_sidecar_identity,
    )
