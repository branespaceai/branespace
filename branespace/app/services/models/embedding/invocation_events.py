from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.governance.capabilities.invocations.dtos import (
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.operational_failures.fallback import capture_bound_invocation
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_QUERY_PURPOSE,
    MODEL_EMBED_REQUEST_SCHEMA_ID,
    MODEL_EMBED_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
    ModelMultimodalProjectionAuthorityScope,
)
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_AUTHORITY_DENIED_REASON,
    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    MODEL_EMBEDDING_EVENT_SOURCE,
    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
    MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
    MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MODEL_EMBEDDING_RESPONSE_CONTRACT_INVALID_REASON,
    MODEL_EMBEDDING_RESPONSE_ERROR_TYPE,
    MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_EMBEDDING_RESPONSE_VALID_REASON,
    MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
    model_embedding_started_payload,
    model_embedding_terminal_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.events import CanonicalEventAppend
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .binding_evidence import ModelEmbeddingOperationBindingContext
from .bound_storage import embedding_storage_binding
from .bound_types import _BOUND_EMBEDDING_UNAVAILABLE_REASON, _PresealedModelEmbeddingChild
from .multimodal_binding import MultimodalEmbeddingTargetBinding

__all__ = (
    "MODEL_EMBEDDING_AUTHORITY_DENIED_REASON",
    "MODEL_EMBEDDING_PROVIDER_ERROR_TYPE",
    "MODEL_EMBEDDING_PROVIDER_FAILED_REASON",
    "MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON",
    "MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON",
    "MODEL_EMBEDDING_RESPONSE_CONTRACT_INVALID_REASON",
    "MODEL_EMBEDDING_RESPONSE_ERROR_TYPE",
    "MODEL_EMBEDDING_RESPONSE_VALID_REASON",
    "ModelEmbeddingInvocationEventContext",
    "record_model_embedding_started_event",
    "record_model_embedding_terminal_event",
)

_TERMINAL_EVENT_TYPES = {
    "completed": MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    "failed": MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    "response_invalid": MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
}


@dataclass(frozen=True, repr=False)
class ModelEmbeddingInvocationEventContext:
    invocation_id: str
    command_name: str
    command_origin: str
    caller_plugin_id: str
    capability_name: str
    selected_provider_id: str
    selected_provider_plugin_id: str
    selected_model_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    binding_schema_id: str
    binding_digest: str
    vector_space_schema_id: str
    vector_space_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str


def capture_operational_failure(
    prepared: PreparedCapabilityProviderInvocation, purpose: str, *, storage_session=None
) -> Callable[[str, str | None], None]:
    """Query/document preprocessing and exact vector-space bindings recover separately."""
    try:
        if purpose not in (MODEL_EMBED_QUERY_PURPOSE, MODEL_EMBED_DOCUMENT_PURPOSE):
            return capture_bound_invocation(prepared, storage_session=storage_session)
        # The sealed binding includes contract, authority, vector-space, caller
        # manifest and provider manifest/runtime identities; it contains no input.
        metadata = (
            (
                "model.embed.request.multimodal.v1"
                if prepared.operation_binding_context.contract_id == "model.embed.multimodal.v1"
                else MODEL_EMBED_REQUEST_SCHEMA_ID
            ),
            purpose,
            prepared.operation_binding_context.digest,
        )
        digest = hashlib.sha256(json.dumps(metadata, separators=(",", ":")).encode()).hexdigest()
    except Exception:
        return capture_bound_invocation(prepared, storage_session=storage_session)
    return capture_bound_invocation(
        prepared,
        storage_session=storage_session,
        operation_scope_digest=f"sha256:{digest}",
        resolvable_diagnostics=frozenset(
            {
                "response_invalid",
                "authentication_failed",
                "resource_unavailable",
                "rate_or_quota_limited",
                "provider_unavailable",
                "timeout",
                "transport_failed",
            }
        ),
    )


def record_model_embedding_started_event(
    *,
    app_home: Path,
    context: ModelEmbeddingInvocationEventContext,
    runtime_snapshot: PluginRuntimeLoadingResult,
    storage_session=None,
    transaction_scope=None,
) -> Event:
    multimodal = context.contract_id == "model.embed.multimodal.v1"
    payload = _multimodal_payload(context) if multimodal else _started_payload(context)
    return _append_and_confirm_event(
        app_home=app_home,
        event_type=(
            "kernel.model.embedding.multimodal.started"
            if multimodal
            else MODEL_EMBEDDING_STARTED_EVENT_TYPE
        ),
        actor_id=context.caller_plugin_id,
        payload=payload,
        readback_error="model-embedding started fact readback is uncertain.",
        runtime_snapshot=runtime_snapshot,
        storage_session=storage_session,
        transaction_scope=transaction_scope,
    )


