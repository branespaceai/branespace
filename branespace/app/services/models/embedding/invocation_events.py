from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_REQUEST_SCHEMA_ID,
    MODEL_EMBED_RESPONSE_SCHEMA_ID,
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
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError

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


def record_model_embedding_started_event(
    *,
    app_home: Path,
    context: ModelEmbeddingInvocationEventContext,
) -> Event:
    payload = _started_payload(context)
    return _append_and_confirm_event(
        app_home=app_home,
        event_type=MODEL_EMBEDDING_STARTED_EVENT_TYPE,
        actor_id=context.caller_plugin_id,
        payload=payload,
        readback_error="model-embedding started fact readback is uncertain.",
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
) -> Event:
    payload = _terminal_payload(
        context=context,
        terminal_state=terminal_state,
        terminal_reason=terminal_reason,
        provider_error_type=provider_error_type,
        provider_error_reason=provider_error_reason,
        response_error=response_error,
    )
    return _append_and_confirm_event(
        app_home=app_home,
        event_type=_TERMINAL_EVENT_TYPES[terminal_state],
        actor_id=context.caller_plugin_id,
        payload=payload,
        readback_error="model-embedding terminal fact readback is uncertain.",
    )


def _append_and_confirm_event(
    *,
    app_home: Path,
    event_type: str,
    actor_id: str,
    payload,
    readback_error: str,
) -> Event:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        events = SQLiteEventStore(connection)
        transactions = SQLiteUnitOfWork(connection)
        with transactions.transaction() as scope:
            transactions.require_active(scope)
            written = events.append(
                event_type=event_type,
                actor_id=actor_id,
                source=MODEL_EMBEDDING_EVENT_SOURCE,
                payload=payload,
            )
        try:
            readback = events.get_event(written.id)
        except Exception as exc:
            raise TransactionOutcomeUnknownError(readback_error) from exc
        if readback != written:
            raise TransactionOutcomeUnknownError(readback_error)
        return readback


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
