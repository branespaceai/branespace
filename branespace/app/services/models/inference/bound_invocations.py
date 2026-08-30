from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

from branespace.app.services.capabilities.invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.capabilities.invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
)
from branespace.app.services.capabilities.invocation_traces import (
    trace_capability_provider_invocation_result,
)
from branespace.app.services.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.capabilities.invocations.queries import (
    _invoke_typed_model_inference_provider,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    ActiveProviderInspectionResult,
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    handler_ready_active_capabilities,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
    runtime_inspection_from_loading_result,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.permissions.scoped_store import (
    read_scoped_permission_grant_snapshot,
)
from branespace.kernel.domain.agents.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_default,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_REQUEST_SCHEMA_VERSION,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    ModelInferenceRequest,
    ModelInferenceResponse,
    selected_model_id,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_VERSION,
    ContextualModelInferenceRequest,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_PROVIDER_ERROR_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
    MODEL_RESPONSE_CONTRACT_INVALID_REASON,
    MODEL_RESPONSE_ERROR_TYPE,
    MODEL_RESPONSE_VALID_REASON,
)
from branespace.kernel.ports.secrets import SecretVault
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

from . import invocation_events as model_invocation_events
from .bindings import (
    MODEL_INFER_PRIMARY_PROVIDER_ROLE,
    ModelInferenceProviderBindingContext,
    ModelInferenceProviderBindingContextBinding,
    model_inference_binding_context_digest,
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from .invocation_events import ModelInvocationEventContext

__all__: tuple[str, ...] = ()

_BOUND_INFERENCE_SUCCEEDED_REASON = "Bound model inference succeeded."
_BOUND_INFERENCE_AUTHORITY_DENIED_REASON = "Bound model inference authority denied."
_BOUND_INFERENCE_UNAVAILABLE_REASON = "Bound model inference unavailable."
_BOUND_INFERENCE_REQUEST_INVALID_REASON = "Bound model inference request invalid."
_BOUND_INFERENCE_PROVIDER_FAILED_REASON = "Bound model inference provider failed."
_BOUND_INFERENCE_RESPONSE_INVALID_REASON = "Bound model inference response invalid."
_BOUND_INFERENCE_OUTCOME_UNKNOWN_REASON = "Bound model inference outcome is unknown."

_BOUND_RESULT_REASONS = {
    "succeeded": _BOUND_INFERENCE_SUCCEEDED_REASON,
    "authority_denied": _BOUND_INFERENCE_AUTHORITY_DENIED_REASON,
    "unavailable": _BOUND_INFERENCE_UNAVAILABLE_REASON,
    "request_invalid": _BOUND_INFERENCE_REQUEST_INVALID_REASON,
    "provider_failed": _BOUND_INFERENCE_PROVIDER_FAILED_REASON,
    "response_invalid": _BOUND_INFERENCE_RESPONSE_INVALID_REASON,
    "outcome_unknown": _BOUND_INFERENCE_OUTCOME_UNKNOWN_REASON,
}
_BOUND_COMMAND_ORIGINS = (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)


class _CurrentInferenceChildState(StrEnum):
    READY = "ready"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _PresealedModelInferenceChild:
    """Exact content-free primary-only inference evidence for one parent operation."""

    caller_activation: ActivatedPluginManifestDigest = field(repr=False)
    provider: ActiveCapabilityProviderDescriptor = field(repr=False)
    provider_activation: ActivatedPluginManifestDigest = field(repr=False)
    provider_contract: ProviderContractSidecarResult = field(repr=False)
    authority_scope: ModelInferenceAuthorityScope = field(repr=False)
    binding_context: ModelInferenceProviderBindingContext = field(repr=False)

    def __post_init__(self) -> None:
        try:
            _validate_child_evidence(self)
        except Exception:
            raise ValueError(_BOUND_INFERENCE_UNAVAILABLE_REASON) from None


def _preseal_model_inference_child(
    *,
    caller_activation: ActivatedPluginManifestDigest,
    provider: ActiveCapabilityProviderDescriptor,
    provider_activation: ActivatedPluginManifestDigest,
    provider_contract: ProviderContractSidecarResult,
    authority_scope: ModelInferenceAuthorityScope,
    loading_result: PluginRuntimeLoadingResult,
) -> _PresealedModelInferenceChild:
    """Keep provider binding context construction inside the model service boundary."""

    plan = plan_model_inference_provider_bindings(
        active_capabilities=handler_ready_active_capabilities(
            loading_result,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        ),
        primary_provider_id=provider.provider_id,
        downstream_provider_id=None,
        downstream_requirements=loading_result.model_inference_downstream_requirements,
    )
    binding_context = model_inference_provider_binding_context_from_plan(plan)
    if binding_context is None:
        raise ValueError
    return _PresealedModelInferenceChild(
        caller_activation=caller_activation,
        provider=provider,
        provider_activation=provider_activation,
        provider_contract=provider_contract,
        authority_scope=authority_scope,
        binding_context=binding_context,
    )


@dataclass(frozen=True, slots=True, repr=False)
class _BoundModelInferenceInvocationResult:
    invocation_state: str
    invocation_reason: str
    response: ModelInferenceResponse | None = field(repr=False)

    def __post_init__(self) -> None:
        expected_reason = (
            _BOUND_RESULT_REASONS.get(self.invocation_state)
            if type(self.invocation_state) is str
            else None
        )
        if (
            expected_reason is None
            or type(self.invocation_reason) is not str
            or self.invocation_reason != expected_reason
            or (
                self.invocation_state == "succeeded"
                and type(self.response) is not ModelInferenceResponse
            )
            or (self.invocation_state != "succeeded" and self.response is not None)
        ):
            raise ValueError(_BOUND_INFERENCE_UNAVAILABLE_REASON)


@dataclass(frozen=True, slots=True, repr=False)
class _CurrentInferenceChild:
    state: _CurrentInferenceChildState
    runtime: PluginRuntimeLoadingResult | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.state) is not _CurrentInferenceChildState
            or (
                self.state is _CurrentInferenceChildState.READY
                and type(self.runtime) is not PluginRuntimeLoadingResult
            )
            or (self.state is not _CurrentInferenceChildState.READY and self.runtime is not None)
        ):
            raise ValueError(_BOUND_INFERENCE_UNAVAILABLE_REASON)


