from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.services.capability_invocation_envelopes import (
    prepare_capability_invocation_envelope,
)
from branespace.app.services.plugin_runtime import (
    ProviderHandlerReference,
    load_plugin_runtime_providers,
)
from branespace.app.services.runtime_connection_context import ProviderInvocationContext
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
    CapabilityInvocationValidationError,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.ports.secrets import SecretVault

from .dtos import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
)

PROVIDER_FAILED_REASON = "provider handler raised an exception."
PROVIDER_FAILED_ERROR_TYPE = "ProviderError"
PROVIDER_SUCCEEDED_REASON = "provider handler returned a JSON object."
RESPONSE_INVALID_REASON = "provider response was not a valid JSON object."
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
) -> CapabilityProviderInvocationResult:
    prepared = prepare_capability_provider_invocation(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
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
) -> PreparedCapabilityProviderInvocation:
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
    )
    return PreparedCapabilityProviderInvocation(
        preparation=preparation,
        request_envelope=preparation.request_envelope,
        response_envelope=None,
        plugin_source_roots=source_roots,
        vault=vault,
    )


def invoke_prepared_capability_provider(
    prepared: PreparedCapabilityProviderInvocation,
) -> CapabilityProviderInvocationResult:
    if prepared_capability_name(prepared) == MODEL_INFER_CAPABILITY_NAME:
        from branespace.app.services.model_inference import (
            invoke_prepared_model_inference_provider,
        )

        return invoke_prepared_model_inference_provider(prepared)

    return _invoke_untyped_prepared_capability_provider(prepared)


def _invoke_untyped_prepared_capability_provider(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    revalidate: bool = True,
    bound_model_inference_invoker: Callable[[Any], Any] | None = None,
) -> CapabilityProviderInvocationResult:
    preparation = prepared.preparation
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


def invoke_provider_handler(
    *,
    preparation: Any,
    request_envelope: CapabilityInvocationRequestEnvelope,
    handler_ref: ProviderHandlerReference,
    plugin_source_roots: tuple[Path, ...],
    vault: SecretVault | None,
    operation_binding_context: Any | None = None,
    bound_model_inference_invoker: Callable[[Any], Any] | None = None,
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
            invocation_state="provider_failed",
            invocation_reason=PROVIDER_FAILED_REASON,
            preparation=preparation,
            request_envelope=request_envelope,
            response_envelope=None,
            provider_error_type=PROVIDER_FAILED_ERROR_TYPE,
            provider_error_reason=PROVIDER_FAILED_REASON,
            response_error=None,
        )

    return result_from_provider_return(
        preparation=preparation,
        request_envelope=request_envelope,
        provider_return=provider_return,
        revealed_secret_values=frozenset(revealed_secret_values),
    )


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
    except CapabilityInvocationValidationError as exc:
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
            invocation_reason=str(exc),
            preparation=preparation,
            request_envelope=request_envelope,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=str(exc),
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
