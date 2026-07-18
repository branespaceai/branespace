from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.services.capability_invocation_envelopes import (
    prepare_capability_invocation_envelope,
)
from branespace.app.services.capability_invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
    decide_capability_invocation_command,
    generic_capability_invocation_unsupported_reason,
)
from branespace.app.services.plugin_runtime import (
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    ProviderHandlerReference,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.runtime_connection_context import ProviderInvocationContext
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.agent_runs import AGENT_RUN_CAPABILITY_NAME
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE as PROVIDER_FAILED_ERROR_TYPE,
)
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON as PROVIDER_FAILED_REASON,
)
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON as RESPONSE_INVALID_REASON,
)
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_SUCCEEDED_REASON as PROVIDER_SUCCEEDED_REASON,
)
from branespace.kernel.domain.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
    CapabilityInvocationValidationError,
)
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_BINDING_SCHEMA_ID,
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_INVOKE_COMMAND_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    ModelEmbeddingRequest,
)
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    ModelInferenceRequest,
    selected_model_id,
)
from branespace.kernel.domain.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.ports.secrets import SecretVault

from .dtos import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
)

HANDLER_MISSING_AT_INVOCATION_REASON = (
    "selected provider handler was not available at invocation time."
)
REVALIDATION_DRIFT_REASON = "prepared invocation no longer matches current capability admission."


def invoke_capability_provider(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
) -> CapabilityProviderInvocationResult:
    if generic_capability_invocation_unsupported_reason(capability_name) is not None:
        return generic_capability_denied_invocation_result(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            command_origin=command_origin,
            requested_provider_id=provider_id,
        )

    prepared = prepare_capability_provider_invocation(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
    )
    return invoke_prepared_capability_provider(prepared)


def prepare_capability_provider_invocation(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
) -> PreparedCapabilityProviderInvocation:
    if capability_name == AGENT_RUN_CAPABILITY_NAME:
        return _prepare_untyped_capability_provider_invocation(
            home=home,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            command_origin=command_origin,
            payload=payload,
            provider_id=provider_id,
            plugin_source_roots=plugin_source_roots,
            vault=vault,
            runtime_loading_result=runtime_loading_result,
        )

    if capability_name == MODEL_INFER_CAPABILITY_NAME:
        from branespace.app.services.model_inference import (
            prepare_model_inference_provider_invocation,
        )

        return prepare_model_inference_provider_invocation(
            home=home,
            caller_plugin_id=caller_plugin_id,
            command_origin=command_origin,
            payload=payload,
            provider_id=provider_id,
            plugin_source_roots=plugin_source_roots,
            vault=vault,
            runtime_loading_result=runtime_loading_result,
        )

    return _prepare_untyped_capability_provider_invocation(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
    )


def _prepare_untyped_capability_provider_invocation(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
) -> PreparedCapabilityProviderInvocation:
    source_roots = tuple(plugin_source_roots)
    preparation = prepare_capability_invocation_envelope(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=source_roots,
        runtime_loading_result=runtime_loading_result,
    )
    mounted_runtime = runtime_loading_result
    if mounted_runtime is None and preparation.preflight is not None:
        mounted_runtime = getattr(preparation.preflight, "runtime_loading_result", None)
    return PreparedCapabilityProviderInvocation(
        preparation=preparation,
        request_envelope=preparation.request_envelope,
        response_envelope=None,
        plugin_source_roots=source_roots,
        vault=vault,
        runtime_loading_result=mounted_runtime,
    )


def invoke_prepared_capability_provider(
    prepared: PreparedCapabilityProviderInvocation,
) -> CapabilityProviderInvocationResult:
    unsupported_capability_name = prepared_unsupported_capability_name(prepared)
    if unsupported_capability_name is not None:
        preparation = prepared.preparation
        return generic_capability_denied_invocation_result(
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=unsupported_capability_name,
            command_origin=preparation.command_origin,
            requested_provider_id=preparation.requested_provider_id,
            preparation=preparation,
        )

    capability_name = prepared_capability_name(prepared)

    if capability_name == MODEL_INFER_CAPABILITY_NAME:
        from branespace.app.services.model_inference import (
            invoke_prepared_model_inference_provider,
        )

        return invoke_prepared_model_inference_provider(prepared)

    return _invoke_untyped_prepared_capability_provider(prepared)