def _invoke_presealed_model_inference(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    child: _PresealedModelInferenceChild,
    text_inputs: tuple[str, ...],
    artifact_inputs: tuple[object, ...] = (),
    max_output_tokens: int | None,
    command_origin: str,
    vault: SecretVault | None,
    pre_provider_revalidation: Callable[[], str | None],
) -> _BoundModelInferenceInvocationResult:
    """Invoke one exact child without accepting route or model overrides."""

    try:
        if not isinstance(app_home, Path):
            raise ValueError
        resolved_home = resolve_home(app_home)
        source_roots = _require_source_roots(plugin_source_roots)
        if (
            type(child) is not _PresealedModelInferenceChild
            or type(command_origin) is not str
            or command_origin not in _BOUND_COMMAND_ORIGINS
            or not callable(pre_provider_revalidation)
        ):
            raise ValueError
        _validate_child(child)
    except Exception:
        return _bound_result("unavailable")

    current = _inspect_current_inference_child(
        app_home=resolved_home,
        plugin_source_roots=source_roots,
        child=child,
    )
    if current.state is not _CurrentInferenceChildState.READY:
        return _bound_result(
            "authority_denied"
            if current.state is _CurrentInferenceChildState.DENIED
            else "unavailable"
        )

    try:
        request = _host_authored_request(
            child=child,
            text_inputs=text_inputs,
            artifact_inputs=artifact_inputs,
            max_output_tokens=max_output_tokens,
        )
    except Exception:
        return _bound_result("request_invalid")

    try:
        prepared = _prepared_child_invocation(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            runtime=current.runtime,
            child=child,
            request=request,
            command_origin=command_origin,
            vault=vault,
        )
        event_context = _event_context(
            request_envelope=prepared.request_envelope,
            child=child,
        )
    except Exception:
        return _bound_result("unavailable")

    try:
        model_invocation_events.record_model_invocation_started_event(
            app_home=resolved_home,
            context=event_context,
        )
    except TransactionOutcomeUnknownError:
        return _bound_result("outcome_unknown")
    except Exception:
        return _bound_result("unavailable")

    current = _inspect_current_inference_child(
        app_home=resolved_home,
        plugin_source_roots=source_roots,
        child=child,
    )
    if current.state is not _CurrentInferenceChildState.READY:
        return _bound_result(
            "authority_denied"
            if current.state is _CurrentInferenceChildState.DENIED
            else "unavailable"
        )

    outer_state = _inspect_outer_revalidation(pre_provider_revalidation)
    if outer_state is not _CurrentInferenceChildState.READY:
        return _bound_result(
            "authority_denied"
            if outer_state is _CurrentInferenceChildState.DENIED
            else "unavailable"
        )

    current = _inspect_current_inference_child(
        app_home=resolved_home,
        plugin_source_roots=source_roots,
        child=child,
    )
    if current.state is not _CurrentInferenceChildState.READY:
        return _bound_result(
            "authority_denied"
            if current.state is _CurrentInferenceChildState.DENIED
            else "unavailable"
        )

    final_grant_state = _exact_grant_state(
        app_home=resolved_home,
        child=child,
    )
    if final_grant_state is not _CurrentInferenceChildState.READY:
        return _bound_result(
            "authority_denied"
            if final_grant_state is _CurrentInferenceChildState.DENIED
            else "unavailable"
        )

    try:
        provider_result = _invoke_typed_model_inference_provider(
            _replace_runtime(prepared, runtime=current.runtime),
            expected_command_origin=command_origin,
            expected_authority_scope=child.authority_scope,
        )
    except Exception:
        return _bound_result("outcome_unknown")
    else:
        result_state, response, generic_trace_state = _validated_provider_response(
            result=provider_result,
            request_schema_id=_request_schema_id(child),
        )
        provider_failure_code = (
            provider_failure_code_or_default(provider_result.provider_error_reason)
            if result_state in {"provider_failed", "outcome_unknown"}
            else None
        )
    if result_state == "unavailable":
        return _bound_result("unavailable")
    try:
        model_invocation_events.record_model_invocation_terminal_event(
            app_home=resolved_home,
            context=event_context,
            **_terminal_metadata(
                result_state,
                provider_failure_code=provider_failure_code,
            ),
        )
    except TransactionOutcomeUnknownError:
        return _bound_result_with_trace(
            prepared=prepared,
            state="outcome_unknown",
            trace_state=generic_trace_state,
            provider_failure_code=provider_failure_code,
        )
    except Exception:
        return _bound_result_with_trace(
            prepared=prepared,
            state="unavailable",
            trace_state=generic_trace_state,
            provider_failure_code=provider_failure_code,
        )
    return _bound_result_with_trace(
        prepared=prepared,
        state=result_state,
        response=response,
        trace_state=generic_trace_state,
        provider_failure_code=provider_failure_code,
    )


