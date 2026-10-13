"""Compose optional exact native-tool callbacks for one sequential Run."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from branespace.app.services.agents.runs.sequential.callbacks.model.ledger import (
    SequentialAgentModelFactLedgerAdapter,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
    SequentialImageGenerationCallback,
    SequentialNativeToolCallbackIdentity,
    SequentialWebSearchCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.custody import (
    SequentialImageDraftCustody,
    SequentialNativeToolEffectCustody,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationEventStore
from branespace.kernel.ports.substrate.relations import RelationStore
from branespace.kernel.ports.substrate.transactions import RollbackVerifyingTransactionManager
from branespace.kernel.services.branes.service import BraneRegistryService

from .preparation import (
    _SequentialPreparedExecution,
)


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialNativeToolCallbacks:
    image_generation: SequentialImageGenerationCallback | None = field(repr=False)
    web_search: SequentialWebSearchCallback | None = field(repr=False)
    image_drafts: SequentialImageDraftCustody | None = field(repr=False)


def _compose_sequential_native_tool_callbacks(
    *,
    prepared: _SequentialPreparedExecution,
    metadata: Mapping[str, Any],
    transactions: RollbackVerifyingTransactionManager,
    events: ConversationEventStore,
    relations: RelationStore,
    branes: BraneRegistryService,
    lifecycle: SequentialAgentMoveLifecycleOwner,
    output_workspace: AgentSessionOperationWorkspace | None,
) -> _SequentialNativeToolCallbacks:
    ledger = SequentialAgentModelFactLedgerAdapter(
        transactions=transactions,
        events=events,
        relation_writer=branes,
        relation_store=relations,
    )
    image_drafts = (
        None
        if prepared.image_generation is None
        else SequentialImageDraftCustody(
            output_workspace=output_workspace,
            workspace_required=True,
        )
    )
    image = None
    if prepared.image_generation is not None:
        image = SequentialImageGenerationCallback(
            identity=_identity(
                prepared,
                metadata,
                role=SequentialMoveRole.IMAGE_GENERATION,
            ),
            session=prepared.currentness,
            ledger=ledger,
            lifecycle=lifecycle,
            custody=SequentialNativeToolEffectCustody(
                app_home=prepared.app_home,
                plugin_source_roots=prepared.plugin_source_roots,
                mounted_runtime=prepared.mounted_runtime,
                prepared=prepared.image_generation,
                vault=prepared.model.vault,
                image_drafts=image_drafts,
            ),
        )
    web = None
    if prepared.web_search is not None:
        web = SequentialWebSearchCallback(
            identity=_identity(
                prepared,
                metadata,
                role=SequentialMoveRole.WEB_SEARCH,
            ),
            session=prepared.currentness,
            ledger=ledger,
            lifecycle=lifecycle,
            custody=SequentialNativeToolEffectCustody(
                app_home=prepared.app_home,
                plugin_source_roots=prepared.plugin_source_roots,
                mounted_runtime=prepared.mounted_runtime,
                prepared=prepared.web_search,
                vault=prepared.model.vault,
                image_drafts=None,
            ),
        )
    return _SequentialNativeToolCallbacks(
        image_generation=image,
        web_search=web,
        image_drafts=image_drafts,
    )


def _identity(
    prepared: _SequentialPreparedExecution,
    metadata: Mapping[str, Any],
    *,
    role: SequentialMoveRole,
) -> SequentialNativeToolCallbackIdentity:
    claim = prepared.session
    binding = claim.binding.payload
    return SequentialNativeToolCallbackIdentity(
        invocation_id=metadata["invocation_id"],
        job_id=claim.job.id,
        run_id=claim.run.id,
        agent_provider_id=binding["agent_provider_id"],
        agent_provider_plugin_id=binding["agent_provider_plugin_id"],
        binding_digest=claim.binding.digest,
        authority_scope_schema_id=claim.authority_scope.payload["schema_id"],
        authority_scope_digest=claim.authority_scope.digest,
        delegation_id=claim.delegation.delegation_id,
        delegation_scope_digest=claim.delegation.delegation_scope_digest,
        delegation_revision_at_admission=claim.delegation.revision,
        worker_generation_id=prepared.worker.worker_generation_id,
        execution_profile=binding["execution_profile"],
        command_origin=metadata["initiator"]["command_origin"],
        role=role,
    )


__all__: tuple[str, ...] = ()