def record_model_embedding_terminal_event(
    *,
    app_home: Path,
    context: ModelEmbeddingInvocationEventContext,
    terminal_state: str,
    terminal_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
    runtime_snapshot: PluginRuntimeLoadingResult,
    storage_session=None,
    transaction_scope=None,
) -> Event:
    multimodal = context.contract_id == "model.embed.multimodal.v1"
    payload_factory = _multimodal_payload if multimodal else _terminal_payload
    payload = payload_factory(
        context=context,
        terminal_state=terminal_state,
        terminal_reason=terminal_reason,
        provider_error_type=provider_error_type,
        provider_error_reason=provider_error_reason,
        response_error=response_error,
    )
    return _append_and_confirm_event(
        app_home=app_home,
        event_type=(
            f"kernel.model.embedding.multimodal.{terminal_state}"
            if multimodal
            else _TERMINAL_EVENT_TYPES[terminal_state]
        ),
        actor_id=context.caller_plugin_id,
        payload=payload,
        readback_error="model-embedding terminal fact readback is uncertain.",
        runtime_snapshot=runtime_snapshot,
        storage_session=storage_session,
        transaction_scope=transaction_scope,
    )


def _append_and_confirm_event(
    *,
    app_home: Path,
    event_type: str,
    actor_id: str,
    payload,
    readback_error: str,
    runtime_snapshot: PluginRuntimeLoadingResult,
    storage_session=None,
    transaction_scope=None,
) -> Event:
    provider, history = embedding_storage_binding(app_home, runtime_snapshot)
    command = CanonicalEventAppend(
        history, event_type, actor_id, MODEL_EMBEDDING_EVENT_SOURCE, payload
    )
    try:
        if storage_session is None:
            if transaction_scope is not None:
                raise ValueError("Embedding transaction requires its session.")
            event = provider.append_canonical_event(command)
        else:
            storage_session.require_observed_history(history)
            storage_session.require_participants(transaction_scope)
            event = storage_session.events.append_in_current_transaction(
                scope=transaction_scope,
                event_type=command.event_type,
                actor_id=command.actor_id,
                source=command.source,
                payload=command.payload,
            )
        if type(event) is not Event or (
            event.event_type,
            event.actor_id,
            event.source,
            event.payload,
        ) != (command.event_type, command.actor_id, command.source, command.payload):
            raise TransactionOutcomeUnknownError(
                "Embedding event command returned no exact result."
            )
        return event
    except TransactionOutcomeUnknownError as error:
        raise TransactionOutcomeUnknownError(readback_error) from error


def _started_payload(context: ModelEmbeddingInvocationEventContext):
    return model_embedding_started_payload(
        invocation_id=context.invocation_id,
        command_name=context.command_name,
        command_origin=context.command_origin,
        caller_plugin_id=context.caller_plugin_id,
        capability_name=context.capability_name,
        selected_provider_id=context.selected_provider_id,
        selected_provider_plugin_id=context.selected_provider_plugin_id,
        selected_model_id=context.selected_model_id,
        request_schema_id=MODEL_EMBED_REQUEST_SCHEMA_ID,
        response_schema_id=MODEL_EMBED_RESPONSE_SCHEMA_ID,
        provider_class=context.provider_class,
        data_egress_class=context.data_egress_class,
        connection_type_id=context.connection_type_id,
        contract_steward_plugin_id=context.contract_steward_plugin_id,
        contract_id=context.contract_id,
        contract_digest=context.contract_digest,
        activated_manifest_digest=context.activated_manifest_digest,
        runtime_artifact_revision=context.runtime_artifact_revision,
        binding_schema_id=context.binding_schema_id,
        binding_digest=context.binding_digest,
        vector_space_schema_id=context.vector_space_schema_id,
        vector_space_digest=context.vector_space_digest,
        authority_scope_schema_id=context.authority_scope_schema_id,
        authority_scope_digest=context.authority_scope_digest,
        payload_persisted=False,
        response_data_persisted=False,
    )