def _inspect_current_inference_child(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    child: _PresealedModelInferenceChild,
) -> _CurrentInferenceChild:
    try:
        _validate_child(child)
        runtime = load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
        )
        if (
            type(runtime) is not PluginRuntimeLoadingResult
            or runtime_admission_unavailable_reason(
                runtime,
                caller_plugin_id=child.caller_activation.plugin_id,
            )
            is not None
        ):
            return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
        registry = runtime.active_capabilities
        if not registry.has_plugin(
            child.caller_activation.plugin_id
        ) or not registry.plugin_requires(
            child.caller_activation.plugin_id,
            MODEL_INFER_CAPABILITY_NAME,
        ):
            return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
        providers = tuple(
            provider
            for provider in registry.descriptors_for(MODEL_INFER_CAPABILITY_NAME)
            if provider.provider_id == child.provider.provider_id
        )
        inspection = runtime_inspection_from_loading_result(
            runtime,
            source_roots=plugin_source_roots,
        )
        provider_inspections = tuple(
            candidate
            for candidate in inspection.active_providers
            if (
                candidate.provider_id,
                candidate.provider_plugin_id,
                candidate.capability_name,
            )
            == (
                child.provider.provider_id,
                child.provider.provider_plugin_id,
                MODEL_INFER_CAPABILITY_NAME,
            )
        )
        caller_activations = tuple(
            activation
            for activation in runtime.activated_manifest_digests
            if activation.plugin_id == child.caller_activation.plugin_id
        )
        provider_activations = tuple(
            activation
            for activation in runtime.activated_manifest_digests
            if activation.plugin_id == child.provider.provider_plugin_id
        )
        sidecars = tuple(
            sidecar
            for sidecar in runtime.provider_contract_sidecars
            if sidecar.provider_id == child.provider.provider_id
            and sidecar.provider_plugin_id == child.provider.provider_plugin_id
            and sidecar.capability_name == MODEL_INFER_CAPABILITY_NAME
            and sidecar.steward_plugin_id == child.provider_contract.steward_plugin_id
            and sidecar.contract_id == child.provider_contract.contract_id
            and sidecar.contract_digest == child.provider_contract.contract_digest
        )
        loaded_results = tuple(
            result
            for result in runtime.plugin_results
            if result.plugin_id == child.provider.provider_plugin_id
        )
        authorities = tuple(
            authority
            for authority in runtime.model_inference_authorities
            if (
                authority.provider_id,
                authority.provider_plugin_id,
            )
            == (
                child.provider.provider_id,
                child.provider.provider_plugin_id,
            )
        )
        if (
            len(providers) != 1
            or type(providers[0]) is not ActiveCapabilityProviderDescriptor
            or len(provider_inspections) != 1
            or type(provider_inspections[0]) is not ActiveProviderInspectionResult
            or provider_inspections[0].risk_class != RiskClass.HIGH.value
            or provider_inspections[0].handler_registered is not True
            or len(caller_activations) != 1
            or type(caller_activations[0]) is not ActivatedPluginManifestDigest
            or len(provider_activations) != 1
            or type(provider_activations[0]) is not ActivatedPluginManifestDigest
            or len(sidecars) != 1
            or type(sidecars[0]) is not ProviderContractSidecarResult
            or len(loaded_results) != 1
            or type(loaded_results[0]) is not PluginRuntimeLoadResult
            or len(authorities) != 1
            or type(authorities[0]) is not ModelInferenceProviderAuthorityDescriptor
        ):
            return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
        loaded = loaded_results[0]
        if (
            loaded.state is not PluginRuntimeLoadState.LOADED
            or type(loaded.provider_ids) is not tuple
            or type(loaded.provider_handler_ids) is not tuple
            or type(loaded.provider_contract_sidecars) is not tuple
            or loaded.provider_ids.count(child.provider.provider_id) != 1
            or loaded.provider_handler_ids.count(child.provider.provider_id) != 1
            or loaded.provider_contract_sidecars.count(sidecars[0]) != 1
        ):
            return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
        authority = authorities[0]
        current_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=providers[0].provider_id,
            provider_plugin_id=providers[0].provider_plugin_id,
            provider_class=authority.provider_class,
            model_id=child.authority_scope.payload["model"]["model_id"],
            data_egress_class=authority.data_egress_class,
            connection_type_id=authority.connection_type_id,
        )
        plan = plan_model_inference_provider_bindings(
            active_capabilities=handler_ready_active_capabilities(
                runtime,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
            ),
            primary_provider_id=child.provider.provider_id,
            downstream_provider_id=None,
            downstream_requirements=runtime.model_inference_downstream_requirements,
        )
        current_binding = model_inference_provider_binding_context_from_plan(plan)
        if type(current_binding) is not ModelInferenceProviderBindingContext:
            return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
    except (
        AttributeError,
        KeyError,
        ModelInferenceAuthorityValidationError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ):
        return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
    if (
        providers[0] != child.provider
        or caller_activations[0] != child.caller_activation
        or provider_activations[0] != child.provider_activation
        or sidecars[0] != child.provider_contract
        or current_scope != child.authority_scope
        or current_binding != child.binding_context
    ):
        return _CurrentInferenceChild(_CurrentInferenceChildState.DENIED)
    grant_state = _exact_grant_state(app_home=app_home, child=child)
    if grant_state is not _CurrentInferenceChildState.READY:
        return _CurrentInferenceChild(grant_state)
    return _CurrentInferenceChild(
        _CurrentInferenceChildState.READY,
        runtime=runtime,
    )


