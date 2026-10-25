from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from branespace.app.services.governance.capabilities.invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
    decide_capability_invocation_command,
    generic_capability_invocation_unsupported_reason,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE as PROVIDER_FAILED_ERROR_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON as PROVIDER_FAILED_REASON,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON as RESPONSE_INVALID_REASON,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_SUCCEEDED_REASON as PROVIDER_SUCCEEDED_REASON,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
    CapabilityInvocationValidationError,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.json_values import to_json_compatible

from .dtos import CapabilityProviderInvocationResult, PreparedCapabilityProviderInvocation

HANDLER_MISSING_AT_INVOCATION_REASON = (
    "selected provider handler was not available at invocation time."
)


def _provider_failure_result(
    *,
    preparation: Any,
    request_envelope: CapabilityInvocationRequestEnvelope,
    invocation_state: str,
    provider_failure_code: str,
) -> CapabilityProviderInvocationResult:
    return CapabilityProviderInvocationResult(
        app_home=preparation.app_home,
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        command_allowed=preparation.command_allowed,
        command_reason=preparation.command_reason,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
        invocation_state=invocation_state,
        invocation_reason=PROVIDER_FAILED_REASON,
        preparation=preparation,
        request_envelope=request_envelope,
        response_envelope=None,
        provider_error_type=PROVIDER_FAILED_ERROR_TYPE,
        provider_error_reason=provider_failure_code,
        response_error=None,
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
    response_validator: Callable[[Mapping[str, Any]], None] | None = None,
) -> CapabilityProviderInvocationResult:
    try:
        provider_snapshot = to_json_compatible(provider_return)
        if type(provider_snapshot) is not dict:
            raise TypeError
        contains_revealed_secret = provider_payload_contains_revealed_secret(
            provider_snapshot,
            revealed_secret_values=revealed_secret_values,
        )
    except BaseException:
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
            data=provider_snapshot,
        )
        if response_validator is not None:
            response_validator(response_envelope.data)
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
    except BaseException:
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


def _typed_model_inference_denied_result(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    reason: str,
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
        command_reason=reason,
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        requested_provider_id=requested_provider_id,
        invocation_state="unavailable",
        invocation_reason=reason,
        preparation=preparation,
        request_envelope=None,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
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
