from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ProviderContractSidecarResult,
)
from branespace.app.services.governance.capabilities.invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.capabilities.provider_failures import provider_failure_code_or_default
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_REQUEST_SCHEMA_VERSION,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
    MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID,
    MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID,
    ModelInferenceRequest,
    ModelInferenceResponse,
    ModelInferenceStructuredRequest,
    ModelInferenceStructuredResponse,
    selected_model_id,
    validate_model_infer_structured_result,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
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
    MODEL_RESULT_MAX_OUTPUT_TOKENS_REASON,
    MODEL_RESULT_PROVIDER_STOPPED_REASON,
    MODEL_RESULT_REFUSED_REASON,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor

from .bindings import (
    MODEL_INFER_PRIMARY_PROVIDER_ROLE,
    ModelInferenceProviderBindingContext,
    ModelInferenceProviderBindingContextBinding,
    model_inference_binding_context_digest,
)
from .invocation_events import ModelInvocationEventContext

if TYPE_CHECKING:
    from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult

    from .bound_invocations import _PresealedModelInferenceChild

__all__: tuple[str, ...] = ()

_BOUND_CONTRACTS = {
    (MODEL_INFER_CONTRACT_ID, MODEL_INFER_CONTRACT_DIGEST): MODEL_INFER_REQUEST_SCHEMA_ID,
    (
        MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
        MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    ): MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
    (
        MODEL_INFER_STRUCTURED_CONTRACT_ID,
        MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    ): MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID,
}
_NONCOMPLETE_REASONS = {
    "max_output_tokens": MODEL_RESULT_MAX_OUTPUT_TOKENS_REASON,
    "provider_stopped": MODEL_RESULT_PROVIDER_STOPPED_REASON,
    "refused": MODEL_RESULT_REFUSED_REASON,
}


def _host_authored_request(
    *,
    child: _PresealedModelInferenceChild,
    text_inputs: tuple[str, ...],
    artifact_inputs: tuple[object, ...] = (),
    max_output_tokens: int | None,
    structured_result: tuple[str, int] | None = None,
) -> ModelInferenceRequest | ContextualModelInferenceRequest | ModelInferenceStructuredRequest:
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
    structured = _request_schema_id(child) == MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID
    if structured != (structured_result is not None):
        raise ValueError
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
    if structured_result is not None:
        payload["result_schema"] = {
            "schema_language": "model.result_schema.v1",
            "schema_canonical_json": structured_result[0],
            "max_result_bytes": structured_result[1],
        }
        request = ModelInferenceStructuredRequest.from_payload(payload)
    else:
        request = (
            ContextualModelInferenceRequest.from_payload(payload)
            if contextual
            else ModelInferenceRequest.from_payload(payload)
        )
    if selected_model_id(request.payload) != model_id:
        raise ValueError
    return request


def _validated_provider_response(
    *,
    result: CapabilityProviderInvocationResult,
    request_schema_id: str,
    request: ModelInferenceRequest
    | ContextualModelInferenceRequest
    | ModelInferenceStructuredRequest,
) -> tuple[str, ModelInferenceResponse | ModelInferenceStructuredResponse | None, str]:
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
        if type(request) is ModelInferenceStructuredRequest:
            if (
                type(result.request_envelope) is not CapabilityInvocationRequestEnvelope
                or result.request_envelope.payload != request.payload
            ):
                raise ValueError
            response = validate_model_infer_structured_result(
                request,
                ModelInferenceStructuredResponse.from_payload(result.response_envelope.data),
            )
        else:
            response = ModelInferenceResponse.from_payload(result.response_envelope.data)
        provider_trace = response.payload.get("provider_trace")
        request_envelope = result.request_envelope
        if provider_trace is not None and (
            type(request_envelope) is not CapabilityInvocationRequestEnvelope
            or provider_trace["provider_id"] != request_envelope.selected_provider_id
            or provider_trace["provider_plugin_id"] != request_envelope.selected_provider_plugin_id
            or provider_trace["request_schema"] != request_schema_id
            or provider_trace["response_schema"] != _response_schema_id(request_schema_id)
        ):
            raise ValueError
    except Exception:
        return "response_invalid", None, "response_invalid"
    if type(response) is ModelInferenceStructuredResponse and response.outcome != "complete":
        return response.outcome, None, "succeeded"
    return "succeeded", response, "succeeded"


def _terminal_metadata(
    result_state: str,
    *,
    provider_failure_code: str | None,
) -> dict[str, str | None]:
    if result_state in _NONCOMPLETE_REASONS:
        return {
            "terminal_state": "failed",
            "terminal_reason": _NONCOMPLETE_REASONS[result_state],
            "provider_error_type": None,
            "provider_error_reason": None,
            "response_error": None,
        }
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
    raise ValueError("Bound model inference unavailable.")


def _is_contextual_child(child: _PresealedModelInferenceChild) -> bool:
    return (
        child.provider_contract.contract_id,
        child.provider_contract.contract_digest,
    ) == (MODEL_INFER_CONTEXTUAL_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST)


