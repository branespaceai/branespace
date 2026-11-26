from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
from branespace.app.services.governance.capabilities.admissions import inspect_capability_admission
from branespace.app.services.governance.capabilities.invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    trace_capability_provider_invocation_result,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_typed_model_embedding_provider,
    with_prepared_storage,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_INVOKE_COMMAND_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    ModelEmbeddingContractValidationError,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
    validate_model_embed_response_for_vector_space,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
    ModelEmbeddingAuthorityValidationError,
)
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_AUTHORITY_DENIED_REASON,
    MODEL_EMBEDDING_INVOCATION_RECORD_FAILED_REASON,
    MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
    MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
    MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MODEL_EMBEDDING_RESPONSE_CONTRACT_INVALID_REASON,
    MODEL_EMBEDDING_RESPONSE_ERROR_TYPE,
    MODEL_EMBEDDING_RESPONSE_VALID_REASON,
    MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
    MODEL_EMBEDDING_STARTED_OUTCOME_UNKNOWN_REASON,
    MODEL_EMBEDDING_TERMINAL_OUTCOME_UNKNOWN_REASON,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.commands import CommandPolicy

from . import invocation_events as embedding_invocation_events
from .bindings import (
    ModelEmbeddingOperationBindingContext,
    resolve_model_embedding_operation_binding,
)
from .bound_storage import embedding_storage_binding, read_exact_embedding_grant
from .dtos import ModelEmbeddingInvocationResult, ModelEmbeddingTracedInvocationResult
from .invocation_events import (
    ModelEmbeddingInvocationEventContext,
    record_model_embedding_started_event,
)

MODEL_EMBEDDING_INVOKE_COMMAND = MODEL_EMBED_INVOKE_COMMAND_NAME
MODEL_EMBEDDING_COMMAND_DENIED_REASON = "model embedding command is not allowed"
MODEL_EMBEDDING_UNAVAILABLE_REASON = "model embedding invocation is unavailable"
MODEL_EMBEDDING_NOT_ROUTED_REASON = "model embedding provider is not routed"
MODEL_EMBEDDING_ADMISSION_DENIED_REASON = "scoped model embedding authority grant required"
MODEL_EMBEDDING_HANDLER_MISSING_REASON = "model embedding provider handler is unavailable"
MODEL_EMBEDDING_RECORD_FAILED_REASON = MODEL_EMBEDDING_INVOCATION_RECORD_FAILED_REASON
MODEL_EMBEDDING_REVALIDATION_DENIED_REASON = "model embedding authority revalidation denied"

MODEL_EMBEDDING_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=MODEL_EMBEDDING_INVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)


class _ModelEmbeddingRevalidationState(StrEnum):
    READY = "ready"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class _ModelEmbeddingRevalidationResult:
    state: _ModelEmbeddingRevalidationState
    binding: ModelEmbeddingOperationBindingContext | None = None
    runtime: PluginRuntimeLoadingResult | None = None


def invoke_model_embedding_with_trace(
    *,
    home: Path | None,
    caller_plugin_id: str,
    command_origin: str,
    payload: Any,
    provider_id: str,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    storage_provider=None,
) -> ModelEmbeddingTracedInvocationResult:
    with ExitStack() as owners:
        result = _invoke_model_embedding(
            home=home,
            caller_plugin_id=caller_plugin_id,
            command_origin=command_origin,
            payload=payload,
            provider_id=provider_id,
            plugin_source_roots=plugin_source_roots,
            vault=vault,
            storage_provider=storage_provider,
            _runtime_owners=owners,
        )
        traced = trace_capability_provider_invocation_result(result)
        return ModelEmbeddingTracedInvocationResult(
            invocation_result=_public_invocation_result(traced.invocation_result),
            trace_state=traced.trace_state,
            trace_reason=traced.trace_reason,
            trace_event_id=traced.trace_event_id,
            trace_event_sequence=traced.trace_event_sequence,
        )


