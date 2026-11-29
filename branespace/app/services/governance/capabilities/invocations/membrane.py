"""Provider execution, scoped callbacks, secret custody, and response validation."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, nullcontext, suppress
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
    ProviderHandlerReference,
)
from branespace.app.services.governance.connection_context import ProviderInvocationContext
from branespace.app.services.governance.connection_context.queries import (
    _ConnectionValidationAuthority,
    _same_authority_guard,
)
from branespace.app.services.operational_failures.fallback import observe_provider_invocation
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    CapabilityProviderFailure,
    CapabilityProviderFailureCode,
)
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
)
from branespace.kernel.domain.substrate.connections import ConnectionRecord
from branespace.kernel.ports.substrate.secrets import SecretVault

from .activity_secrets import (
    _ProviderActivityRejected,
    _ProviderActivitySecretGuard,
)
from .diagnostics import report_invocation_failure
from .dtos import (
    CapabilityProviderInvocationResult,
)
from .native_stats import invocation_native_stats
from .prepared_checks import (
    _pre_handler_revalidation_result,
    _ProviderEntryObservation,
)
from .results import (
    _close_escaped_provider_return,
    _is_escaped_provider_return,
    _provider_failure_result,
    generic_capability_denied_invocation_result,
    result_from_provider_return,
)


def _typed_failure_code(value):
    if type(value) is CapabilityProviderFailure:
        code = getattr(value, "code", None)
        if type(code) is CapabilityProviderFailureCode:
            return code
    return None


@observe_provider_invocation
def _invoke_provider_handler_membrane(
    *,
    preparation: Any,
    request_envelope: CapabilityInvocationRequestEnvelope,
    handler_ref: ProviderHandlerReference,
    plugin_source_roots: tuple[Path, ...],
    vault: SecretVault | None,
    storage_provider=None,
    operation_binding_context: Any | None = None,
    bound_model_inference_invoker: Callable[[Any], Any] | None = None,
    enforce_bound_connection_type: bool = False,
    bound_connection_type_id: str | None = None,
    provider_exception_is_outcome_unknown: bool = False,
    activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    pre_handler_check: Callable[[], str | None] | None = None,
    operation_authority_guard: Callable[[], bool] | None = None,
    connection_record_validator: Callable[[ConnectionRecord], None] | None = None,
    response_validator: Callable[[Mapping[str, Any]], None] | None = None,
    channel_receive_context=None,
    compaction_context=None,
    native_model_request=None,
    model_reasoning_effort=None,
    native_stats_repository=None,
    _entry_observation=None,
    _provider_context_scope: Callable[[ProviderInvocationContext], AbstractContextManager]
    | None = None,
) -> CapabilityProviderInvocationResult:
    if any(
        isinstance(candidate, str)
        and str.__eq__(candidate, CONSTRUCTION_TRANSFORM_CAPABILITY_NAME) is True
        for candidate in (
            getattr(preparation, "capability_name", None),
            request_envelope.capability_name,
            request_envelope.selected_capability_name,
            getattr(handler_ref, "capability_name", None),
        )
    ):
        return generic_capability_denied_invocation_result(
            caller_plugin_id=request_envelope.caller_plugin_id,
            capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
            command_origin=request_envelope.command_origin,
            requested_provider_id=request_envelope.requested_provider_id,
            preparation=preparation,
        )
    if compaction_context is not None and request_envelope.capability_name != "context.compact":
        raise ValueError("compaction context requires its exact capability")
    if (
        native_model_request is not None or model_reasoning_effort is not None
    ) and request_envelope.capability_name != "model.infer":
        raise ValueError("native model request requires its exact capability")
    if native_model_request is not None and not handler_ref.accepts_context:
        raise ValueError("prepared native request requires a context-aware provider")
    if _provider_context_scope is not None and not handler_ref.accepts_context:
        raise ValueError("A scoped context requires a context-aware provider.")
    if native_model_request is not None:
        from branespace.app.services.governance.connection_context.native_model import (
            NativeModelRequestCustody,
        )

        native_model_request = NativeModelRequestCustody(native_model_request)
        if operation_authority_guard is not None:
            original_authority_guard = operation_authority_guard

            def operation_authority_guard():
                return native_model_request.require_authority(original_authority_guard)

            if type(
                connection_record_validator
            ) is _ConnectionValidationAuthority and _same_authority_guard(
                connection_record_validator.authority_guard, original_authority_guard
            ):
                connection_record_validator = replace(
                    connection_record_validator,
                    authority_guard=operation_authority_guard,
                )
    if _entry_observation is not None:
        if type(_entry_observation) is not _ProviderEntryObservation:
            raise ValueError("Provider entry observation is unavailable.")
        _entry_observation.require(request_envelope, operation_binding_context)
    activity_guard = _ProviderActivitySecretGuard(activity_sink)
    phase, handler_entered = "context_setup", False
    try:
        # An explicit conversation provider does not attest a statistics store.
        with invocation_native_stats(
            preparation.app_home,
            request_envelope,
            repository=native_stats_repository,
            capture_default=storage_provider is None,
        ) as statistics:
            if handler_ref.accepts_context:
                context = ProviderInvocationContext(
                    app_home=preparation.app_home,
                    plugin_source_roots=plugin_source_roots,
                    selected_provider_plugin_id=request_envelope.selected_provider_plugin_id,
                    vault=vault if vault is not None else default_secret_vault_registry(),
                    storage_provider=storage_provider,
                    secret_value_recorder=activity_guard.record_revealed_secret,
                    operation_binding_context=operation_binding_context,
                    bound_model_inference_invoker=bound_model_inference_invoker,
                    enforce_bound_connection_type=enforce_bound_connection_type,
                    bound_connection_type_id=bound_connection_type_id,
                    activity_sink=activity_guard.activity_sink,
                    operation_authority_guard=operation_authority_guard,
                    connection_record_validator=connection_record_validator,
                    native_stats_sink=None if statistics is None else statistics.record,
                    channel_receive_context=channel_receive_context,
                    compaction_context=compaction_context,
                    native_model_request=native_model_request,
                    model_reasoning_effort=model_reasoning_effort,
                )
                try:
                    # Finish host context setup before the last check can record dispatch.
                    context_scope = (
                        nullcontext(context)
                        if _provider_context_scope is None
                        else _provider_context_scope(context)
                    )
                    with context_scope as provider_context:
                        pre_handler_result = _pre_handler_revalidation_result(
                            preparation=preparation,
                            request_envelope=request_envelope,
                            pre_handler_check=pre_handler_check,
                        )
                        if pre_handler_result is not None:
                            if _entry_observation is not None:
                                _entry_observation.refused = True
                            return pre_handler_result
                        phase, handler_entered = "provider_handler", True
                        if _entry_observation is not None:
                            _entry_observation.entered = True
                        provider_return = handler_ref.handler(request_envelope, provider_context)
                        if native_model_request is not None:
                            native_model_request.require_consumed(
                                typed_failure=_typed_failure_code(provider_return) is not None
                            )
                finally:
                    try:
                        context._invalidate_operation_scope()
                    except Exception:
                        phase = "context_cleanup"
                        raise
            else:
                pre_handler_result = _pre_handler_revalidation_result(
                    preparation=preparation,
                    request_envelope=request_envelope,
                    pre_handler_check=pre_handler_check,
                )
                if pre_handler_result is not None:
                    if _entry_observation is not None:
                        _entry_observation.refused = True
                    return pre_handler_result
                phase, handler_entered = "provider_handler", True
                if _entry_observation is not None:
                    _entry_observation.entered = True
                provider_return = handler_ref.handler(request_envelope)
    except Exception as error:
        if _entry_observation is not None:
            _entry_observation.failed = True
        activity_guard.discard()
        if compaction_context is not None and phase in {"provider_handler", "context_cleanup"}:
            compaction_context.require_progress(
                outer_error=error, during_cleanup=phase == "context_cleanup"
            )
            if phase == "provider_handler" and compaction_context.owns_request_failure(error):
                # Context journals request measurement and budget refusals on the turn.
                raise
        if (
            phase == "provider_handler"
            and native_model_request is not None
            and native_model_request.authority_denied
            and not native_model_request.consumed
        ):
            # The host refused release of this exact request. Entering provider
            # code is not evidence that this unreleased model request was sent.
            return _pre_handler_revalidation_result(
                preparation=preparation,
                request_envelope=request_envelope,
                pre_handler_check=lambda: "authority_denied",
            )
        state = (
            "outcome_unknown"
            if handler_entered and provider_exception_is_outcome_unknown
            else "provider_failed"
        )
        report_invocation_failure(
            invocation_id=request_envelope.invocation_id, phase=phase, outcome=state, error=error
        )
        return _provider_failure_result(
            preparation=preparation,
            request_envelope=request_envelope,
            invocation_state=state,
            provider_failure_code=CapabilityProviderFailureCode.PROVIDER_FAILED.value,
        )

    if compaction_context is not None:
        # A provider can catch a host callback refusal and return a result.
        # The host still owns that refusal before any provider status is reported.
        compaction_context.require_progress()
    uncertain_state = (
        "outcome_unknown" if provider_exception_is_outcome_unknown else "provider_failed"
    )
    if activity_guard.rejected:
        activity_guard.discard()
        report_invocation_failure(
            invocation_id=request_envelope.invocation_id,
            phase="activity_validation",
            outcome=uncertain_state,
        )
        return _provider_failure_result(
            preparation=preparation,
            request_envelope=request_envelope,
            invocation_state=uncertain_state,
            provider_failure_code=CapabilityProviderFailureCode.PROVIDER_FAILED.value,
        )

    provider_return_type = type(provider_return)
    if (
        provider_return_type is CapabilityProviderFailure
        or CapabilityProviderFailure in provider_return_type.__mro__[1:]
    ):
        activity_guard.discard()
        returned_code = _typed_failure_code(provider_return)
        provider_failure_code = (
            returned_code or CapabilityProviderFailureCode.PROVIDER_FAILED
        ).value
        report_invocation_failure(
            invocation_id=request_envelope.invocation_id,
            phase="provider_result",
            outcome="provider_failed",
            code=provider_failure_code,
        )
        return _provider_failure_result(
            preparation=preparation,
            request_envelope=request_envelope,
            invocation_state="provider_failed",
            provider_failure_code=provider_failure_code,
        )

    if _is_escaped_provider_return(provider_return):
        with suppress(Exception):
            _close_escaped_provider_return(provider_return)
        provider_return = None

    result = result_from_provider_return(
        preparation=preparation,
        request_envelope=request_envelope,
        provider_return=provider_return,
        revealed_secret_values=activity_guard.revealed_secret_values,
        response_validator=response_validator,
    )
    if result.invocation_state != "succeeded":
        activity_guard.discard()
        return result
    try:
        activity_guard.complete()
    except _ProviderActivityRejected:
        report_invocation_failure(
            invocation_id=request_envelope.invocation_id,
            phase="activity_release",
            outcome=uncertain_state,
        )
        return _provider_failure_result(
            preparation=preparation,
            request_envelope=request_envelope,
            invocation_state=uncertain_state,
            provider_failure_code=CapabilityProviderFailureCode.PROVIDER_FAILED.value,
        )
    return result
