from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.operational_failures.fallback import capture_bound_invocation
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON as RESPONSE_INVALID_REASON,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_default,
    provider_failure_code_or_none,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID,
    MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID,
    selected_model_id,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_REQUEST_SCHEMA_ID,
    MODEL_INFER_TOOLS_REQUEST_SCHEMA_ID,
    MODEL_INFER_TOOLS_RESPONSE_SCHEMA_ID,
    MODEL_INFER_UNIFIED_TOOLS_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_CONTEXT_PREPARATION_FAILED_REASON,
    MODEL_DELEGATION_PROVENANCE_FAILED_REASON,
    MODEL_GENERIC_RESPONSE_INVALID_REASON,
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RECORD_FAILED_REASON,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_PROVIDER_ERROR_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
    MODEL_RESPONSE_CONTRACT_INVALID_REASON,
    MODEL_RESPONSE_ERROR_TYPE,
    MODEL_RESPONSE_VALID_REASON,
    MODEL_RESULT_MAX_OUTPUT_TOKENS_REASON,
    MODEL_RESULT_PROVIDER_STOPPED_REASON,
    MODEL_RESULT_REFUSED_REASON,
    model_invocation_started_payload,
    model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.substrate.events import CanonicalEventAppend, EventAppender
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)

_TERMINAL_EVENT_TYPES = {
    "completed": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    "failed": MODEL_INVOCATION_FAILED_EVENT_TYPE,
    "response_invalid": MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
}
_TERMINAL_REASONS = frozenset(
    {
        MODEL_CONTEXT_PREPARATION_FAILED_REASON,
        MODEL_INVOCATION_RECORD_FAILED_REASON,
        MODEL_RESPONSE_VALID_REASON,
        MODEL_RESULT_MAX_OUTPUT_TOKENS_REASON,
        MODEL_RESULT_PROVIDER_STOPPED_REASON,
        MODEL_RESULT_REFUSED_REASON,
        MODEL_PROVIDER_FAILED_REASON,
        MODEL_RESPONSE_CONTRACT_INVALID_REASON,
        MODEL_GENERIC_RESPONSE_INVALID_REASON,
        MODEL_DELEGATION_PROVENANCE_FAILED_REASON,
    }
)
_GENERIC_RESPONSE_INVALID_EXACT_REASONS = frozenset(
    (
        RESPONSE_INVALID_REASON,
        "data must be a JSON object.",
    )
)
_GENERIC_RESPONSE_INVALID_REASON_PREFIXES = ("data must be JSON-compatible:",)


@dataclass(frozen=True)
class ModelInvocationEventContext:
    invocation_id: str
    command_name: str
    command_origin: str
    caller_plugin_id: str
    capability_name: str
    selected_provider_id: str
    selected_provider_plugin_id: str
    selected_model_id: str
    request_schema_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None
    authority_scope_schema_id: str
    authority_scope_digest: str


@dataclass(frozen=True)
class ModelInvocationTerminalMetadata:
    terminal_state: str
    terminal_reason: str
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None


def _request_contains_artifact(payload: object) -> bool:
    if not isinstance(payload, Mapping):
        return False
    blocks = payload.get("input")
    if not isinstance(blocks, Sequence) or isinstance(blocks, str | bytes | bytearray):
        return False
    return any(isinstance(block, Mapping) and block.get("type") == "artifact" for block in blocks)