def invoke_model_embedding(
    *,
    home: Path | None,
    caller_plugin_id: str,
    command_origin: str,
    payload: Any,
    provider_id: str,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    storage_provider=None,
) -> ModelEmbeddingInvocationResult:
    with ExitStack() as owners:
        return _public_invocation_result(
            _invoke_model_embedding(
                home=home,
                caller_plugin_id=caller_plugin_id,
                command_origin=command_origin,
                payload=payload,
                provider_id=provider_id,
                plugin_source_roots=plugin_source_roots,
                vault=vault,
                storage_provider=storage_provider,
                _runtime_owners=owners,
            )
        )


def _public_invocation_result(
    result: CapabilityProviderInvocationResult,
) -> ModelEmbeddingInvocationResult:
    request = result.request_envelope
    selected_provider_id = getattr(request, "selected_provider_id", None)
    selected_provider_plugin_id = getattr(request, "selected_provider_plugin_id", None)
    request_payload = getattr(request, "payload", None)
    model_selector = request_payload.get("model") if isinstance(request_payload, Mapping) else None
    selected_model_id = (
        model_selector.get("requested_model_id") if isinstance(model_selector, Mapping) else None
    )
    vector_space_digest = None
    response_envelope = result.response_envelope
    if response_envelope is not None:
        try:
            response = ModelEmbeddingResponse.from_payload(response_envelope.data)
            vector_space_digest = response.vector_space.digest
        except AttributeError, ModelEmbeddingContractValidationError:
            response_envelope = None
    return ModelEmbeddingInvocationResult(
        app_home=result.app_home,
        command_name=result.command_name,
        command_origin=result.command_origin,
        command_allowed=result.command_allowed,
        command_reason=result.command_reason,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        requested_provider_id=result.requested_provider_id,
        selected_provider_id=(
            selected_provider_id if isinstance(selected_provider_id, str) else None
        ),
        selected_provider_plugin_id=(
            selected_provider_plugin_id if isinstance(selected_provider_plugin_id, str) else None
        ),
        selected_model_id=selected_model_id if isinstance(selected_model_id, str) else None,
        vector_space_digest=(vector_space_digest if isinstance(vector_space_digest, str) else None),
        invocation_state=result.invocation_state,
        invocation_reason=result.invocation_reason,
        response_envelope=response_envelope,
        provider_error_type=result.provider_error_type,
        provider_error_reason=result.provider_error_reason,
        response_error=result.response_error,
    )


def _invoke_model_embedding(
    *,
    home: Path | None,
    caller_plugin_id: str,
    command_origin: str,
    payload: Any,
    provider_id: str,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    storage_provider=None,
    _runtime_owners,
) -> CapabilityProviderInvocationResult:
    decision = _model_embedding_command_decision(command_origin)
    if decision is None or not decision.allowed:
        reason = MODEL_EMBEDDING_COMMAND_DENIED_REASON if decision is None else decision.reason
        return _invocation_result(
            app_home=None,
            command_origin=_safe_command_origin(command_origin),
            caller_plugin_id=caller_plugin_id,
            requested_provider_id=provider_id,
            invocation_state="command_denied",
            invocation_reason=reason,
        )

    source_roots = tuple(Path(root) for root in plugin_source_roots)

    if type(provider_id) is not str or not provider_id or provider_id != provider_id.strip():
        return _invocation_result(
            app_home=None,
            command_origin=decision.origin,
            caller_plugin_id=caller_plugin_id,
            requested_provider_id=None,
            invocation_state="not_routed",
            invocation_reason=MODEL_EMBEDDING_NOT_ROUTED_REASON,
        )

    # Only the model selector is inspected before authority. Input text, purpose,
    # metadata, and the rest of the request remain undisclosed and unvalidated.
    model_id = _shallow_selected_model_id(payload)
    if model_id is None:
        return _invocation_result(
            app_home=None,
            command_origin=decision.origin,
            caller_plugin_id=caller_plugin_id,
            requested_provider_id=provider_id,
            invocation_state="admission_denied",
            invocation_reason=MODEL_EMBEDDING_ADMISSION_DENIED_REASON,
        )

    admission = inspect_capability_admission(
        storage_provider=storage_provider,
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        provider_id=provider_id,
        plugin_source_roots=source_roots,
    )
    result = None
    _runtime_owners.enter_context(
        runtime_result_scope(
            admission.runtime_loading_result,
            owned=True,
            preserve_result=lambda: isinstance(result, CapabilityProviderInvocationResult),
        )
    )
    result = _invoke_admitted_model_embedding(
        admission=admission,
        decision=decision,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        payload=payload,
        model_id=model_id,
        source_roots=source_roots,
        vault=vault,
    )
    return result