def _request_schema_id(child: _PresealedModelInferenceChild) -> str:
    return _BOUND_CONTRACTS[
        (child.provider_contract.contract_id, child.provider_contract.contract_digest)
    ]


def _response_schema_id(request_schema_id: str) -> str:
    return (
        MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID
        if request_schema_id == MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID
        else MODEL_INFER_RESPONSE_SCHEMA_ID
    )


def _typed_bound_request(
    envelope: CapabilityInvocationRequestEnvelope, runtime: PluginRuntimeLoadingResult
):
    payload = envelope.payload
    if "result_schema" in payload:
        matches = tuple(
            sidecar
            for sidecar in runtime.provider_contract_sidecars
            if sidecar.provider_id == envelope.selected_provider_id
            and sidecar.provider_plugin_id == envelope.selected_provider_plugin_id
            and sidecar.capability_name == MODEL_INFER_CAPABILITY_NAME
            and sidecar.steward_plugin_id == MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID
            and sidecar.contract_id == MODEL_INFER_STRUCTURED_CONTRACT_ID
            and sidecar.contract_digest == MODEL_INFER_STRUCTURED_CONTRACT_DIGEST
        )
        if len(matches) != 1:
            raise ValueError
        return ModelInferenceStructuredRequest.from_payload(payload)
    return (
        ContextualModelInferenceRequest.from_payload(payload)
        if any(
            isinstance(block, Mapping) and block.get("type") == "artifact"
            for block in payload.get("input", ())
        )
        else ModelInferenceRequest.from_payload(payload)
    )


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
        not in _BOUND_CONTRACTS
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


_BOUND_INFERENCE_SUCCEEDED_REASON = "Bound model inference succeeded."
_BOUND_INFERENCE_AUTHORITY_DENIED_REASON = "Bound model inference authority denied."
_BOUND_INFERENCE_UNAVAILABLE_REASON = "Bound model inference unavailable."
_BOUND_INFERENCE_REQUEST_INVALID_REASON = "Bound model inference request invalid."
_BOUND_INFERENCE_PROVIDER_FAILED_REASON = "Bound model inference provider failed."
_BOUND_INFERENCE_RESPONSE_INVALID_REASON = "Bound model inference response invalid."
_BOUND_INFERENCE_OUTCOME_UNKNOWN_REASON = "Bound model inference outcome is unknown."

_BOUND_RESULT_REASONS = {
    "max_output_tokens": "Bound model inference reached its output limit.",
    "provider_stopped": "Bound model inference stopped before completion.",
    "refused": "Bound model inference was refused.",
    "succeeded": _BOUND_INFERENCE_SUCCEEDED_REASON,
    "authority_denied": _BOUND_INFERENCE_AUTHORITY_DENIED_REASON,
    "unavailable": _BOUND_INFERENCE_UNAVAILABLE_REASON,
    "request_invalid": _BOUND_INFERENCE_REQUEST_INVALID_REASON,
    "provider_failed": _BOUND_INFERENCE_PROVIDER_FAILED_REASON,
    "response_invalid": _BOUND_INFERENCE_RESPONSE_INVALID_REASON,
    "outcome_unknown": _BOUND_INFERENCE_OUTCOME_UNKNOWN_REASON,
}


@dataclass(frozen=True, slots=True, repr=False)
class _BoundModelInferenceInvocationResult:
    invocation_state: str
    invocation_reason: str
    response: ModelInferenceResponse | ModelInferenceStructuredResponse | None = field(repr=False)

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
                and (
                    type(self.response)
                    not in (ModelInferenceResponse, ModelInferenceStructuredResponse)
                    or (
                        type(self.response) is ModelInferenceStructuredResponse
                        and self.response.outcome != "complete"
                    )
                )
            )
            or (self.invocation_state != "succeeded" and self.response is not None)
        ):
            raise ValueError(_BOUND_INFERENCE_UNAVAILABLE_REASON)


def _prepared_child_invocation(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    runtime: PluginRuntimeLoadingResult | None,
    child: _PresealedModelInferenceChild,
    request: ModelInferenceRequest
    | ContextualModelInferenceRequest
    | ModelInferenceStructuredRequest,
    command_origin: str,
    vault: SecretVault | None,
    invocation_id: str | None = None,
) -> PreparedCapabilityProviderInvocation:
    request_envelope = CapabilityInvocationRequestEnvelope(
        invocation_id=_child_invocation_id(invocation_id),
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
        command_reason="bound child model inference parent authority retained",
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
        _storage_provider=runtime._publication_metadata.storage_provider,
        _native_stats_repository=runtime._publication_metadata.native_stats_repository,
    )


def _child_invocation_id(value: str | None) -> str:
    if value is None:
        return str(uuid4())
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except ValueError:
        raise ValueError(_BOUND_INFERENCE_UNAVAILABLE_REASON) from None
    return value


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


class _BoundInferenceRejected(Exception):
    def __init__(self, state):
        self.state = state
        super().__init__(state)
