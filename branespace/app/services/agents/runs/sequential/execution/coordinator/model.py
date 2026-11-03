"""Cohesive model callback composition for the ADR-123 coordinator."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from branespace.app.services.agents.debugging.attribution import capture_profile_coordinates
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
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
from branespace.kernel.services.branes.service import BraneRegistryService

from .preparation import (
    _SequentialPreparedExecution,
)


def _compose_sequential_model_callback(
    *,
    prepared: _SequentialPreparedExecution,
    metadata: Mapping[str, Any],
    lifecycle: SequentialAgentMoveLifecycleOwner,
    model_input_capture=None,
    activity_sink=None,
    storage: RunStorage,
) -> SequentialAgentModelCallback:
    capture_profile = None
    if model_input_capture is not None:
        try:
            turn = prepared.semantic_input.request.get("metadata", {}).get(
                "branespace.conversation_turn.v1", {}
            )
            with storage.read("model.capture_profile") as phase:
                capture_profile = capture_profile_coordinates(
                    job=prepared.session.job,
                    authority_scope=prepared.session.delegation.scope.payload["authority_scope"],
                    run_id=prepared.session.run.id,
                    turn_id=turn.get("turn_id"),
                    storage=phase.session,
                    expected_history=storage.history,
                    storage_phase=phase,
                )
        except Exception:
            pass  # Missing diagnostic attribution cannot fail execution.
    from branespace.app.services.models.context.sources import source_from_turn_metadata

    source = source_from_turn_metadata(
        storage_provider=prepared.session._storage_provider,
        request=prepared.semantic_input.request,
        binding=prepared.session.binding.payload,
        progress_sink=None if activity_sink is None else activity_sink.emit,
        run_id=prepared.session.run.id,
    )
    return SequentialAgentModelCallback(
        identity=_model_identity(prepared, metadata),
        custody=replace(prepared.model, conversation_source=source),
        session=prepared.currentness,
        storage=storage,
        ledger_for_phase=_model_fact_ledger,
        lifecycle=lifecycle,
        model_input_capture=model_input_capture,
        capture_profile=capture_profile,
    )


def _model_fact_ledger(phase) -> SequentialAgentModelFactLedgerAdapter:
    phase.require()
    session = phase.session
    return SequentialAgentModelFactLedgerAdapter(
        transactions=session.transactions,
        events=session.events,
        relation_writer=BraneRegistryService(
            branes=session.branes,
            relations=session.relations,
            events=session.events,
            transactions=session.transactions,
        ),
        relation_store=session.relations,
        storage_phase=phase,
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