def _exact_grant_state(
    *,
    app_home: Path,
    child: _PresealedModelInferenceChild,
) -> _CurrentInferenceChildState:
    try:
        expected = ScopedPermissionGrant(
            caller_plugin_id=child.caller_activation.plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=child.authority_scope.schema_id,
            authority_scope_digest=child.authority_scope.digest,
        )
        records = read_scoped_permission_grant_snapshot(
            database_path(app_home),
            grants=(expected,),
        )
    except Exception:
        return _CurrentInferenceChildState.UNAVAILABLE
    if type(records) is not tuple or len(records) != 1:
        return _CurrentInferenceChildState.UNAVAILABLE
    record = records[0]
    if record is None or (
        type(record) is ScopedPermissionGrantRecord
        and record.status is ScopedPermissionGrantStatus.REVOKED
    ):
        return _CurrentInferenceChildState.DENIED
    if (
        type(record) is not ScopedPermissionGrantRecord
        or record.caller_plugin_id != expected.caller_plugin_id
        or record.capability_name != expected.capability_name
        or record.risk_class is not RiskClass.HIGH
        or record.authority_scope_schema_id != expected.authority_scope_schema_id
        or record.authority_scope_digest != expected.authority_scope_digest
        or record.authority_scope != child.authority_scope.payload
        or record.status is not ScopedPermissionGrantStatus.ACTIVE
    ):
        return _CurrentInferenceChildState.UNAVAILABLE
    return _CurrentInferenceChildState.READY