def _terminal_payload(
    *,
    context: ModelEmbeddingInvocationEventContext,
    terminal_state: str,
    terminal_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
):
    return model_embedding_terminal_payload(
        invocation_id=context.invocation_id,
        caller_plugin_id=context.caller_plugin_id,
        capability_name=context.capability_name,
        selected_provider_id=context.selected_provider_id,
        selected_provider_plugin_id=context.selected_provider_plugin_id,
        selected_model_id=context.selected_model_id,
        request_schema_id=MODEL_EMBED_REQUEST_SCHEMA_ID,
        response_schema_id=MODEL_EMBED_RESPONSE_SCHEMA_ID,
        provider_class=context.provider_class,
        data_egress_class=context.data_egress_class,
        connection_type_id=context.connection_type_id,
        contract_steward_plugin_id=context.contract_steward_plugin_id,
        contract_id=context.contract_id,
        contract_digest=context.contract_digest,
        activated_manifest_digest=context.activated_manifest_digest,
        runtime_artifact_revision=context.runtime_artifact_revision,
        binding_schema_id=context.binding_schema_id,
        binding_digest=context.binding_digest,
        vector_space_schema_id=context.vector_space_schema_id,
        vector_space_digest=context.vector_space_digest,
        authority_scope_schema_id=context.authority_scope_schema_id,
        authority_scope_digest=context.authority_scope_digest,
        terminal_state=terminal_state,
        terminal_reason=terminal_reason,
        provider_error_type=provider_error_type,
        provider_error_reason=provider_error_reason,
        response_error=response_error,
        usage_summary={},
        provider_trace_summary={},
        payload_persisted=False,
        response_data_persisted=False,
    )


def _multimodal_payload(context, **terminal):
    from branespace.kernel.domain.models.model_embedding_invocations import (
        model_multimodal_projection_fact_payload,
    )
    from branespace.kernel.domain.models.model_embedding_multimodal import (
        MODEL_EMBED_MULTIMODAL_REQUEST_SCHEMA_ID,
        MODEL_EMBED_MULTIMODAL_RESPONSE_SCHEMA_ID,
    )

    values = asdict(context)
    if terminal:
        values.pop("command_name")
        values.pop("command_origin")
        values.update(terminal, usage_summary={}, provider_trace_summary={})
    values.update(
        request_schema_id=MODEL_EMBED_MULTIMODAL_REQUEST_SCHEMA_ID,
        response_schema_id=MODEL_EMBED_MULTIMODAL_RESPONSE_SCHEMA_ID,
        payload_persisted=False,
        response_data_persisted=False,
    )
    return model_multimodal_projection_fact_payload(terminal=bool(terminal), **values)


def _event_context(
    *,
    request_envelope: CapabilityInvocationRequestEnvelope | None,
    child: _PresealedModelEmbeddingChild,
) -> ModelEmbeddingInvocationEventContext:
    if type(request_envelope) is not CapabilityInvocationRequestEnvelope:
        raise ValueError(_BOUND_EMBEDDING_UNAVAILABLE_REASON)
    return _event_context_from_binding(
        request_envelope=request_envelope, binding=child.binding, scope=child.authority_scope
    )


def _event_context_from_binding(
    *,
    request_envelope: CapabilityInvocationRequestEnvelope,
    binding: ModelEmbeddingOperationBindingContext | MultimodalEmbeddingTargetBinding,
    scope: ModelEmbeddingAuthorityScope | ModelMultimodalProjectionAuthorityScope,
) -> ModelEmbeddingInvocationEventContext:
    return ModelEmbeddingInvocationEventContext(
        invocation_id=request_envelope.invocation_id,
        command_name=request_envelope.command_name,
        command_origin=request_envelope.command_origin,
        caller_plugin_id=request_envelope.caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        selected_provider_id=binding.provider_id,
        selected_provider_plugin_id=binding.provider_plugin_id,
        selected_model_id=binding.model_id,
        provider_class=binding.provider_class,
        data_egress_class=binding.data_egress_class,
        connection_type_id=binding.connection_type_id,
        contract_steward_plugin_id=binding.contract_steward_plugin_id,
        contract_id=binding.contract_id,
        contract_digest=binding.contract_digest,
        activated_manifest_digest=binding.provider_activated_manifest_digest,
        runtime_artifact_revision=binding.provider_runtime_artifact_revision,
        binding_schema_id=binding.schema_id,
        binding_digest=binding.digest,
        vector_space_schema_id=binding.vector_space.payload["schema_id"],
        vector_space_digest=binding.vector_space_digest,
        authority_scope_schema_id=scope.schema_id,
        authority_scope_digest=scope.digest,
    )