def capture_operational_failure(
    prepared: PreparedCapabilityProviderInvocation,
    context: ModelInvocationEventContext | None,
    *,
    storage_session=None,
) -> Callable[[str, str | None], None]:
    """A validated response proves only this admitted model profile is usable."""
    try:
        if context is None:
            return capture_bound_invocation(prepared, storage_session=storage_session)
        binding = prepared.operation_binding_context
        participants = {context.caller_plugin_id} | {
            item.provider_plugin_id for item in binding.bindings
        }
        activations = tuple(
            sorted(
                (item.plugin_id, item.manifest_digest, item.runtime_artifact_revision)
                for item in prepared.runtime_loading_result.activated_manifest_digests
                if item.plugin_id in participants
            )
        )
        if len(activations) != len(participants):
            return capture_bound_invocation(prepared, storage_session=storage_session)
        metadata = (
            context.request_schema_id,
            context.authority_scope_schema_id,
            context.authority_scope_digest,
            binding.binding_digest,
            activations,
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


def model_invocation_context_from_prepared(
    prepared: PreparedCapabilityProviderInvocation,
) -> ModelInvocationEventContext | None:
    preparation = prepared.preparation
    if getattr(preparation, "preparation_state", None) != "ready":
        return None
    app_home = getattr(preparation, "app_home", None)
    if app_home is None:
        return None
    request_envelope = prepared.request_envelope
    if not isinstance(request_envelope, CapabilityInvocationRequestEnvelope):
        return None
    if request_envelope.selected_capability_name != MODEL_INFER_CAPABILITY_NAME:
        return None

    model_id = selected_model_id(request_envelope.payload)
    if model_id is None:
        return None

    authority = _selected_model_inference_authority(
        runtime_loading_result=_runtime_loading_result_from_prepared(prepared),
        selected_provider_id=request_envelope.selected_provider_id,
        selected_provider_plugin_id=request_envelope.selected_provider_plugin_id,
    )
    if authority is None:
        return None

    try:
        scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=request_envelope.selected_provider_id,
            provider_plugin_id=request_envelope.selected_provider_plugin_id,
            provider_class=authority.provider_class,
            model_id=model_id,
            data_egress_class=authority.data_egress_class,
            connection_type_id=authority.connection_type_id,
        )
    except ModelInferenceAuthorityValidationError:
        return None

    return ModelInvocationEventContext(
        invocation_id=request_envelope.invocation_id,
        command_name=request_envelope.command_name,
        command_origin=request_envelope.command_origin,
        caller_plugin_id=request_envelope.caller_plugin_id,
        capability_name=request_envelope.selected_capability_name,
        selected_provider_id=request_envelope.selected_provider_id,
        selected_provider_plugin_id=request_envelope.selected_provider_plugin_id,
        selected_model_id=model_id,
        request_schema_id=(
            MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
            if _request_contains_artifact(request_envelope.payload)
            else MODEL_INFER_REQUEST_SCHEMA_ID
        ),
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
        authority_scope_schema_id=scope.schema_id,
        authority_scope_digest=scope.digest,
    )


@contextmanager
def _model_fact_transaction(runtime):
    """Release a bound model's facts only after its selected writer closes."""
    from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate

    publication = runtime._publication_metadata
    committed = False
    try:
        with (
            plugin_runtime_callback_gate(),
            publication.storage_provider.phase_session(
                expected_history=publication.history
            ) as owner,
        ):
            with owner.admitted_transaction() as (session, scope, _):
                yield session, scope
            committed = True
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is None or cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("model fact cleanup is unconfirmed.")
    except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
        raise
    except Exception as exc:
        if committed:
            raise TransactionOutcomeUnknownError("model fact cleanup is unconfirmed.") from exc
        raise


def record_model_invocation_started_event(
    *,
    app_home: Path,
    context: ModelInvocationEventContext,
    runtime_snapshot: PluginRuntimeLoadingResult,
) -> Event:
    return _record_model_event(
        app_home=app_home,
        runtime_snapshot=runtime_snapshot,
        event_type=MODEL_INVOCATION_STARTED_EVENT_TYPE,
        actor_id=context.caller_plugin_id,
        payload=_started_event_payload(context),
        readback_error="model-inference started fact readback is uncertain.",
    )


def record_model_invocation_started_event_in_current_transaction(
    *,
    events: EventAppender,
    context: ModelInvocationEventContext,
    scope=None,
) -> Event:
    return _append_model_event(
        events=events,
        scope=scope,
        event_type=MODEL_INVOCATION_STARTED_EVENT_TYPE,
        actor_id=context.caller_plugin_id,
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=_started_event_payload(context),
    )


def _started_event_payload(context):
    payload = model_invocation_started_payload(
        invocation_id=context.invocation_id,
        command_name=context.command_name,
        command_origin=context.command_origin,
        caller_plugin_id=context.caller_plugin_id,
        capability_name=context.capability_name,
        selected_provider_id=context.selected_provider_id,
        selected_provider_plugin_id=context.selected_provider_plugin_id,
        selected_model_id=context.selected_model_id,
        request_schema_id=context.request_schema_id,
        response_schema_id=_response_schema_id(context.request_schema_id),
        provider_class=context.provider_class,
        data_egress_class=context.data_egress_class,
        connection_type_id=context.connection_type_id,
        authority_scope_schema_id=context.authority_scope_schema_id,
        authority_scope_digest=context.authority_scope_digest,
        payload_persisted=False,
        response_data_persisted=False,
    )
    return payload


def record_model_invocation_terminal_event(
    *,
    app_home: Path,
    context: ModelInvocationEventContext,
    terminal_state: str,
    terminal_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
    runtime_snapshot: PluginRuntimeLoadingResult,
) -> Event:
    payload = _terminal_event_payload(
        context=context,
        terminal_state=terminal_state,
        terminal_reason=terminal_reason,
        provider_error_type=provider_error_type,
        provider_error_reason=provider_error_reason,
        response_error=response_error,
    )
    return _record_model_event(
        app_home=app_home,
        runtime_snapshot=runtime_snapshot,
        event_type=_TERMINAL_EVENT_TYPES[terminal_state],
        actor_id=context.caller_plugin_id,
        payload=payload,
        readback_error="model-inference terminal fact readback is uncertain.",
    )