def _host_authored_request(
    *,
    child: _PresealedModelInferenceChild,
    text_inputs: tuple[str, ...],
    artifact_inputs: tuple[object, ...] = (),
    max_output_tokens: int | None,
) -> ModelInferenceRequest | ContextualModelInferenceRequest:
    if type(text_inputs) is not tuple or any(type(text) is not str for text in text_inputs):
        raise ValueError
    if max_output_tokens is not None and (
        type(max_output_tokens) is not int or max_output_tokens <= 0
    ):
        raise ValueError
    generation = {} if max_output_tokens is None else {"max_output_tokens": max_output_tokens}
    model_id = child.authority_scope.payload["model"]["model_id"]
    if type(artifact_inputs) is not tuple:
        raise ValueError
    contextual = _is_contextual_child(child)
    if contextual != bool(artifact_inputs):
        raise ValueError
    payload = {
        "schema_version": (
            MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_VERSION
            if contextual
            else MODEL_INFER_REQUEST_SCHEMA_VERSION
        ),
        "input": [
            *({"type": "text", "text": text} for text in text_inputs),
            *artifact_inputs,
        ],
        "generation": generation,
        "model": {"requested_model_id": model_id},
        "metadata": {},
    }
    request = (
        ContextualModelInferenceRequest.from_payload(payload)
        if contextual
        else ModelInferenceRequest.from_payload(payload)
    )
    if selected_model_id(request.payload) != model_id:
        raise ValueError
    return request


def _prepared_child_invocation(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    runtime: PluginRuntimeLoadingResult | None,
    child: _PresealedModelInferenceChild,
    request: ModelInferenceRequest | ContextualModelInferenceRequest,
    command_origin: str,
    vault: SecretVault | None,
) -> PreparedCapabilityProviderInvocation:
    request_envelope = CapabilityInvocationRequestEnvelope(
        invocation_id=str(uuid4()),
        command_name=CAPABILITY_INVOCATION_COMMAND,
        command_origin=command_origin,
        caller_plugin_id=child.caller_activation.plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        requested_provider_id=child.provider.provider_id,
        selected_provider_id=child.provider.provider_id,
        selected_provider_plugin_id=child.provider.provider_plugin_id,
        selected_capability_name=MODEL_INFER_CAPABILITY_NAME,
        selected_risk_class=RiskClass.HIGH.value,
        payload=request.payload,
    )
    preparation = CapabilityInvocationEnvelopePreparationResult(
        app_home=app_home,
        command_name=CAPABILITY_INVOCATION_COMMAND,
        command_origin=command_origin,
        command_allowed=True,
        command_reason="bound child model inference origin admitted",
        caller_plugin_id=child.caller_activation.plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        requested_provider_id=child.provider.provider_id,
        preparation_state="ready",
        preparation_reason="exact bound model inference authority matched",
        payload_error=None,
        preflight=None,
        request_envelope=request_envelope,
    )
    return PreparedCapabilityProviderInvocation(
        preparation=preparation,
        request_envelope=request_envelope,
        response_envelope=None,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        operation_binding_context=child.binding_context,
        runtime_loading_result=runtime,
    )