def _invoke_admitted_model_embedding(
    *,
    admission,
    decision,
    caller_plugin_id,
    provider_id,
    payload,
    model_id,
    source_roots,
    vault,
):
    early_state = _admission_failure_state(admission)
    if early_state is not None:
        return _invocation_result(
            app_home=admission.app_home,
            command_origin=decision.origin,
            caller_plugin_id=caller_plugin_id,
            requested_provider_id=provider_id,
            invocation_state=early_state,
            invocation_reason=_admission_failure_reason(early_state),
        )

    runtime = getattr(admission, "runtime_loading_result", None)
    selected_provider_id = admission.selected_provider_id
    try:
        if not isinstance(runtime, PluginRuntimeLoadingResult) or selected_provider_id is None:
            raise ValueError
        storage_provider, _history = embedding_storage_binding(admission.app_home, runtime)
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        return _invocation_result(
            app_home=admission.app_home,
            command_origin=decision.origin,
            caller_plugin_id=caller_plugin_id,
            requested_provider_id=provider_id,
            invocation_state="unavailable",
            invocation_reason=MODEL_EMBEDDING_UNAVAILABLE_REASON,
        )

    try:
        binding = resolve_model_embedding_operation_binding(
            storage_provider=storage_provider,
            home=admission.app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=runtime,
            caller_plugin_id=caller_plugin_id,
            provider_id=selected_provider_id,
            model_id=model_id,
        )
        scope = _authority_scope_from_binding(binding)
    except OSError, RuntimeError, TypeError, ValueError:
        return _invocation_result(
            app_home=admission.app_home,
            command_origin=decision.origin,
            caller_plugin_id=caller_plugin_id,
            requested_provider_id=provider_id,
            invocation_state="admission_denied",
            invocation_reason=MODEL_EMBEDDING_ADMISSION_DENIED_REASON,
        )

    grant_state = _exact_embedding_grant_state(
        runtime_snapshot=runtime,
        app_home=admission.app_home,
        caller_plugin_id=caller_plugin_id,
        scope=scope,
    )
    if grant_state != "matched":
        return _invocation_result(
            app_home=admission.app_home,
            command_origin=decision.origin,
            caller_plugin_id=caller_plugin_id,
            requested_provider_id=provider_id,
            invocation_state=("admission_denied" if grant_state == "missing" else "unavailable"),
            invocation_reason=(
                MODEL_EMBEDDING_ADMISSION_DENIED_REASON
                if grant_state == "missing"
                else MODEL_EMBEDDING_UNAVAILABLE_REASON
            ),
        )

    try:
        request = ModelEmbeddingRequest.from_payload(payload)
    except ModelEmbeddingContractValidationError as exc:
        return _invocation_result(
            app_home=admission.app_home,
            command_origin=decision.origin,
            caller_plugin_id=caller_plugin_id,
            requested_provider_id=provider_id,
            invocation_state="payload_invalid",
            invocation_reason=str(exc),
        )
    if request.requested_model_id != binding.model_id:
        return _invocation_result(
            app_home=admission.app_home,
            command_origin=decision.origin,
            caller_plugin_id=caller_plugin_id,
            requested_provider_id=provider_id,
            invocation_state="admission_denied",
            invocation_reason=MODEL_EMBEDDING_ADMISSION_DENIED_REASON,
        )

    request_envelope = CapabilityInvocationRequestEnvelope(
        invocation_id=str(uuid4()),
        command_name=MODEL_EMBEDDING_INVOKE_COMMAND,
        command_origin=decision.origin,
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        requested_provider_id=provider_id,
        selected_provider_id=binding.provider_id,
        selected_provider_plugin_id=binding.provider_plugin_id,
        selected_capability_name=MODEL_EMBED_CAPABILITY_NAME,
        selected_risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS.value,
        payload=request.payload,
    )
    preparation = CapabilityInvocationEnvelopePreparationResult(
        app_home=admission.app_home,
        command_name=MODEL_EMBEDDING_INVOKE_COMMAND,
        command_origin=decision.origin,
        command_allowed=True,
        command_reason=decision.reason,
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        requested_provider_id=provider_id,
        preparation_state="ready",
        preparation_reason="scoped model embedding authority grant matched",
        payload_error=None,
        preflight=admission,
        request_envelope=request_envelope,
    )
    prepared = PreparedCapabilityProviderInvocation(
        preparation=preparation,
        request_envelope=request_envelope,
        response_envelope=None,
        plugin_source_roots=source_roots,
        vault=vault,
        operation_binding_context=binding,
        runtime_loading_result=runtime,
        _storage_provider=storage_provider,
        _native_stats_repository=runtime._publication_metadata.native_stats_repository,
    )
    event_context = _event_context(
        request_envelope=request_envelope,
        binding=binding,
        scope=scope,
    )

    try:
        record_model_embedding_started_event(
            runtime_snapshot=runtime,
            app_home=admission.app_home,
            context=event_context,
        )
    except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
        return _result_from_prepared(
            prepared,
            state="outcome_unknown",
            reason=MODEL_EMBEDDING_STARTED_OUTCOME_UNKNOWN_REASON,
        )
    except Exception:
        return _result_from_prepared(
            prepared,
            state="unavailable",
            reason=MODEL_EMBEDDING_RECORD_FAILED_REASON,
        )

    current = _revalidate_before_provider(
        prepared=prepared,
        original_binding=binding,
        original_scope=scope,
    )
    if current.state is not _ModelEmbeddingRevalidationState.READY:
        authority_denied = current.state is _ModelEmbeddingRevalidationState.DENIED
        revalidation_failure = _result_from_prepared(
            prepared,
            state="admission_denied" if authority_denied else "unavailable",
            reason=(
                MODEL_EMBEDDING_REVALIDATION_DENIED_REASON
                if authority_denied
                else MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON
            ),
        )
        return _record_terminal_or_outcome_unknown(
            prepared=prepared,
            result=revalidation_failure,
            context=event_context,
            terminal_state="failed",
            terminal_reason=(
                MODEL_EMBEDDING_AUTHORITY_DENIED_REASON
                if authority_denied
                else MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON
            ),
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

    current_binding = current.binding
    current_runtime = current.runtime
    if (
        type(current_binding) is not ModelEmbeddingOperationBindingContext
        or type(current_runtime) is not PluginRuntimeLoadingResult
    ):
        return _record_terminal_or_outcome_unknown(
            prepared=prepared,
            result=_result_from_prepared(
                prepared,
                state="unavailable",
                reason=MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
            ),
            context=event_context,
            terminal_state="failed",
            terminal_reason=MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )
    report_failure = embedding_invocation_events.capture_operational_failure(
        prepared, request.purpose
    )
    try:
        provider_result = _execute_model_embedding_provider(
            prepared=replace(
                prepared,
                operation_binding_context=current_binding,
                runtime_loading_result=current_runtime,
            ),
            expected_command_origin=decision.origin,
        )
    except Exception:
        provider_result = _result_from_prepared(
            prepared,
            state="outcome_unknown",
            reason=MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            provider_error_type=MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
            provider_error_reason=MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
        )

    provider_result = _validate_provider_result(
        result=provider_result,
        request=request,
        binding=current_binding,
    )
    terminal = _terminal_metadata(provider_result)
    result = _record_terminal_or_outcome_unknown(
        prepared=prepared,
        result=provider_result,
        context=event_context,
        **terminal,
    )
    report_failure(
        "outcome_unknown"
        if result.provider_error_reason == MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON
        else result.invocation_state,
        result.provider_error_reason,
    )
    return result


def _execute_model_embedding_provider(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    expected_command_origin: str,
) -> CapabilityProviderInvocationResult:
    return _invoke_typed_model_embedding_provider(
        prepared,
        expected_command_origin=expected_command_origin,
    )


def _revalidate_before_provider(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    original_binding: ModelEmbeddingOperationBindingContext,
    original_scope: ModelEmbeddingAuthorityScope,
) -> _ModelEmbeddingRevalidationResult:
    request_envelope = prepared.request_envelope
    app_home = prepared.preparation.app_home
    if not isinstance(request_envelope, CapabilityInvocationRequestEnvelope):
        return _ModelEmbeddingRevalidationResult(_ModelEmbeddingRevalidationState.UNAVAILABLE)
    try:
        runtime = load_plugin_runtime_providers(
            storage_provider=prepared._storage_provider,
            native_stats_repository=prepared._native_stats_repository,
            home=app_home,
            plugin_source_roots=prepared.plugin_source_roots,
        )
        if (
            runtime_admission_unavailable_reason(
                runtime,
                caller_plugin_id=request_envelope.caller_plugin_id,
            )
            is not None
        ):
            return _ModelEmbeddingRevalidationResult(_ModelEmbeddingRevalidationState.UNAVAILABLE)
        current_binding = resolve_model_embedding_operation_binding(
            storage_provider=prepared._storage_provider,
            home=app_home,
            plugin_source_roots=prepared.plugin_source_roots,
            runtime_snapshot=runtime,
            caller_plugin_id=request_envelope.caller_plugin_id,
            provider_id=request_envelope.selected_provider_id,
            model_id=original_binding.model_id,
        )
        current_scope = _authority_scope_from_binding(current_binding)
    except OSError, RuntimeError, TypeError, ValueError:
        return _ModelEmbeddingRevalidationResult(_ModelEmbeddingRevalidationState.UNAVAILABLE)
    if current_binding != original_binding or current_scope != original_scope:
        return _ModelEmbeddingRevalidationResult(_ModelEmbeddingRevalidationState.DENIED)
    grant_state = _exact_embedding_grant_state(
        runtime_snapshot=runtime,
        app_home=app_home,
        caller_plugin_id=request_envelope.caller_plugin_id,
        scope=current_scope,
    )
    if grant_state == "unavailable":
        return _ModelEmbeddingRevalidationResult(_ModelEmbeddingRevalidationState.UNAVAILABLE)
    if grant_state != "matched":
        return _ModelEmbeddingRevalidationResult(_ModelEmbeddingRevalidationState.DENIED)
    return _ModelEmbeddingRevalidationResult(
        _ModelEmbeddingRevalidationState.READY,
        binding=current_binding,
        runtime=runtime,
    )


def _validate_provider_result(
    *,
    result: CapabilityProviderInvocationResult,
    request: ModelEmbeddingRequest,
    binding: ModelEmbeddingOperationBindingContext,
) -> CapabilityProviderInvocationResult:
    if result.invocation_state == "outcome_unknown":
        return replace(
            result,
            invocation_state="provider_failed",
            invocation_reason=MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            response_envelope=None,
            provider_error_type=MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
            provider_error_reason=MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            response_error=None,
        )
    if result.invocation_state != "succeeded" or result.response_envelope is None:
        return replace(result, response_envelope=None)
    try:
        response = ModelEmbeddingResponse.from_payload(result.response_envelope.data)
        validate_model_embed_response_for_vector_space(
            request,
            response,
            binding.vector_space,
        )
    except ModelEmbeddingContractValidationError:
        return replace(
            result,
            invocation_state="response_invalid",
            invocation_reason=MODEL_EMBEDDING_RESPONSE_CONTRACT_INVALID_REASON,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=MODEL_EMBEDDING_RESPONSE_ERROR_TYPE,
        )
    return result


def _terminal_metadata(result: CapabilityProviderInvocationResult) -> dict[str, str | None]:
    if result.invocation_state == "succeeded":
        return {
            "terminal_state": "completed",
            "terminal_reason": MODEL_EMBEDDING_RESPONSE_VALID_REASON,
            "provider_error_type": None,
            "provider_error_reason": None,
            "response_error": None,
        }
    if (
        result.provider_error_reason == MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON
        or result.invocation_reason == MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON
    ):
        return {
            "terminal_state": "failed",
            "terminal_reason": MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            "provider_error_type": MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
            "provider_error_reason": MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            "response_error": None,
        }
    if result.invocation_state == "response_invalid":
        return {
            "terminal_state": "response_invalid",
            "terminal_reason": MODEL_EMBEDDING_RESPONSE_CONTRACT_INVALID_REASON,
            "provider_error_type": None,
            "provider_error_reason": None,
            "response_error": MODEL_EMBEDDING_RESPONSE_ERROR_TYPE,
        }
    return {
        "terminal_state": "failed",
        "terminal_reason": MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
        "provider_error_type": MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
        "provider_error_reason": MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
        "response_error": None,
    }


def _record_terminal_or_outcome_unknown(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    result: CapabilityProviderInvocationResult,
    context: ModelEmbeddingInvocationEventContext,
    terminal_state: str,
    terminal_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
) -> CapabilityProviderInvocationResult:
    result = with_prepared_storage(prepared, result)
    if result.app_home is None:
        return replace(
            result,
            invocation_state="outcome_unknown",
            invocation_reason=MODEL_EMBEDDING_TERMINAL_OUTCOME_UNKNOWN_REASON,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )
    try:
        embedding_invocation_events.record_model_embedding_terminal_event(
            runtime_snapshot=prepared.runtime_loading_result,
            app_home=result.app_home,
            context=context,
            terminal_state=terminal_state,
            terminal_reason=terminal_reason,
            provider_error_type=provider_error_type,
            provider_error_reason=provider_error_reason,
            response_error=response_error,
        )
    except Exception:
        return replace(
            result,
            invocation_state="outcome_unknown",
            invocation_reason=MODEL_EMBEDDING_TERMINAL_OUTCOME_UNKNOWN_REASON,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )
    return result


def _authority_scope_from_binding(
    binding: ModelEmbeddingOperationBindingContext,
) -> ModelEmbeddingAuthorityScope:
    try:
        return ModelEmbeddingAuthorityScope.from_parts(
            provider_id=binding.provider_id,
            provider_plugin_id=binding.provider_plugin_id,
            provider_class=binding.provider_class,
            model_id=binding.model_id,
            vector_space_digest=binding.vector_space_digest,
            data_egress_class=binding.data_egress_class,
            connection_type_id=binding.connection_type_id,
        )
    except ModelEmbeddingAuthorityValidationError:
        raise


def _exact_embedding_grant_state(
    *,
    app_home: Path,
    caller_plugin_id: str,
    scope: ModelEmbeddingAuthorityScope,
    runtime_snapshot: PluginRuntimeLoadingResult,
) -> str:
    try:
        record = read_exact_embedding_grant(
            app_home=app_home,
            caller_plugin_id=caller_plugin_id,
            scope=scope,
            runtime_snapshot=runtime_snapshot,
        )
    except Exception:
        return "unavailable"
    if record is None or (
        type(record) is ScopedPermissionGrantRecord
        and record.status is ScopedPermissionGrantStatus.REVOKED
    ):
        return "missing"
    if (
        type(record) is not ScopedPermissionGrantRecord
        or record.caller_plugin_id != caller_plugin_id
        or record.capability_name != MODEL_EMBED_CAPABILITY_NAME
        or record.risk_class is not MODEL_EMBED_REQUIRED_RISK_CLASS
        or record.authority_scope_schema_id != scope.schema_id
        or record.authority_scope_digest != scope.digest
        or record.authority_scope != scope.payload
        or record.status is not ScopedPermissionGrantStatus.ACTIVE
    ):
        return "unavailable"
    return "matched"


def _event_context(
    *,
    request_envelope: CapabilityInvocationRequestEnvelope,
    binding: ModelEmbeddingOperationBindingContext,
    scope: ModelEmbeddingAuthorityScope,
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


def _admission_failure_state(admission: Any) -> str | None:
    if not getattr(admission, "admission_available", False):
        return "unavailable"
    if getattr(admission, "route_state", None) != "selected":
        return "not_routed"
    if not getattr(admission, "caller_active", False):
        return "admission_denied"
    if not getattr(admission, "caller_declares_capability", False):
        return "admission_denied"
    if getattr(admission, "selected_capability_name", None) != MODEL_EMBED_CAPABILITY_NAME:
        return "not_routed"
    if getattr(admission, "selected_risk_class", None) != MODEL_EMBED_REQUIRED_RISK_CLASS.value:
        return "admission_denied"
    if getattr(admission, "selected_provider_handler_registered", None) is not True:
        return "handler_missing"
    if getattr(admission, "selected_provider_handler_accepts_context", None) is not True:
        return "handler_missing"
    return None


def _admission_failure_reason(state: str) -> str:
    if state == "not_routed":
        return MODEL_EMBEDDING_NOT_ROUTED_REASON
    if state == "handler_missing":
        return MODEL_EMBEDDING_HANDLER_MISSING_REASON
    if state == "admission_denied":
        return MODEL_EMBEDDING_ADMISSION_DENIED_REASON
    return MODEL_EMBEDDING_UNAVAILABLE_REASON


def _shallow_selected_model_id(payload: Any) -> str | None:
    if not isinstance(payload, Mapping):
        return None
    model = payload.get("model")
    if not isinstance(model, Mapping):
        return None
    model_id = model.get("requested_model_id")
    if not isinstance(model_id, str) or not model_id or model_id != model_id.strip():
        return None
    if any(0xD800 <= ord(character) <= 0xDFFF for character in model_id):
        return None
    return model_id


def _model_embedding_command_decision(command_origin: Any) -> Any | None:
    try:
        request = CommandRequest(
            command_name=MODEL_EMBEDDING_INVOKE_COMMAND,
            origin=command_origin,
        )
    except CommandValidationError:
        return None
    return MODEL_EMBEDDING_COMMAND_POLICY.decide(request)


def _safe_command_origin(command_origin: Any) -> str:
    if (
        isinstance(command_origin, str)
        and command_origin
        and command_origin == command_origin.strip()
    ):
        return command_origin
    return "invalid"


def _result_from_prepared(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    state: str,
    reason: str,
    provider_error_type: str | None = None,
    provider_error_reason: str | None = None,
    response_error: str | None = None,
) -> CapabilityProviderInvocationResult:
    preparation = prepared.preparation
    return with_prepared_storage(
        prepared,
        CapabilityProviderInvocationResult(
            app_home=preparation.app_home,
            command_name=preparation.command_name,
            command_origin=preparation.command_origin,
            command_allowed=preparation.command_allowed,
            command_reason=preparation.command_reason,
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            requested_provider_id=preparation.requested_provider_id,
            invocation_state=state,
            invocation_reason=reason,
            preparation=preparation,
            request_envelope=prepared.request_envelope,
            response_envelope=None,
            provider_error_type=provider_error_type,
            provider_error_reason=provider_error_reason,
            response_error=response_error,
        ),
    )


def _invocation_result(
    *,
    app_home: Path | None,
    command_origin: str,
    caller_plugin_id: str,
    requested_provider_id: str | None,
    invocation_state: str,
    invocation_reason: str,
) -> CapabilityProviderInvocationResult:
    return CapabilityProviderInvocationResult(
        app_home=app_home,
        command_name=MODEL_EMBEDDING_INVOKE_COMMAND,
        command_origin=command_origin,
        command_allowed=invocation_state != "command_denied",
        command_reason=(
            invocation_reason if invocation_state == "command_denied" else "command origin allowed"
        ),
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        requested_provider_id=requested_provider_id,
        invocation_state=invocation_state,
        invocation_reason=invocation_reason,
        preparation=None,
        request_envelope=None,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )
