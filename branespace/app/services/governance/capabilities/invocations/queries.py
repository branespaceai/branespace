from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    ProviderHandlerReference,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.governance.capabilities.invocation_envelopes import (
    prepare_capability_invocation_envelope,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
    decide_capability_invocation_command,
    generic_capability_invocation_unsupported_reason,
)
from branespace.app.services.governance.connection_context import ProviderInvocationContext
from branespace.app.services.operational_failures.fallback import observe_provider_invocation
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
)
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
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_INVOKE_COMMAND_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    selected_model_id,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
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
    PreparedCapabilityProviderInvocation,
)
from .handler_selection import selected_provider_handler
from .native_stats import invocation_native_stats
from .prepared_checks import (
    _pre_handler_revalidation_result,
)
from .prepared_checks import (
    prepared_capability_name as prepared_capability_name,
)
from .prepared_checks import (
    prepared_has_capability_name as prepared_has_capability_name,
)
from .prepared_checks import (
    prepared_unsupported_capability_name as prepared_unsupported_capability_name,
)
from .results import (
    HANDLER_MISSING_AT_INVOCATION_REASON,
    _close_escaped_provider_return,
    _is_escaped_provider_return,
    _provider_failure_result,
    _typed_model_inference_denied_result,
    handler_missing_result,
    provider_payload_contains_revealed_secret,  # noqa: F401
    result_from_preparation,
    result_from_provider_return,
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
    storage_provider,
    native_stats_repository=None,
) -> CapabilityProviderInvocationResult:
    if generic_capability_invocation_unsupported_reason(capability_name) is not None:
        return generic_capability_denied_invocation_result(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            command_origin=command_origin,
            requested_provider_id=provider_id,
        )

    prepared = prepare_capability_provider_invocation(
        native_stats_repository=native_stats_repository,
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
        storage_provider=storage_provider,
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
    storage_provider,
    native_stats_repository=None,
) -> PreparedCapabilityProviderInvocation:
    if storage_provider is None:
        raise ValueError("Capability invocation requires composed storage.")
    if capability_name == AGENT_RUN_CAPABILITY_NAME:
        return _prepare_untyped_capability_provider_invocation(
            native_stats_repository=native_stats_repository,
            home=home,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            command_origin=command_origin,
            payload=payload,
            provider_id=provider_id,
            plugin_source_roots=plugin_source_roots,
            vault=vault,
            runtime_loading_result=runtime_loading_result,
            storage_provider=storage_provider,
        )

    if capability_name == MODEL_INFER_CAPABILITY_NAME:
        from branespace.app.services.models.inference import (
            prepare_model_inference_provider_invocation,
        )

        return prepare_model_inference_provider_invocation(
            native_stats_repository=native_stats_repository,
            home=home,
            caller_plugin_id=caller_plugin_id,
            command_origin=command_origin,
            payload=payload,
            provider_id=provider_id,
            plugin_source_roots=plugin_source_roots,
            vault=vault,
            runtime_loading_result=runtime_loading_result,
            storage_provider=storage_provider,
        )

    return _prepare_untyped_capability_provider_invocation(
        native_stats_repository=native_stats_repository,
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
        storage_provider=storage_provider,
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
    storage_provider,
    native_stats_repository=None,
) -> PreparedCapabilityProviderInvocation:
    source_roots = tuple(plugin_source_roots)
    if storage_provider is None and runtime_loading_result is not None:
        publication = runtime_loading_result._publication_metadata
        if publication is not None:
            storage_provider = publication.storage_provider
    preparation = prepare_capability_invocation_envelope(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=source_roots,
        runtime_loading_result=runtime_loading_result,
        storage_provider=storage_provider,
    )
    mounted_runtime = runtime_loading_result
    if mounted_runtime is None and preparation.preflight is not None:
        mounted_runtime = getattr(preparation.preflight, "runtime_loading_result", None)
    publication = None if mounted_runtime is None else mounted_runtime._publication_metadata
    if storage_provider is None and publication is not None:
        storage_provider = publication.storage_provider
    if (
        native_stats_repository is None
        and publication is not None
        and storage_provider is publication.storage_provider
    ):
        native_stats_repository = publication.native_stats_repository
    if storage_provider is None and preparation.preparation_state == "ready":
        preparation = replace(
            preparation,
            preparation_state="unavailable",
            preparation_reason="Runtime storage is unavailable.",
            request_envelope=None,
        )
    oauth_admission = None
    if (
        preparation.preparation_state == "ready"
        and mounted_runtime is not None
        and any(
            facet.descriptor.payload["provider_id"]
            == preparation.request_envelope.selected_provider_id
            for facet in mounted_runtime.authorization_resources
        )
    ):
        from .oauth_admission import DirectOAuthAdmission

        oauth_admission = DirectOAuthAdmission(preparation.request_envelope, mounted_runtime)
    return PreparedCapabilityProviderInvocation(
        preparation=preparation,
        request_envelope=preparation.request_envelope,
        response_envelope=None,
        plugin_source_roots=source_roots,
        vault=vault,
        runtime_loading_result=mounted_runtime,
        _oauth_admission=oauth_admission,
        _storage_provider=storage_provider,
        _native_stats_repository=native_stats_repository,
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
        from branespace.app.services.models.inference import (
            invoke_prepared_model_inference_provider,
        )

        return invoke_prepared_model_inference_provider(prepared)

    return with_prepared_storage(prepared, _invoke_untyped_prepared_capability_provider(prepared))


def with_prepared_storage(
    prepared: PreparedCapabilityProviderInvocation, result: CapabilityProviderInvocationResult
) -> CapabilityProviderInvocationResult:
    """Retain the dependencies captured before invocation; never reopen storage here."""
    publication = getattr(prepared.runtime_loading_result, "_publication_metadata", None)
    return replace(
        result,
        _storage_provider=prepared._storage_provider,
        _storage_history=result._storage_history
        if result._storage_history is not None
        else getattr(publication, "history", None),
    )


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
    activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    provider_exception_is_outcome_unknown: bool = False,
    response_validator: Callable[[Mapping[str, Any]], None] | None = None,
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
            storage_provider=prepared._storage_provider,
        )
    handler_ref = selected_provider_handler(
        runtime.provider_handlers,
        request_envelope=request_envelope,
    )
    if handler_ref is None:
        return handler_missing_result(preparation=preparation)

    from .oauth import invoke_oauth_provider_if_selected

    oauth_result = invoke_oauth_provider_if_selected(
        prepared=prepared,
        runtime=runtime,
        handler=handler_ref,
        pre_handler_check=pre_handler_check,
    )
    if oauth_result is not None:
        return oauth_result

    return invoke_provider_handler(
        preparation=preparation,
        request_envelope=request_envelope,
        handler_ref=handler_ref,
        plugin_source_roots=prepared.plugin_source_roots,
        vault=prepared.vault,
        storage_provider=prepared._storage_provider,
        native_stats_repository=prepared._native_stats_repository,
        operation_binding_context=prepared.operation_binding_context,
        bound_model_inference_invoker=bound_model_inference_invoker,
        activity_sink=activity_sink,
        pre_handler_check=pre_handler_check,
        provider_exception_is_outcome_unknown=provider_exception_is_outcome_unknown,
        response_validator=response_validator,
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
        storage_provider=prepared._storage_provider,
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
    before_provider_dispatch: Callable[[], None] | None = None,
) -> CapabilityProviderInvocationResult:
    """Invoke one exact primary-only provider, retaining admitted-parent provenance."""

    request_envelope = prepared.request_envelope
    preparation = prepared.preparation
    try:
        from branespace.app.services.models.inference._bound_contracts import _typed_bound_request
        from branespace.app.services.models.inference.bindings import (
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
        typed_request = _typed_bound_request(request_envelope, runtime)
        primary = binding.primary
        scope = expected_authority_scope.payload
        if (
            type(expected_command_origin) is not str
            or not expected_command_origin
            or expected_command_origin != expected_command_origin.strip()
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
        return _typed_model_inference_denied_result(prepared, reason=REVALIDATION_DRIFT_REASON)

    def observe_dispatch():
        try:
            if before_provider_dispatch is not None:
                before_provider_dispatch()
        except Exception:
            pass  # A passive diagnostic observer cannot change invocation or retry it.
        return None

    return _invoke_provider_handler_membrane(
        preparation=preparation,
        request_envelope=request_envelope,
        handler_ref=handler_ref,
        plugin_source_roots=prepared.plugin_source_roots,
        vault=prepared.vault,
        storage_provider=prepared._storage_provider,
        native_stats_repository=prepared._native_stats_repository,
        operation_binding_context=binding,
        enforce_bound_connection_type=True,
        bound_connection_type_id=expected_authority_scope.payload["connection"][
            "connection_type_id"
        ],
        provider_exception_is_outcome_unknown=True,
        pre_handler_check=observe_dispatch if before_provider_dispatch is not None else None,
    )


def _invoke_typed_model_embedding_provider(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    expected_command_origin: str,
    operation_authority_guard: Callable[[], bool] | None = None,
    before_provider_dispatch: Callable[[], str | None] | None = None,
) -> CapabilityProviderInvocationResult:
    """Invoke one fully bound embedding provider through the shared membrane.

    ``expected_command_origin`` is host evidence, not command admission. Public
    callers must still pass their dedicated command policy, while private
    composition preserves the already-admitted parent's exact provenance.
    """
    request_envelope = prepared.request_envelope
    preparation = prepared.preparation
    try:
        from branespace.app.services.models.embedding.contract_dispatch import request_for_binding

        binding = prepared.operation_binding_context
        runtime = prepared.runtime_loading_result
        if type(request_envelope) is not CapabilityInvocationRequestEnvelope:
            raise ValueError
        if type(runtime) is not PluginRuntimeLoadingResult:
            raise ValueError
        typed_request = request_for_binding(binding, request_envelope.payload)
        if (
            type(expected_command_origin) is not str
            or not expected_command_origin
            or expected_command_origin != expected_command_origin.strip()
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
            or (
                binding.contract_id == "model.embed.multimodal.v1"
                and not callable(operation_authority_guard)
            )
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

    def prepare_dispatch() -> str | None:
        if operation_authority_guard is not None and not operation_authority_guard():
            return "authority_denied"
        return None if before_provider_dispatch is None else before_provider_dispatch()

    return _invoke_provider_handler_membrane(
        preparation=preparation,
        request_envelope=request_envelope,
        handler_ref=handler_ref,
        plugin_source_roots=prepared.plugin_source_roots,
        vault=prepared.vault,
        storage_provider=prepared._storage_provider,
        native_stats_repository=prepared._native_stats_repository,
        operation_binding_context=binding,
        enforce_bound_connection_type=True,
        bound_connection_type_id=binding.connection_type_id,
        provider_exception_is_outcome_unknown=True,
        operation_authority_guard=operation_authority_guard,
        pre_handler_check=prepare_dispatch if before_provider_dispatch is not None else None,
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
    storage_provider=None,
    native_stats_repository=None,
    operation_binding_context: Any | None = None,
    bound_model_inference_invoker: Callable[[Any], Any] | None = None,
    enforce_bound_connection_type: bool = False,
    bound_connection_type_id: str | None = None,
    activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    pre_handler_check: Callable[[], str | None] | None = None,
    provider_exception_is_outcome_unknown: bool = False,
    response_validator: Callable[[Mapping[str, Any]], None] | None = None,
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
        storage_provider=storage_provider,
        native_stats_repository=native_stats_repository,
        operation_binding_context=operation_binding_context,
        bound_model_inference_invoker=bound_model_inference_invoker,
        enforce_bound_connection_type=enforce_bound_connection_type,
        bound_connection_type_id=bound_connection_type_id,
        activity_sink=activity_sink,
        pre_handler_check=pre_handler_check,
        provider_exception_is_outcome_unknown=provider_exception_is_outcome_unknown,
        response_validator=response_validator,
    )


def first_unsupported_capability_name(*candidates: object) -> str | None:
    for candidate in candidates:
        if (
            isinstance(candidate, str)
            and generic_capability_invocation_unsupported_reason(candidate) is not None
        ):
            return candidate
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
    native_stats_repository=None,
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
    activity_guard = _ProviderActivitySecretGuard(activity_sink)
    phase, handler_entered = "context_setup", False
    try:
        # An explicit conversation provider does not attest a statistics store.
        # Omit optional diagnostics instead of selecting another store by home.
        statistics = (
            None
            if storage_provider is not None and native_stats_repository is None
            else invocation_native_stats(
                preparation.app_home, request_envelope, repository=native_stats_repository
            )
        )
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
            )
            try:
                pre_handler_result = _pre_handler_revalidation_result(
                    preparation=preparation,
                    request_envelope=request_envelope,
                    pre_handler_check=pre_handler_check,
                )
                if pre_handler_result is not None:
                    return pre_handler_result
                phase, handler_entered = "provider_handler", True
                provider_return = handler_ref.handler(request_envelope, context)
            finally:
                try:
                    context._invalidate_operation_scope()
                    if statistics is not None:
                        statistics.finish()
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
                return pre_handler_result
            phase, handler_entered = "provider_handler", True
            provider_return = handler_ref.handler(request_envelope)
    except Exception:
        activity_guard.discard()
        state = (
            "outcome_unknown"
            if handler_entered and provider_exception_is_outcome_unknown
            else "provider_failed"
        )
        report_invocation_failure(
            invocation_id=request_envelope.invocation_id, phase=phase, outcome=state
        )
        return _provider_failure_result(
            preparation=preparation,
            request_envelope=request_envelope,
            invocation_state=state,
            provider_failure_code=CapabilityProviderFailureCode.PROVIDER_FAILED.value,
        )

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
        provider_failure_code = CapabilityProviderFailureCode.PROVIDER_FAILED.value
        if provider_return_type is CapabilityProviderFailure:
            returned_code = getattr(provider_return, "code", None)
            if type(returned_code) is CapabilityProviderFailureCode:
                provider_failure_code = returned_code.value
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