def _replace_runtime(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    runtime: PluginRuntimeLoadingResult | None,
) -> PreparedCapabilityProviderInvocation:
    return PreparedCapabilityProviderInvocation(
        preparation=prepared.preparation,
        request_envelope=prepared.request_envelope,
        response_envelope=None,
        plugin_source_roots=prepared.plugin_source_roots,
        vault=prepared.vault,
        operation_binding_context=prepared.operation_binding_context,
        runtime_loading_result=runtime,
    )


def _event_context(
    *,
    request_envelope: CapabilityInvocationRequestEnvelope | None,
    child: _PresealedModelInferenceChild,
) -> ModelInvocationEventContext:
    if type(request_envelope) is not CapabilityInvocationRequestEnvelope:
        raise ValueError(_BOUND_INFERENCE_UNAVAILABLE_REASON)
    scope = child.authority_scope.payload
    return ModelInvocationEventContext(
        invocation_id=request_envelope.invocation_id,
        command_name=request_envelope.command_name,
        command_origin=request_envelope.command_origin,
        caller_plugin_id=request_envelope.caller_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        selected_provider_id=child.provider.provider_id,
        selected_provider_plugin_id=child.provider.provider_plugin_id,
        selected_model_id=scope["model"]["model_id"],
        request_schema_id=_request_schema_id(child),
        provider_class=scope["provider"]["provider_class"],
        data_egress_class=scope["data_egress"]["class"],
        connection_type_id=scope["connection"]["connection_type_id"],
        authority_scope_schema_id=child.authority_scope.schema_id,
        authority_scope_digest=child.authority_scope.digest,
    )


def _validated_provider_response(
    *,
    result: CapabilityProviderInvocationResult,
    request_schema_id: str,
) -> tuple[str, ModelInferenceResponse | None, str]:
    if type(result) is not CapabilityProviderInvocationResult:
        return "unavailable", None, "unavailable"
    if result.invocation_state in {
        "admission_denied",
        "command_denied",
        "handler_missing",
        "not_routed",
        "payload_invalid",
        "unavailable",
    }:
        return "unavailable", None, "unavailable"
    if result.invocation_state == "outcome_unknown":
        return "outcome_unknown", None, "provider_failed"
    if result.invocation_state == "response_invalid":
        return "response_invalid", None, "response_invalid"
    if result.invocation_state == "provider_failed":
        return "provider_failed", None, "provider_failed"
    if result.invocation_state != "succeeded" or result.response_envelope is None:
        return "unavailable", None, "unavailable"
    try:
        response = ModelInferenceResponse.from_payload(result.response_envelope.data)
        provider_trace = response.payload.get("provider_trace")
        request_envelope = result.request_envelope
        if provider_trace is not None and (
            type(request_envelope) is not CapabilityInvocationRequestEnvelope
            or provider_trace["provider_id"] != request_envelope.selected_provider_id
            or provider_trace["provider_plugin_id"] != request_envelope.selected_provider_plugin_id
            or provider_trace["request_schema"] != request_schema_id
            or provider_trace["response_schema"] != MODEL_INFER_RESPONSE_SCHEMA_ID
        ):
            raise ValueError
    except Exception:
        return "response_invalid", None, "response_invalid"
    return "succeeded", response, "succeeded"