def generic_agent_run_denied_invocation_result(
    *,
    caller_plugin_id: str,
    command_origin: str,
    requested_provider_id: str | None,
    preparation: Any | None = None,
) -> CapabilityProviderInvocationResult:
    return generic_capability_denied_invocation_result(
        caller_plugin_id=caller_plugin_id,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        command_origin=command_origin,
        requested_provider_id=requested_provider_id,
        preparation=preparation,
    )


def generic_model_embedding_denied_invocation_result(
    *,
    caller_plugin_id: str,
    command_origin: str,
    requested_provider_id: str | None,
    preparation: Any | None = None,
) -> CapabilityProviderInvocationResult:
    return generic_capability_denied_invocation_result(
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        command_origin=command_origin,
        requested_provider_id=requested_provider_id,
        preparation=preparation,
    )


def generic_capability_denied_invocation_result(
    *,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    requested_provider_id: str | None,
    preparation: Any | None = None,
) -> CapabilityProviderInvocationResult:
    decision = decide_capability_invocation_command(command_origin=command_origin)
    unsupported_reason = generic_capability_invocation_unsupported_reason(capability_name)
    if unsupported_reason is None:
        raise ValueError("capability is not excluded from generic invocation.")
    reason = unsupported_reason if decision.allowed else decision.reason
    return CapabilityProviderInvocationResult(
        app_home=None,
        command_name=CAPABILITY_INVOCATION_COMMAND,
        command_origin=decision.origin,
        command_allowed=False,
        command_reason=reason,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        requested_provider_id=requested_provider_id,
        invocation_state="command_denied",
        invocation_reason=reason,
        preparation=preparation,
        request_envelope=None,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def _invoke_untyped_prepared_capability_provider(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    revalidate: bool = True,
    bound_model_inference_invoker: Callable[[Any], Any] | None = None,
    pre_handler_check: Callable[[], str | None] | None = None,
) -> CapabilityProviderInvocationResult:
    preparation = prepared.preparation
    unsupported_capability_name = prepared_unsupported_capability_name(prepared)
    if unsupported_capability_name is not None:
        return generic_capability_denied_invocation_result(
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=unsupported_capability_name,
            command_origin=preparation.command_origin,
            requested_provider_id=preparation.requested_provider_id,
            preparation=preparation,
        )
    if preparation.preparation_state != "ready":
        return result_from_preparation(preparation=preparation)

    request_envelope = prepared.request_envelope
    if not isinstance(request_envelope, CapabilityInvocationRequestEnvelope):
        return handler_missing_result(preparation=preparation)

    if revalidate:
        current_preparation = revalidate_prepared_invocation(
            prepared=prepared,
            request_envelope=request_envelope,
        )
        if current_preparation is not None:
            return result_from_preparation(preparation=current_preparation)

    runtime = prepared.runtime_loading_result
    if runtime is None:
        runtime = load_plugin_runtime_providers(
            home=preparation.app_home,
            plugin_source_roots=prepared.plugin_source_roots,
        )
    handler_ref = selected_provider_handler(
        runtime.provider_handlers,
        request_envelope=request_envelope,
    )
    if handler_ref is None:
        return handler_missing_result(preparation=preparation)

    if pre_handler_check is not None:
        try:
            pre_handler_failure = pre_handler_check()
        except Exception:
            pre_handler_failure = "unavailable"
        if pre_handler_failure is not None:
            authority_denied = pre_handler_failure == "authority_denied"
            return CapabilityProviderInvocationResult(
                app_home=preparation.app_home,
                command_name=preparation.command_name,
                command_origin=preparation.command_origin,
                command_allowed=preparation.command_allowed,
                command_reason=preparation.command_reason,
                caller_plugin_id=preparation.caller_plugin_id,
                capability_name=preparation.capability_name,
                requested_provider_id=preparation.requested_provider_id,
                invocation_state=("admission_denied" if authority_denied else "unavailable"),
                invocation_reason=(
                    "pre-handler authority revalidation denied."
                    if authority_denied
                    else "pre-handler revalidation unavailable."
                ),
                preparation=preparation,
                request_envelope=request_envelope,
                response_envelope=None,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

    return invoke_provider_handler(
        preparation=preparation,
        request_envelope=request_envelope,
        handler_ref=handler_ref,
        plugin_source_roots=prepared.plugin_source_roots,
        vault=prepared.vault,
        operation_binding_context=prepared.operation_binding_context,
        bound_model_inference_invoker=bound_model_inference_invoker,
    )


def prepared_capability_name(prepared: PreparedCapabilityProviderInvocation) -> str | None:
    request_envelope = prepared.request_envelope
    if isinstance(request_envelope, CapabilityInvocationRequestEnvelope):
        return request_envelope.selected_capability_name
    return getattr(prepared.preparation, "capability_name", None)


def prepared_unsupported_capability_name(
    prepared: PreparedCapabilityProviderInvocation,
) -> str | None:
    request_envelope = prepared.request_envelope
    candidates = [getattr(prepared.preparation, "capability_name", None)]
    if isinstance(request_envelope, CapabilityInvocationRequestEnvelope):
        candidates.extend(
            (
                request_envelope.capability_name,
                request_envelope.selected_capability_name,
            )
        )
    for candidate in candidates:
        if (
            isinstance(candidate, str)
            and generic_capability_invocation_unsupported_reason(candidate) is not None
        ):
            return candidate
    return None


def prepared_has_capability_name(
    prepared: PreparedCapabilityProviderInvocation,
    capability_name: str,
) -> bool:
    if getattr(prepared.preparation, "capability_name", None) == capability_name:
        return True
    request_envelope = prepared.request_envelope
    return isinstance(request_envelope, CapabilityInvocationRequestEnvelope) and (
        request_envelope.capability_name == capability_name
        or request_envelope.selected_capability_name == capability_name
    )


def revalidate_prepared_invocation(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    request_envelope: CapabilityInvocationRequestEnvelope,
) -> Any | None:
    current_preparation = prepare_capability_invocation_envelope(
        home=prepared.preparation.app_home,
        caller_plugin_id=request_envelope.caller_plugin_id,
        capability_name=request_envelope.capability_name,
        command_origin=request_envelope.command_origin,
        payload=request_envelope.payload,
        provider_id=request_envelope.selected_provider_id,
        plugin_source_roots=prepared.plugin_source_roots,
        runtime_loading_result=prepared.runtime_loading_result,
    )
    if current_preparation.preparation_state != "ready":
        return current_preparation
    current_request = current_preparation.request_envelope
    if not isinstance(current_request, CapabilityInvocationRequestEnvelope):
        return replace(
            current_preparation,
            preparation_state="handler_missing",
            preparation_reason=HANDLER_MISSING_AT_INVOCATION_REASON,
            request_envelope=None,
        )
    if (
        current_request.selected_provider_id != request_envelope.selected_provider_id
        or current_request.selected_provider_plugin_id
        != request_envelope.selected_provider_plugin_id
        or current_request.selected_capability_name != request_envelope.selected_capability_name
        or current_request.selected_risk_class != request_envelope.selected_risk_class
    ):
        return replace(
            current_preparation,
            preparation_state="not_routed",
            preparation_reason=REVALIDATION_DRIFT_REASON,
            request_envelope=None,
        )
    return None


def _invoke_typed_model_inference_provider(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    expected_command_origin: str,
    expected_authority_scope: ModelInferenceAuthorityScope,
) -> CapabilityProviderInvocationResult:
    """Invoke one exact primary-only inference provider through the membrane."""

    request_envelope = prepared.request_envelope
    preparation = prepared.preparation
    try:
        from branespace.app.services.model_inference.bindings import (
            MODEL_INFER_PRIMARY_PROVIDER_ROLE,
            ModelInferenceProviderBindingContext,
            ModelInferenceProviderBindingContextBinding,
            model_inference_binding_context_digest,
        )

        binding = prepared.operation_binding_context
        runtime = prepared.runtime_loading_result
        if type(request_envelope) is not CapabilityInvocationRequestEnvelope:
            raise ValueError
        if type(runtime) is not PluginRuntimeLoadingResult:
            raise ValueError
        if type(binding) is not ModelInferenceProviderBindingContext:
            raise ValueError
        if type(expected_authority_scope) is not ModelInferenceAuthorityScope:
            raise ValueError
        expected_authority_scope.__post_init__()
        typed_request = ModelInferenceRequest.from_payload(request_envelope.payload)
        primary = binding.primary
        scope = expected_authority_scope.payload
        if (
            type(expected_command_origin) is not str
            or expected_command_origin not in (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
            or request_envelope.command_name != CAPABILITY_INVOCATION_COMMAND
            or getattr(preparation, "command_name", None) != CAPABILITY_INVOCATION_COMMAND
            or request_envelope.command_origin != expected_command_origin
            or getattr(preparation, "command_origin", None) != expected_command_origin
            or getattr(preparation, "command_allowed", None) is not True
            or getattr(preparation, "preparation_state", None) != "ready"
            or getattr(preparation, "caller_plugin_id", None) != request_envelope.caller_plugin_id
            or getattr(preparation, "requested_provider_id", None)
            != request_envelope.requested_provider_id
            or request_envelope.capability_name != MODEL_INFER_CAPABILITY_NAME
            or request_envelope.selected_capability_name != MODEL_INFER_CAPABILITY_NAME
            or getattr(preparation, "capability_name", None) != MODEL_INFER_CAPABILITY_NAME
            or request_envelope.selected_risk_class != RiskClass.HIGH.value
            or type(primary) is not ModelInferenceProviderBindingContextBinding
            or primary.role != MODEL_INFER_PRIMARY_PROVIDER_ROLE
            or primary.provider_id != request_envelope.selected_provider_id
            or primary.provider_plugin_id != request_envelope.selected_provider_plugin_id
            or primary.capability_name != MODEL_INFER_CAPABILITY_NAME
            or primary.risk_class != RiskClass.HIGH.value
            or binding.downstream_required
            or binding.execution_profile is not None
            or binding.downstream is not None
            or binding.bindings != (primary,)
            or binding.binding_digest != model_inference_binding_context_digest(binding)
            or request_envelope.requested_provider_id != primary.provider_id
            or scope["provider"]["provider_id"] != primary.provider_id
            or scope["provider"]["provider_plugin_id"] != primary.provider_plugin_id
            or selected_model_id(typed_request.payload) != scope["model"]["model_id"]
            or runtime_admission_unavailable_reason(
                runtime,
                caller_plugin_id=request_envelope.caller_plugin_id,
            )
            is not None
        ):
            raise ValueError
        matching_authorities = tuple(
            authority
            for authority in runtime.model_inference_authorities
            if authority.provider_id == request_envelope.selected_provider_id
            and authority.provider_plugin_id == request_envelope.selected_provider_plugin_id
        )
        if (
            len(matching_authorities) != 1
            or type(matching_authorities[0]) is not ModelInferenceProviderAuthorityDescriptor
            or ModelInferenceAuthorityScope.from_parts(
                provider_id=primary.provider_id,
                provider_plugin_id=primary.provider_plugin_id,
                provider_class=matching_authorities[0].provider_class,
                model_id=scope["model"]["model_id"],
                data_egress_class=matching_authorities[0].data_egress_class,
                connection_type_id=matching_authorities[0].connection_type_id,
            )
            != expected_authority_scope
            or any(
                requirement.provider_id == primary.provider_id
                for requirement in runtime.model_inference_downstream_requirements
            )
        ):
            raise ValueError
        matching_handlers = tuple(
            handler_ref
            for handler_ref in runtime.provider_handlers
            if handler_ref.provider_id == request_envelope.selected_provider_id
            and handler_ref.provider_plugin_id == request_envelope.selected_provider_plugin_id
            and handler_ref.capability_name == MODEL_INFER_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1:
            raise ValueError
        handler_ref = matching_handlers[0]
        if type(handler_ref) is not ProviderHandlerReference:
            raise ValueError
    except AttributeError, KeyError, TypeError, ValueError:
        return _typed_model_inference_denied_result(prepared)

    return _invoke_provider_handler_membrane(
        preparation=preparation,
        request_envelope=request_envelope,
        handler_ref=handler_ref,
        plugin_source_roots=prepared.plugin_source_roots,
        vault=prepared.vault,
        operation_binding_context=binding,
        enforce_bound_connection_type=True,
        bound_connection_type_id=expected_authority_scope.payload["connection"][
            "connection_type_id"
        ],
        provider_exception_is_outcome_unknown=True,
    )


def _typed_model_inference_denied_result(
    prepared: PreparedCapabilityProviderInvocation,
) -> CapabilityProviderInvocationResult:
    preparation = prepared.preparation
    app_home = getattr(preparation, "app_home", None)
    command_name = getattr(preparation, "command_name", CAPABILITY_INVOCATION_COMMAND)
    command_origin = getattr(preparation, "command_origin", "invalid")
    caller_plugin_id = getattr(preparation, "caller_plugin_id", "invalid")
    requested_provider_id = getattr(preparation, "requested_provider_id", None)
    if not isinstance(app_home, Path):
        app_home = None
    if not isinstance(command_name, str) or not command_name:
        command_name = CAPABILITY_INVOCATION_COMMAND
    if not isinstance(command_origin, str) or not command_origin:
        command_origin = "invalid"
    if not isinstance(caller_plugin_id, str) or not caller_plugin_id:
        caller_plugin_id = "invalid"
    if not isinstance(requested_provider_id, str):
        requested_provider_id = None
    return CapabilityProviderInvocationResult(
        app_home=app_home,
        command_name=command_name,
        command_origin=command_origin,
        command_allowed=False,
        command_reason=REVALIDATION_DRIFT_REASON,
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        requested_provider_id=requested_provider_id,
        invocation_state="unavailable",
        invocation_reason=REVALIDATION_DRIFT_REASON,
        preparation=preparation,
        request_envelope=None,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def _invoke_typed_model_embedding_provider(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    expected_command_origin: str,
) -> CapabilityProviderInvocationResult:
    """Invoke one fully bound embedding provider through the shared membrane.

    ``expected_command_origin`` is host evidence, not command admission. Public
    callers must still pass their dedicated command policy, while private
    composition may preserve an already-admitted owning HTTP operation.
    """
    request_envelope = prepared.request_envelope
    preparation = prepared.preparation
    try:
        from branespace.app.services.model_embedding.bindings import (
            ModelEmbeddingOperationBindingContext,
        )

        binding = prepared.operation_binding_context
        runtime = prepared.runtime_loading_result
        if type(request_envelope) is not CapabilityInvocationRequestEnvelope:
            raise ValueError
        if type(runtime) is not PluginRuntimeLoadingResult:
            raise ValueError
        if type(binding) is not ModelEmbeddingOperationBindingContext:
            raise ValueError
        typed_request = ModelEmbeddingRequest.from_payload(request_envelope.payload)
        if (
            type(expected_command_origin) is not str
            or expected_command_origin not in (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
            or request_envelope.command_name != MODEL_EMBED_INVOKE_COMMAND_NAME
            or getattr(preparation, "command_name", None) != MODEL_EMBED_INVOKE_COMMAND_NAME
            or request_envelope.command_origin != expected_command_origin
            or getattr(preparation, "command_origin", None) != expected_command_origin
            or getattr(preparation, "command_allowed", None) is not True
            or getattr(preparation, "preparation_state", None) != "ready"
            or getattr(preparation, "caller_plugin_id", None) != request_envelope.caller_plugin_id
            or getattr(preparation, "requested_provider_id", None)
            != request_envelope.requested_provider_id
            or request_envelope.requested_provider_id != binding.provider_id
            or request_envelope.capability_name != MODEL_EMBED_CAPABILITY_NAME
            or request_envelope.selected_capability_name != MODEL_EMBED_CAPABILITY_NAME
            or getattr(preparation, "capability_name", None) != MODEL_EMBED_CAPABILITY_NAME
            or request_envelope.selected_risk_class != MODEL_EMBED_REQUIRED_RISK_CLASS.value
            or binding.schema_id != MODEL_EMBED_BINDING_SCHEMA_ID
            or binding.capability_name != MODEL_EMBED_CAPABILITY_NAME
            or binding.risk_class != MODEL_EMBED_REQUIRED_RISK_CLASS.value
            or binding.caller_plugin_id != request_envelope.caller_plugin_id
            or binding.provider_id != request_envelope.selected_provider_id
            or binding.provider_plugin_id != request_envelope.selected_provider_plugin_id
            or typed_request.requested_model_id != binding.model_id
            or runtime_admission_unavailable_reason(
                runtime,
                caller_plugin_id=request_envelope.caller_plugin_id,
            )
            is not None
        ):
            raise ValueError
        matching_handlers = tuple(
            handler_ref
            for handler_ref in runtime.provider_handlers
            if handler_ref.provider_id == request_envelope.selected_provider_id
            and handler_ref.provider_plugin_id == request_envelope.selected_provider_plugin_id
            and handler_ref.capability_name == MODEL_EMBED_CAPABILITY_NAME
        )
        if len(matching_handlers) != 1:
            raise ValueError
        handler_ref = matching_handlers[0]
        if (
            type(handler_ref) is not ProviderHandlerReference
            or handler_ref.accepts_context is not True
        ):
            raise ValueError
    except AttributeError, TypeError, ValueError:
        return _typed_model_embedding_denied_result(prepared)

    return _invoke_provider_handler_membrane(
        preparation=preparation,
        request_envelope=request_envelope,
        handler_ref=handler_ref,
        plugin_source_roots=prepared.plugin_source_roots,
        vault=prepared.vault,
        operation_binding_context=binding,
        enforce_bound_connection_type=True,
        bound_connection_type_id=binding.connection_type_id,
        provider_exception_is_outcome_unknown=True,
    )


def _typed_model_embedding_denied_result(
    prepared: PreparedCapabilityProviderInvocation,
) -> CapabilityProviderInvocationResult:
    preparation = prepared.preparation
    caller_plugin_id = getattr(preparation, "caller_plugin_id", "invalid")
    command_origin = getattr(preparation, "command_origin", "invalid")
    requested_provider_id = getattr(preparation, "requested_provider_id", None)
    if not isinstance(caller_plugin_id, str) or not caller_plugin_id:
        caller_plugin_id = "invalid"
    if not isinstance(command_origin, str) or not command_origin:
        command_origin = "invalid"
    if not isinstance(requested_provider_id, str):
        requested_provider_id = None
    return generic_model_embedding_denied_invocation_result(
        caller_plugin_id=caller_plugin_id,
        command_origin=command_origin,
        requested_provider_id=requested_provider_id,
        preparation=preparation,
    )


def invoke_provider_handler(
    *,
    preparation: Any,
    request_envelope: CapabilityInvocationRequestEnvelope,
    handler_ref: ProviderHandlerReference,
    plugin_source_roots: tuple[Path, ...],
    vault: SecretVault | None,
    operation_binding_context: Any | None = None,
    bound_model_inference_invoker: Callable[[Any], Any] | None = None,
    enforce_bound_connection_type: bool = False,
    bound_connection_type_id: str | None = None,
) -> CapabilityProviderInvocationResult:
    unsupported_capability_name = first_unsupported_capability_name(
        request_envelope.capability_name,
        request_envelope.selected_capability_name,
        getattr(handler_ref, "capability_name", None),
    )
    if unsupported_capability_name is not None:
        return generic_capability_denied_invocation_result(
            caller_plugin_id=request_envelope.caller_plugin_id,
            capability_name=unsupported_capability_name,
            command_origin=request_envelope.command_origin,
            requested_provider_id=request_envelope.requested_provider_id,
            preparation=preparation,
        )
    return _invoke_provider_handler_membrane(
        preparation=preparation,
        request_envelope=request_envelope,
        handler_ref=handler_ref,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        operation_binding_context=operation_binding_context,
        bound_model_inference_invoker=bound_model_inference_invoker,
        enforce_bound_connection_type=enforce_bound_connection_type,
        bound_connection_type_id=bound_connection_type_id,
    )


def first_unsupported_capability_name(*candidates: object) -> str | None:
    for candidate in candidates:
        if (
            isinstance(candidate, str)
            and generic_capability_invocation_unsupported_reason(candidate) is not None
        ):
            return candidate
    return None


def _invoke_provider_handler_membrane(
    *,
    preparation: Any,
    request_envelope: CapabilityInvocationRequestEnvelope,
    handler_ref: ProviderHandlerReference,
    plugin_source_roots: tuple[Path, ...],
    vault: SecretVault | None,
    operation_binding_context: Any | None = None,
    bound_model_inference_invoker: Callable[[Any], Any] | None = None,
    enforce_bound_connection_type: bool = False,
    bound_connection_type_id: str | None = None,
    provider_exception_is_outcome_unknown: bool = False,
) -> CapabilityProviderInvocationResult:
    revealed_secret_values: set[str] = set()

    def record_revealed_secret(raw_value: str) -> None:
        revealed_secret_values.add(raw_value)

    try:
        if handler_ref.accepts_context:
            context = ProviderInvocationContext(
                app_home=preparation.app_home,
                plugin_source_roots=plugin_source_roots,
                selected_provider_plugin_id=request_envelope.selected_provider_plugin_id,
                vault=vault if vault is not None else default_secret_vault_registry(),
                secret_value_recorder=record_revealed_secret,
                operation_binding_context=operation_binding_context,
                bound_model_inference_invoker=bound_model_inference_invoker,
                enforce_bound_connection_type=enforce_bound_connection_type,
                bound_connection_type_id=bound_connection_type_id,
            )
            try:
                provider_return = handler_ref.handler(request_envelope, context)
            finally:
                context._invalidate_operation_scope()
        else:
            provider_return = handler_ref.handler(request_envelope)
    except Exception:
        return CapabilityProviderInvocationResult(
            app_home=preparation.app_home,
            command_name=preparation.command_name,
            command_origin=preparation.command_origin,
            command_allowed=preparation.command_allowed,
            command_reason=preparation.command_reason,
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=preparation.capability_name,
            requested_provider_id=preparation.requested_provider_id,
            invocation_state=(
                "outcome_unknown" if provider_exception_is_outcome_unknown else "provider_failed"
            ),
            invocation_reason=PROVIDER_FAILED_REASON,
            preparation=preparation,
            request_envelope=request_envelope,
            response_envelope=None,
            provider_error_type=PROVIDER_FAILED_ERROR_TYPE,
            provider_error_reason=PROVIDER_FAILED_REASON,
            response_error=None,
        )

    if _is_escaped_provider_return(provider_return):
        with suppress(Exception):
            _close_escaped_provider_return(provider_return)
        provider_return = None

    return result_from_provider_return(
        preparation=preparation,
        request_envelope=request_envelope,
        provider_return=provider_return,
        revealed_secret_values=frozenset(revealed_secret_values),
    )


def _is_escaped_provider_return(provider_return: object) -> bool:
    return (
        inspect.isawaitable(provider_return)
        or inspect.isgenerator(provider_return)
        or inspect.isasyncgen(provider_return)
    )


def _close_escaped_provider_return(provider_return: object) -> None:
    if inspect.isasyncgen(provider_return):
        pending_close = provider_return.aclose()
        try:
            pending_close.send(None)
        except StopIteration:
            pass
        finally:
            close = getattr(pending_close, "close", None)
            if callable(close):
                close()
        return
    if inspect.iscoroutine(provider_return) or inspect.isgenerator(provider_return):
        provider_return.close()


def result_from_provider_return(
    *,
    preparation: Any,
    request_envelope: CapabilityInvocationRequestEnvelope,
    provider_return: Any,
    revealed_secret_values: frozenset[str] = frozenset(),
) -> CapabilityProviderInvocationResult:
    try:
        contains_revealed_secret = provider_payload_contains_revealed_secret(
            provider_return,
            revealed_secret_values=revealed_secret_values,
        )
    except Exception:
        return CapabilityProviderInvocationResult(
            app_home=preparation.app_home,
            command_name=preparation.command_name,
            command_origin=preparation.command_origin,
            command_allowed=preparation.command_allowed,
            command_reason=preparation.command_reason,
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=preparation.capability_name,
            requested_provider_id=preparation.requested_provider_id,
            invocation_state="response_invalid",
            invocation_reason=RESPONSE_INVALID_REASON,
            preparation=preparation,
            request_envelope=request_envelope,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=RESPONSE_INVALID_REASON,
        )

    if contains_revealed_secret:
        return CapabilityProviderInvocationResult(
            app_home=preparation.app_home,
            command_name=preparation.command_name,
            command_origin=preparation.command_origin,
            command_allowed=preparation.command_allowed,
            command_reason=preparation.command_reason,
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=preparation.capability_name,
            requested_provider_id=preparation.requested_provider_id,
            invocation_state="response_invalid",
            invocation_reason=RESPONSE_INVALID_REASON,
            preparation=preparation,
            request_envelope=request_envelope,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=RESPONSE_INVALID_REASON,
        )

    try:
        response_envelope = CapabilityInvocationResponseEnvelope(
            invocation_id=request_envelope.invocation_id,
            provider_id=request_envelope.selected_provider_id,
            provider_plugin_id=request_envelope.selected_provider_plugin_id,
            capability_name=request_envelope.selected_capability_name,
            data=provider_return,
        )
    except CapabilityInvocationValidationError:
        return CapabilityProviderInvocationResult(
            app_home=preparation.app_home,
            command_name=preparation.command_name,
            command_origin=preparation.command_origin,
            command_allowed=preparation.command_allowed,
            command_reason=preparation.command_reason,
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=preparation.capability_name,
            requested_provider_id=preparation.requested_provider_id,
            invocation_state="response_invalid",
            invocation_reason=RESPONSE_INVALID_REASON,
            preparation=preparation,
            request_envelope=request_envelope,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=RESPONSE_INVALID_REASON,
        )
    except Exception:
        return CapabilityProviderInvocationResult(
            app_home=preparation.app_home,
            command_name=preparation.command_name,
            command_origin=preparation.command_origin,
            command_allowed=preparation.command_allowed,
            command_reason=preparation.command_reason,
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=preparation.capability_name,
            requested_provider_id=preparation.requested_provider_id,
            invocation_state="response_invalid",
            invocation_reason=RESPONSE_INVALID_REASON,
            preparation=preparation,
            request_envelope=request_envelope,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=RESPONSE_INVALID_REASON,
        )

    return CapabilityProviderInvocationResult(
        app_home=preparation.app_home,
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        command_allowed=preparation.command_allowed,
        command_reason=preparation.command_reason,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
        invocation_state="succeeded",
        invocation_reason=PROVIDER_SUCCEEDED_REASON,
        preparation=preparation,
        request_envelope=request_envelope,
        response_envelope=response_envelope,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def provider_payload_contains_revealed_secret(
    value: Any,
    *,
    revealed_secret_values: frozenset[str],
) -> bool:
    if not revealed_secret_values:
        return False
    if isinstance(value, str):
        return any(secret_value in value for secret_value in revealed_secret_values)
    if isinstance(value, Mapping):
        return any(
            provider_payload_contains_revealed_secret(
                key,
                revealed_secret_values=revealed_secret_values,
            )
            or provider_payload_contains_revealed_secret(
                nested_value,
                revealed_secret_values=revealed_secret_values,
            )
            for key, nested_value in value.items()
        )
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return any(
            provider_payload_contains_revealed_secret(
                nested_value,
                revealed_secret_values=revealed_secret_values,
            )
            for nested_value in value
        )
    return False


def selected_provider_handler(
    provider_handlers: Iterable[ProviderHandlerReference],
    *,
    request_envelope: CapabilityInvocationRequestEnvelope,
) -> ProviderHandlerReference | None:
    for handler_ref in provider_handlers:
        if (
            handler_ref.provider_id == request_envelope.selected_provider_id
            and handler_ref.provider_plugin_id == request_envelope.selected_provider_plugin_id
            and handler_ref.capability_name == request_envelope.selected_capability_name
        ):
            return handler_ref
    return None


def result_from_preparation(*, preparation: Any) -> CapabilityProviderInvocationResult:
    return CapabilityProviderInvocationResult(
        app_home=preparation.app_home,
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        command_allowed=preparation.command_allowed,
        command_reason=preparation.command_reason,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
        invocation_state=preparation.preparation_state,
        invocation_reason=preparation.preparation_reason,
        preparation=preparation,
        request_envelope=preparation.request_envelope,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def handler_missing_result(*, preparation: Any) -> CapabilityProviderInvocationResult:
    return CapabilityProviderInvocationResult(
        app_home=preparation.app_home,
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        command_allowed=preparation.command_allowed,
        command_reason=preparation.command_reason,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
        invocation_state="handler_missing",
        invocation_reason=HANDLER_MISSING_AT_INVOCATION_REASON,
        preparation=preparation,
        request_envelope=preparation.request_envelope,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )
