"""Sealed embedding child values shared by text and multimodal execution."""

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _PublishedRuntimeParticipant,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    PreparedCapabilityProviderInvocation,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    CapabilityProviderFailureCode,
    provider_failure_code_or_default,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_QUERY_PURPOSE,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    ModelEmbeddingResponse,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
    ModelMultimodalProjectionAuthorityScope,
)
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_AUTHORITY_DENIED_REASON,
    MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
    MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
    MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MODEL_EMBEDDING_RESPONSE_CONTRACT_INVALID_REASON,
    MODEL_EMBEDDING_RESPONSE_ERROR_TYPE,
    MODEL_EMBEDDING_RESPONSE_VALID_REASON,
    MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
)
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingResponse,
)

from .binding_evidence import ModelEmbeddingOperationBindingContext
from .multimodal_binding import MultimodalEmbeddingTargetBinding

_BOUND_EMBEDDING_SUCCEEDED_REASON = "Bound model embedding succeeded."
_BOUND_EMBEDDING_AUTHORITY_DENIED_REASON = "Bound model embedding authority denied."
_BOUND_EMBEDDING_UNAVAILABLE_REASON = "Bound model embedding unavailable."
_BOUND_EMBEDDING_REQUEST_INVALID_REASON = "Bound model embedding request invalid."
_BOUND_EMBEDDING_PROVIDER_FAILED_REASON = "Bound model embedding provider failed."
_BOUND_EMBEDDING_RESPONSE_INVALID_REASON = "Bound model embedding response invalid."
_BOUND_EMBEDDING_OUTCOME_UNKNOWN_REASON = "Bound model embedding outcome is unknown."

_BOUND_RESULT_REASONS = {
    "succeeded": _BOUND_EMBEDDING_SUCCEEDED_REASON,
    "authority_denied": _BOUND_EMBEDDING_AUTHORITY_DENIED_REASON,
    "unavailable": _BOUND_EMBEDDING_UNAVAILABLE_REASON,
    "request_invalid": _BOUND_EMBEDDING_REQUEST_INVALID_REASON,
    "provider_failed": _BOUND_EMBEDDING_PROVIDER_FAILED_REASON,
    "response_invalid": _BOUND_EMBEDDING_RESPONSE_INVALID_REASON,
    "outcome_unknown": _BOUND_EMBEDDING_OUTCOME_UNKNOWN_REASON,
}
_BOUND_PURPOSES = (MODEL_EMBED_QUERY_PURPOSE, MODEL_EMBED_DOCUMENT_PURPOSE)


class _CurrentEmbeddingChildState(StrEnum):
    READY = "ready"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _PresealedModelEmbeddingChild:
    """Exact content-free model-native child evidence for one parent operation."""

    binding: ModelEmbeddingOperationBindingContext | MultimodalEmbeddingTargetBinding = field(
        repr=False
    )
    authority_scope: ModelEmbeddingAuthorityScope | ModelMultimodalProjectionAuthorityScope = field(
        repr=False
    )
    purpose: str

    def __post_init__(self) -> None:
        try:
            if (
                type(self.binding)
                not in (ModelEmbeddingOperationBindingContext, MultimodalEmbeddingTargetBinding)
                or type(self.authority_scope)
                not in (ModelEmbeddingAuthorityScope, ModelMultimodalProjectionAuthorityScope)
                or type(self.purpose) is not str
                or self.purpose not in _BOUND_PURPOSES
                or self.binding.capability_name != MODEL_EMBED_CAPABILITY_NAME
                or self.binding.risk_class != MODEL_EMBED_REQUIRED_RISK_CLASS.value
                or _scope_from_binding(self.binding) != self.authority_scope
            ):
                raise ValueError
        except Exception:
            raise ValueError(_BOUND_EMBEDDING_UNAVAILABLE_REASON) from None


class _AcknowledgedSourceRefusal(StrEnum):
    INELIGIBLE = "relevance projection operation is no longer current"


_CLEAN_PARENT_REFUSAL = _AcknowledgedSourceRefusal.INELIGIBLE
_NO_ENTRY_SEAL = object()


@dataclass(frozen=True, slots=True, repr=False)
class _EmbeddingNoEntryProof:
    """Ephemeral exact child evidence, released only by its acknowledged owner."""

    invocation_id: str
    binding_digest: str
    history: object = field(repr=False)
    seal: object = field(repr=False)

    def __post_init__(self):
        if self.seal is not _NO_ENTRY_SEAL:
            raise ValueError("Embedding non-entry proof is unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class _BoundModelEmbeddingInvocationResult:
    invocation_state: str
    invocation_reason: str
    response: ModelEmbeddingResponse | ModelMultimodalEmbeddingResponse | None = field(repr=False)
    no_entry: _EmbeddingNoEntryProof | None = field(default=None, repr=False)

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
                and type(self.response)
                not in (ModelEmbeddingResponse, ModelMultimodalEmbeddingResponse)
            )
            or (self.invocation_state != "succeeded" and self.response is not None)
            or (
                self.no_entry is not None
                and (
                    type(self.no_entry) is not _EmbeddingNoEntryProof
                    or self.invocation_state != "unavailable"
                )
            )
        ):
            raise ValueError(_BOUND_EMBEDDING_UNAVAILABLE_REASON)


@dataclass(frozen=True, slots=True, repr=False)
class _CurrentEmbeddingChild:
    state: _CurrentEmbeddingChildState
    runtime: PluginRuntimeLoadingResult | None = field(default=None, repr=False)
    _publication: _PublishedRuntimeParticipant | None = field(default=None, repr=False)
    _child: object | None = field(default=None, repr=False)
    _binding_seal: object | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.state) is not _CurrentEmbeddingChildState
            or (
                self.state is _CurrentEmbeddingChildState.READY
                and type(self.runtime) is not PluginRuntimeLoadingResult
            )
            or (self.state is not _CurrentEmbeddingChildState.READY and self.runtime is not None)
        ):
            raise ValueError(_BOUND_EMBEDDING_UNAVAILABLE_REASON)


def _scope_from_binding(
    binding: ModelEmbeddingOperationBindingContext | MultimodalEmbeddingTargetBinding,
) -> ModelEmbeddingAuthorityScope | ModelMultimodalProjectionAuthorityScope:
    if type(binding) is MultimodalEmbeddingTargetBinding:
        return ModelMultimodalProjectionAuthorityScope.from_binding_payload(binding.payload)
    return ModelEmbeddingAuthorityScope.from_parts(
        provider_id=binding.provider_id,
        provider_plugin_id=binding.provider_plugin_id,
        provider_class=binding.provider_class,
        model_id=binding.model_id,
        vector_space_digest=binding.vector_space_digest,
        data_egress_class=binding.data_egress_class,
        connection_type_id=binding.connection_type_id,
    )


def _terminal_metadata(result_state: str) -> dict[str, str | None]:
    if result_state == "succeeded":
        return {
            "terminal_state": "completed",
            "terminal_reason": MODEL_EMBEDDING_RESPONSE_VALID_REASON,
            "provider_error_type": None,
            "provider_error_reason": None,
            "response_error": None,
        }
    if result_state == "outcome_unknown":
        return {
            "terminal_state": "failed",
            "terminal_reason": MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            "provider_error_type": MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
            "provider_error_reason": MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            "response_error": None,
        }
    if result_state == "response_invalid":
        return {
            "terminal_state": "response_invalid",
            "terminal_reason": MODEL_EMBEDDING_RESPONSE_CONTRACT_INVALID_REASON,
            "provider_error_type": None,
            "provider_error_reason": None,
            "response_error": MODEL_EMBEDDING_RESPONSE_ERROR_TYPE,
        }
    if result_state == "unavailable":
        return {
            "terminal_state": "failed",
            "terminal_reason": MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
            "provider_error_type": None,
            "provider_error_reason": None,
            "response_error": None,
        }
    return {
        "terminal_state": "failed",
        "terminal_reason": MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
        "provider_error_type": MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
        "provider_error_reason": MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
        "response_error": None,
    }


def _validate_child(child: _PresealedModelEmbeddingChild) -> None:
    if type(child) is not _PresealedModelEmbeddingChild:
        raise ValueError
    child.__post_init__()


def _generic_trace_metadata(
    state: str,
    *,
    provider_failure_code: str | None,
) -> tuple[str, str, str | None, str | None, str | None]:
    if state == "succeeded":
        return "succeeded", CAPABILITY_INVOCATION_SUCCEEDED_REASON, None, None, None
    if state == "authority_denied":
        return "admission_denied", MODEL_EMBEDDING_AUTHORITY_DENIED_REASON, None, None, None
    if state == "unavailable":
        return "unavailable", MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON, None, None, None
    if state == "provider_failed":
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
            MODEL_EMBEDDING_RESPONSE_CONTRACT_INVALID_REASON,
            None,
            None,
            MODEL_EMBEDDING_RESPONSE_ERROR_TYPE,
        )
    if state == "outcome_unknown":
        return (
            "outcome_unknown",
            MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
            CapabilityProviderFailureCode.PROVIDER_FAILED.value,
            None,
        )
    if state == "provider_outcome_unknown":
        return (
            "provider_failed",
            MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
            provider_failure_code_or_default(provider_failure_code),
            None,
        )
    raise ValueError(_BOUND_EMBEDDING_UNAVAILABLE_REASON)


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
        _storage_provider=prepared._storage_provider,
        _native_stats_repository=prepared._native_stats_repository,
    )


def _require_source_roots(plugin_source_roots: tuple[Path, ...]) -> tuple[Path, ...]:
    if type(plugin_source_roots) is not tuple or any(
        not isinstance(root, Path) for root in plugin_source_roots
    ):
        raise ValueError
    return tuple(Path(root) for root in plugin_source_roots)


def _bound_result(
    state: str,
    *,
    response: ModelEmbeddingResponse | None = None,
    no_entry=None,
) -> _BoundModelEmbeddingInvocationResult:
    return _BoundModelEmbeddingInvocationResult(
        invocation_state=state,
        invocation_reason=_BOUND_RESULT_REASONS[state],
        response=response,
        no_entry=no_entry,
    )