def _record_model_event(
    *,
    app_home,
    runtime_snapshot,
    event_type,
    actor_id,
    payload,
    readback_error,
    source=MODEL_INVOCATION_EVENT_SOURCE,
    wait_for_locks=True,
):
    if not isinstance(runtime_snapshot, PluginRuntimeLoadingResult):
        raise ValueError("Model invocation runtime is unavailable.")
    publication = runtime_snapshot._publication_metadata
    if (
        publication is None
        or publication.home != resolve_home(app_home)
        or type(publication.history) is not CoreHistoryAdmission
    ):
        raise ValueError("Model invocation storage identity is unavailable.")
    command = CanonicalEventAppend(publication.history, event_type, actor_id, source, payload)
    try:
        event = publication.storage_provider.append_canonical_event(
            command, wait_for_locks=wait_for_locks
        )
        if type(event) is not Event or (
            event.event_type,
            event.actor_id,
            event.source,
            event.payload,
        ) != (command.event_type, command.actor_id, command.source, command.payload):
            raise TransactionOutcomeUnknownError("Model event command returned no exact result.")
        return event
    except TransactionOutcomeUnknownError as error:
        raise TransactionOutcomeUnknownError(readback_error) from error


def record_bound_inference_trace(prepared, result):
    """Record an authorized child's optional trace in its captured Core history."""
    from branespace.app.services.governance.capabilities.invocation_traces.commands import (
        trace_payload_from_result,
    )
    from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
        CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
        CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    )

    if result.capability_name != MODEL_INFER_CAPABILITY_NAME or result.request_envelope is None:
        raise ValueError("Bound inference trace authority is unavailable.")
    return _record_model_event(
        app_home=result.app_home,
        runtime_snapshot=prepared.runtime_loading_result,
        wait_for_locks=False,
        event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        actor_id=result.caller_plugin_id,
        source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
        payload=trace_payload_from_result(result),
        readback_error="model-inference trace readback is uncertain.",
    )


def _append_model_event(*, events, scope, **fields):
    if scope is None:
        return events.append(**fields)
    return events.append_in_current_transaction(scope=scope, **fields)


def record_model_invocation_terminal_event_in_current_transaction(
    *,
    events: EventAppender,
    context: ModelInvocationEventContext,
    terminal_state: str,
    terminal_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
    scope=None,
) -> Event:
    fields = model_terminal_fields(
        context=context,
        terminal_state=terminal_state,
        terminal_reason=terminal_reason,
        provider_error_type=provider_error_type,
        provider_error_reason=provider_error_reason,
        response_error=response_error,
    )
    return _append_model_event(events=events, scope=scope, **fields)


def model_terminal_fields(*, context, terminal_state, **metadata):
    return dict(
        event_type=_TERMINAL_EVENT_TYPES[terminal_state],
        actor_id=context.caller_plugin_id,
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=_terminal_event_payload(context=context, terminal_state=terminal_state, **metadata),
    )


