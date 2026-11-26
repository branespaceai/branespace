"""Memory Recall and Observe composition for the exact prepared sequential Run."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
    _SequentialPreparedExecution,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback import (
    SequentialMemoryRecallCallback,
    SequentialMemoryRecallFacts,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    SequentialMemoryRecallIdentity,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SequentialMemoryObservation,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation_adapter import (
    SequentialMemoryObservationLedger,
)


def _memory_callback(
    *,
    prepared: _SequentialPreparedExecution,
    metadata: Any,
    lifecycle: SequentialAgentMoveLifecycleOwner,
    storage: RunStorage,
) -> SequentialMemoryRecallCallback | None:
    claim = prepared.session
    binding = claim.binding.payload
    if binding["memory_mode"] == "disabled":
        return None
    owner = prepared.memory_recall_owner
    revalidate = prepared.memory_recall_revalidate
    if owner is None or revalidate is None:
        raise RuntimeError("bound sequential Memory Recall custody is unavailable.")
    identity = SequentialMemoryRecallIdentity(
        invocation_id=metadata["invocation_id"],
        run_id=claim.run.id,
        agent_provider_id=binding["agent_provider_id"],
        agent_provider_plugin_id=binding["agent_provider_plugin_id"],
        binding_digest=claim.binding.digest,
        authority_scope_schema_id=claim.authority_scope.payload["schema_id"],
        authority_scope_digest=claim.authority_scope.digest,
        delegation_id=claim.delegation.delegation_id,
        delegation_scope_digest=claim.delegation.delegation_scope_digest,
        delegation_revision_at_admission=claim.delegation.revision,
        memory_provider_id=binding["memory_recall_provider_id"],
        memory_plugin_id=binding["memory_plugin_id"],
        memory_binding_digest=binding["memory_recall_binding_digest"],
        memory_authority_scope_digest=binding["memory_recall_authority_scope_digest"],
        execution_profile=binding["execution_profile"],
    )
    if (
        type(storage) is not RunStorage
        or storage.provider is not claim._storage_provider
        or storage.history != claim._history
    ):
        raise ValueError("Memory Recall storage participants are inconsistent.")
    owner._bind_run_storage(storage)
    facts = SequentialMemoryRecallFacts(identity=identity, owner=owner, storage=storage)
    return SequentialMemoryRecallCallback(
        memory_mode="bound",
        identity=identity,
        original_input=prepared.original_input,
        owner=owner,
        lifecycle=lifecycle,
        facts=facts,
        revalidate=revalidate,
    )


def _observation(
    *,
    prepared: _SequentialPreparedExecution,
    metadata: Any,
    clock: Callable[[], str],
    storage: RunStorage,
    expected_history,
) -> SequentialMemoryObservation:
    claim = prepared.session
    binding = claim.binding.payload
    if binding["memory_mode"] == "disabled":
        return SequentialMemoryObservation(
            memory_mode="disabled",
            identity=None,
            original_input=prepared.original_input,
            owner=None,
            ledger=None,
            clock=clock,
        )
    owner = prepared.memory_observe_owner
    if owner is None:
        raise RuntimeError("bound sequential Memory Observe custody is unavailable.")
    identity = owner.identity
    if (
        identity.invocation_id != metadata["invocation_id"]
        or identity.job_id != claim.job.id
        or identity.run_id != claim.run.id
        or identity.agent_provider_id != binding["agent_provider_id"]
        or identity.agent_provider_plugin_id != binding["agent_provider_plugin_id"]
        or identity.binding_digest != claim.binding.digest
        or identity.authority_scope_digest != claim.authority_scope.digest
        or identity.memory_observe_provider_id != binding["memory_observe_provider_id"]
        or identity.memory_plugin_id != binding["memory_plugin_id"]
        or identity.memory_observe_binding_digest != binding["memory_observe_binding_digest"]
        or identity.memory_observe_authority_scope_digest
        != binding["memory_observe_authority_scope_digest"]
        or identity.memory_scope_digest != binding["memory_scope_digest"]
    ):
        raise RuntimeError("bound sequential Memory Observe identity changed.")
    return SequentialMemoryObservation(
        memory_mode="bound",
        identity=identity,
        original_input=prepared.original_input,
        owner=owner,
        ledger=(
            SequentialMemoryObservationLedger(
                storage=storage, expected_history=expected_history, owner=owner
            )
        ),
        clock=clock,
    )
