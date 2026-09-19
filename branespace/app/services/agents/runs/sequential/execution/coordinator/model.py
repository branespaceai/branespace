"""Cohesive model callback composition for the ADR-123 coordinator."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.app.services.agents.runs.sequential.callbacks.model.callback import (
    SequentialAgentModelCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackIdentity,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.ledger import (
    SequentialAgentModelFactLedgerAdapter,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.services.branes.service import BraneRegistryService

from .preparation import (
    _SequentialPreparedExecution,
)


def _compose_sequential_model_callback(
    *,
    prepared: _SequentialPreparedExecution,
    metadata: Mapping[str, Any],
    transactions: SQLiteUnitOfWork,
    events: SQLiteEventStore,
    relations: SQLiteRelationStore,
    branes: BraneRegistryService,
    lifecycle: SequentialAgentMoveLifecycleOwner,
) -> SequentialAgentModelCallback:
    return SequentialAgentModelCallback(
        identity=_model_identity(prepared, metadata),
        custody=prepared.model,
        session=prepared.currentness,
        ledger=SequentialAgentModelFactLedgerAdapter(
            transactions=transactions,
            events=events,
            relation_writer=branes,
            relation_store=relations,
        ),
        lifecycle=lifecycle,
    )


def _model_identity(
    prepared: _SequentialPreparedExecution,
    metadata: Mapping[str, Any],
) -> SequentialAgentModelCallbackIdentity:
    claim = prepared.session
    binding = claim.binding.payload
    child = prepared.model.child
    return SequentialAgentModelCallbackIdentity(
        invocation_id=metadata["invocation_id"],
        job_id=claim.job.id,
        run_id=claim.run.id,
        initiator=metadata["initiator"],
        agent_provider_id=binding["agent_provider_id"],
        agent_provider_plugin_id=binding["agent_provider_plugin_id"],
        binding_digest=claim.binding.digest,
        authority_scope_schema_id=claim.authority_scope.payload["schema_id"],
        authority_scope_digest=claim.authority_scope.digest,
        delegation_id=claim.delegation.delegation_id,
        delegation_scope_digest=claim.delegation.delegation_scope_digest,
        delegation_revision_at_admission=claim.delegation.revision,
        model_provider_id=binding["model_provider_id"],
        model_provider_plugin_id=binding["model_provider_plugin_id"],
        model_id=binding["model_id"],
        model_authority_scope_schema_id=child.authority_scope.schema_id,
        model_authority_scope_digest=child.authority_scope.digest,
        memory_mode=binding["memory_mode"],
        worker_generation_id=prepared.worker.worker_generation_id,
        execution_profile=binding["execution_profile"],
    )


__all__ = []