def _terminal_event_payload(
    *,
    context,
    terminal_state,
    terminal_reason,
    provider_error_type,
    provider_error_reason,
    response_error,
):
    _validate_terminal_metadata(
        terminal_reason=terminal_reason,
        provider_error_type=provider_error_type,
        provider_error_reason=provider_error_reason,
        response_error=response_error,
    )
    payload = model_invocation_terminal_payload(
        invocation_id=context.invocation_id,
        caller_plugin_id=context.caller_plugin_id,
        capability_name=context.capability_name,
        selected_provider_id=context.selected_provider_id,
        selected_provider_plugin_id=context.selected_provider_plugin_id,
        selected_model_id=context.selected_model_id,
        request_schema_id=context.request_schema_id,
        response_schema_id=_response_schema_id(context.request_schema_id),
        provider_class=context.provider_class,
        data_egress_class=context.data_egress_class,
        connection_type_id=context.connection_type_id,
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
    return payload


def _response_schema_id(request_schema_id: str) -> str:
    if request_schema_id == MODEL_INFER_CONTEXTUAL_TOOLS_V4_REQUEST_SCHEMA_ID:
        return MODEL_INFER_UNIFIED_TOOLS_RESPONSE_SCHEMA_ID
    if request_schema_id == MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID:
        return MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID
    if request_schema_id in (
        MODEL_INFER_TOOLS_REQUEST_SCHEMA_ID,
        MODEL_INFER_CONTEXTUAL_TOOLS_REQUEST_SCHEMA_ID,
        MODEL_INFER_CONTEXTUAL_TOOLS_V2_REQUEST_SCHEMA_ID,
        MODEL_INFER_CONTEXTUAL_TOOLS_V3_REQUEST_SCHEMA_ID,
    ):
        return MODEL_INFER_TOOLS_RESPONSE_SCHEMA_ID
    return MODEL_INFER_RESPONSE_SCHEMA_ID


def _validate_terminal_metadata(
    *,
    terminal_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
) -> None:
    if terminal_reason not in _TERMINAL_REASONS:
        raise ValueError("terminal_reason is not an accepted model invocation code.")
    if provider_error_type not in (None, MODEL_PROVIDER_ERROR_TYPE):
        raise ValueError("provider_error_type is not an accepted model invocation code.")
    if (
        provider_error_reason is not None
        and provider_failure_code_or_none(provider_error_reason) is None
    ):
        raise ValueError("provider_error_reason is not an accepted model invocation code.")
    if response_error not in (None, MODEL_RESPONSE_ERROR_TYPE):
        raise ValueError("response_error is not an accepted model invocation code.")


def record_terminal_event_best_effort(
    *,
    app_home: Path,
    context: ModelInvocationEventContext,
    result: CapabilityProviderInvocationResult,
    terminal_reason: str | None = None,
    runtime_snapshot: PluginRuntimeLoadingResult,
) -> Event | None:
    metadata = terminal_metadata_from_result(result, terminal_reason=terminal_reason)
    try:
        return record_model_invocation_terminal_event(
            runtime_snapshot=runtime_snapshot,
            app_home=app_home,
            context=context,
            terminal_state=metadata.terminal_state,
            terminal_reason=metadata.terminal_reason,
            provider_error_type=metadata.provider_error_type,
            provider_error_reason=metadata.provider_error_reason,
            response_error=metadata.response_error,
        )
    except Exception:
        return None


def terminal_metadata_from_result(
    result: CapabilityProviderInvocationResult,
    *,
    terminal_reason: str | None = None,
) -> ModelInvocationTerminalMetadata:
    return ModelInvocationTerminalMetadata(
        terminal_state=terminal_state_from_result(result),
        terminal_reason=terminal_reason or _terminal_reason_from_result(result),
        provider_error_type=_provider_error_type_from_result(result),
        provider_error_reason=_provider_error_reason_from_result(result),
        response_error=_response_error_from_result(result),
    )


def terminal_state_from_result(result: CapabilityProviderInvocationResult) -> str:
    if result.invocation_state == "succeeded":
        return "completed"
    if result.invocation_state == "response_invalid":
        return "response_invalid"
    return "failed"


def _selected_model_inference_authority(
    *,
    runtime_loading_result: PluginRuntimeLoadingResult | None,
    selected_provider_id: str,
    selected_provider_plugin_id: str,
) -> ModelInferenceProviderAuthorityDescriptor | None:
    if runtime_loading_result is None:
        return None
    for authority in runtime_loading_result.model_inference_authorities:
        if (
            authority.provider_id == selected_provider_id
            and authority.provider_plugin_id == selected_provider_plugin_id
        ):
            return authority
    return None


def _runtime_loading_result_from_prepared(
    prepared: PreparedCapabilityProviderInvocation,
) -> PluginRuntimeLoadingResult | None:
    runtime = prepared.runtime_loading_result
    if isinstance(runtime, PluginRuntimeLoadingResult):
        return runtime
    preflight = getattr(prepared.preparation, "preflight", None)
    runtime = getattr(preflight, "runtime_loading_result", None)
    return runtime if isinstance(runtime, PluginRuntimeLoadingResult) else None


def _terminal_reason_from_result(result: CapabilityProviderInvocationResult) -> str:
    if result.invocation_state == "succeeded":
        return MODEL_RESPONSE_VALID_REASON
    if result.invocation_state == "response_invalid":
        if _is_generic_response_invalid_reason(result.invocation_reason):
            return MODEL_GENERIC_RESPONSE_INVALID_REASON
        return MODEL_RESPONSE_CONTRACT_INVALID_REASON
    return MODEL_PROVIDER_FAILED_REASON


def _is_generic_response_invalid_reason(reason: str) -> bool:
    if reason in _GENERIC_RESPONSE_INVALID_EXACT_REASONS:
        return True
    return reason.startswith(_GENERIC_RESPONSE_INVALID_REASON_PREFIXES)


def _provider_error_type_from_result(result: CapabilityProviderInvocationResult) -> str | None:
    if terminal_state_from_result(result) != "failed":
        return None
    return MODEL_PROVIDER_ERROR_TYPE


def _provider_error_reason_from_result(result: CapabilityProviderInvocationResult) -> str | None:
    if terminal_state_from_result(result) != "failed":
        return None
    return provider_failure_code_or_default(result.provider_error_reason)


def _response_error_from_result(result: CapabilityProviderInvocationResult) -> str | None:
    if terminal_state_from_result(result) != "response_invalid":
        return None
    return MODEL_RESPONSE_ERROR_TYPE