def _terminal_metadata(
    result_state: str,
    *,
    provider_failure_code: str | None,
) -> dict[str, str | None]:
    if result_state == "succeeded":
        return {
            "terminal_state": "completed",
            "terminal_reason": MODEL_RESPONSE_VALID_REASON,
            "provider_error_type": None,
            "provider_error_reason": None,
            "response_error": None,
        }
    if result_state in {"provider_failed", "outcome_unknown"}:
        return {
            "terminal_state": "failed",
            "terminal_reason": MODEL_PROVIDER_FAILED_REASON,
            "provider_error_type": MODEL_PROVIDER_ERROR_TYPE,
            "provider_error_reason": provider_failure_code_or_default(provider_failure_code),
            "response_error": None,
        }
    if result_state == "response_invalid":
        return {
            "terminal_state": "response_invalid",
            "terminal_reason": MODEL_RESPONSE_CONTRACT_INVALID_REASON,
            "provider_error_type": None,
            "provider_error_reason": None,
            "response_error": MODEL_RESPONSE_ERROR_TYPE,
        }
    raise ValueError(_BOUND_INFERENCE_UNAVAILABLE_REASON)


def _inspect_outer_revalidation(
    callback: Callable[[], str | None],
) -> _CurrentInferenceChildState:
    try:
        state = callback()
    except Exception:
        return _CurrentInferenceChildState.UNAVAILABLE
    try:
        if inspect.isawaitable(state) or inspect.isgenerator(state) or inspect.isasyncgen(state):
            _close_escaped_callable_result(state)
            return _CurrentInferenceChildState.UNAVAILABLE
    except Exception:
        return _CurrentInferenceChildState.UNAVAILABLE
    if state is None:
        return _CurrentInferenceChildState.READY
    if type(state) is str and state == "authority_denied":
        return _CurrentInferenceChildState.DENIED
    return _CurrentInferenceChildState.UNAVAILABLE


def _close_escaped_callable_result(result: object) -> None:
    if inspect.isasyncgen(result):
        closer = getattr(result, "aclose", None)
        if callable(closer):
            pending_close = closer()
            close = getattr(pending_close, "close", None)
            if callable(close):
                close()
        return
    if not (inspect.isawaitable(result) or inspect.isgenerator(result)):
        return
    close = getattr(result, "close", None)
    if callable(close):
        close()


def _validate_child_evidence(child: _PresealedModelInferenceChild) -> None:
    if (
        type(child.caller_activation) is not ActivatedPluginManifestDigest
        or type(child.provider) is not ActiveCapabilityProviderDescriptor
        or type(child.provider_activation) is not ActivatedPluginManifestDigest
        or type(child.provider_contract) is not ProviderContractSidecarResult
        or type(child.authority_scope) is not ModelInferenceAuthorityScope
        or type(child.binding_context) is not ModelInferenceProviderBindingContext
    ):
        raise ValueError
    child.caller_activation.__post_init__()
    child.provider.__post_init__()
    child.provider_activation.__post_init__()
    child.provider_contract.__post_init__()
    child.authority_scope.__post_init__()
    child.binding_context.__post_init__()
    primary = child.binding_context.primary
    scope = child.authority_scope.payload
    if (
        child.caller_activation.runtime_artifact_revision is None
        or child.provider.capability_name != MODEL_INFER_CAPABILITY_NAME
        or child.provider.risk_class is not RiskClass.HIGH
        or child.provider_activation.plugin_id != child.provider.provider_plugin_id
        or child.provider_activation.runtime_artifact_revision is None
        or child.provider_contract.provider_id != child.provider.provider_id
        or child.provider_contract.provider_plugin_id != child.provider.provider_plugin_id
        or child.provider_contract.capability_name != MODEL_INFER_CAPABILITY_NAME
        or child.provider_contract.activated_manifest_digest
        != child.provider_activation.manifest_digest
        or child.provider_contract.runtime_artifact_revision
        != child.provider_activation.runtime_artifact_revision
        or child.provider_contract.steward_plugin_id != MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID
        or (
            child.provider_contract.contract_id,
            child.provider_contract.contract_digest,
        )
        not in {
            (MODEL_INFER_CONTRACT_ID, MODEL_INFER_CONTRACT_DIGEST),
            (MODEL_INFER_CONTEXTUAL_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST),
        }
        or type(primary) is not ModelInferenceProviderBindingContextBinding
        or primary.role != MODEL_INFER_PRIMARY_PROVIDER_ROLE
        or primary.provider_id != child.provider.provider_id
        or primary.provider_plugin_id != child.provider.provider_plugin_id
        or primary.capability_name != MODEL_INFER_CAPABILITY_NAME
        or primary.risk_class != RiskClass.HIGH.value
        or child.binding_context.downstream_required
        or child.binding_context.execution_profile is not None
        or child.binding_context.downstream is not None
        or child.binding_context.bindings != (primary,)
        or child.binding_context.binding_digest
        != model_inference_binding_context_digest(child.binding_context)
        or scope["provider"]["provider_id"] != child.provider.provider_id
        or scope["provider"]["provider_plugin_id"] != child.provider.provider_plugin_id
        or scope["provider"]["provider_class"] == PROVIDER_CLASS_COMPOSITE_MODEL
        or scope["data_egress"]["class"] == DATA_EGRESS_CLASS_DELEGATED
    ):
        raise ValueError


def _is_contextual_child(child: _PresealedModelInferenceChild) -> bool:
    return (
        child.provider_contract.contract_id,
        child.provider_contract.contract_digest,
    ) == (MODEL_INFER_CONTEXTUAL_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST)


def _request_schema_id(child: _PresealedModelInferenceChild) -> str:
    return (
        MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
        if _is_contextual_child(child)
        else MODEL_INFER_REQUEST_SCHEMA_ID
    )


def _validate_child(child: _PresealedModelInferenceChild) -> None:
    if type(child) is not _PresealedModelInferenceChild:
        raise ValueError
    child.__post_init__()


def _require_source_roots(plugin_source_roots: tuple[Path, ...]) -> tuple[Path, ...]:
    if type(plugin_source_roots) is not tuple or any(
        not isinstance(root, Path) for root in plugin_source_roots
    ):
        raise ValueError
    return tuple(Path(root) for root in plugin_source_roots)


def _bound_result_with_trace(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    state: str,
    response: ModelInferenceResponse | None = None,
    trace_state: str | None = None,
    provider_failure_code: str | None = None,
) -> _BoundModelInferenceInvocationResult:
    _attempt_generic_trace(
        prepared=prepared,
        state=state if trace_state is None else trace_state,
        provider_failure_code=provider_failure_code,
    )
    return _bound_result(state, response=response)


def _attempt_generic_trace(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    state: str,
    provider_failure_code: str | None,
) -> None:
    try:
        trace_state, trace_reason, provider_error_type, provider_error_reason, response_error = (
            _generic_trace_metadata(
                state,
                provider_failure_code=provider_failure_code,
            )
        )
        preparation = prepared.preparation
        result = CapabilityProviderInvocationResult(
            app_home=preparation.app_home,
            command_name=preparation.command_name,
            command_origin=preparation.command_origin,
            command_allowed=preparation.command_allowed,
            command_reason=preparation.command_reason,
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=preparation.capability_name,
            requested_provider_id=preparation.requested_provider_id,
            invocation_state=trace_state,
            invocation_reason=trace_reason,
            preparation=preparation,
            request_envelope=prepared.request_envelope,
            response_envelope=None,
            provider_error_type=provider_error_type,
            provider_error_reason=provider_error_reason,
            response_error=response_error,
        )
        trace_capability_provider_invocation_result(result)
    except Exception:
        return


def _generic_trace_metadata(
    state: str,
    *,
    provider_failure_code: str | None,
) -> tuple[str, str, str | None, str | None, str | None]:
    if state == "succeeded":
        return "succeeded", CAPABILITY_INVOCATION_SUCCEEDED_REASON, None, None, None
    if state in {"provider_failed", "outcome_unknown"}:
        return (
            "provider_failed",
            CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
            CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
            provider_failure_code_or_default(provider_failure_code),
            None,
        )
    if state == "response_invalid":
        return (
            "response_invalid",
            CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
            None,
            None,
            CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
        )
    raise ValueError(_BOUND_INFERENCE_UNAVAILABLE_REASON)


def _bound_result(
    state: str,
    *,
    response: ModelInferenceResponse | None = None,
) -> _BoundModelInferenceInvocationResult:
    return _BoundModelInferenceInvocationResult(
        invocation_state=state,
        invocation_reason=_BOUND_RESULT_REASONS[state],
        response=response,
    )
