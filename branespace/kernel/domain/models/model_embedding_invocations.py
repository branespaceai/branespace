from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractReference,
)
from branespace.kernel.domain.capabilities.contract_encoding import (
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractDeclarationValidationError,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_BINDING_SCHEMA_ID,
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_INVOKE_COMMAND_NAME,
    MODEL_EMBED_REQUEST_SCHEMA_ID,
    MODEL_EMBED_RESPONSE_SCHEMA_ID,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelEmbeddingAuthorityScope,
    ModelEmbeddingAuthorityValidationError,
)
from branespace.kernel.domain.substrate.events import (
    EventValidationError,
    validate_payload,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.substrate.secrets import is_raw_secret_shaped_scalar

MODEL_EMBEDDING_EVENT_SOURCE = "kernel.model.embedding"
MODEL_EMBEDDING_SCHEMA_VERSION = 1
MODEL_EMBEDDING_STARTED_EVENT_TYPE = "kernel.model.embedding.started"
MODEL_EMBEDDING_COMPLETED_EVENT_TYPE = "kernel.model.embedding.completed"
MODEL_EMBEDDING_FAILED_EVENT_TYPE = "kernel.model.embedding.failed"
MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE = "kernel.model.embedding.response_invalid"
MODEL_EMBEDDING_TERMINAL_STATES = frozenset(("completed", "failed", "response_invalid"))

MODEL_EMBEDDING_INVOCATION_RECORD_FAILED_REASON = "model_embedding_invocation_record_failed"
MODEL_EMBEDDING_STARTED_OUTCOME_UNKNOWN_REASON = "model_embedding_started_outcome_unknown"
MODEL_EMBEDDING_TERMINAL_OUTCOME_UNKNOWN_REASON = "model_embedding_terminal_outcome_unknown"
MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON = (
    "model_embedding_authority_revalidation_unavailable"
)
MODEL_EMBEDDING_RESPONSE_VALID_REASON = "model_embedding_response_valid"
MODEL_EMBEDDING_PROVIDER_FAILED_REASON = "model_embedding_provider_failed"
MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON = "model_embedding_provider_outcome_unknown"
MODEL_EMBEDDING_AUTHORITY_DENIED_REASON = "model_embedding_authority_denied"
MODEL_EMBEDDING_RESPONSE_CONTRACT_INVALID_REASON = "model_embedding_response_contract_invalid"
MODEL_EMBEDDING_PROVIDER_ERROR_TYPE = "provider_error"
MODEL_EMBEDDING_RESPONSE_ERROR_TYPE = "response_error"

_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_SECRET_REF_NAMESPACES = frozenset(("os", "env", "dotenv", "local"))

MODEL_EMBEDDING_STARTED_PAYLOAD_FIELDS = frozenset(
    {
        "schema_version",
        "invocation_id",
        "command_name",
        "command_origin",
        "caller_plugin_id",
        "capability_name",
        "selected_provider_id",
        "selected_provider_plugin_id",
        "selected_model_id",
        "request_schema_id",
        "response_schema_id",
        "provider_class",
        "data_egress_class",
        "connection_type_id",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "binding_schema_id",
        "binding_digest",
        "vector_space_schema_id",
        "vector_space_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
        "payload_persisted",
        "response_data_persisted",
    }
)
MODEL_EMBEDDING_TERMINAL_PAYLOAD_FIELDS = frozenset(
    (MODEL_EMBEDDING_STARTED_PAYLOAD_FIELDS - {"command_name", "command_origin"})
    | {
        "terminal_state",
        "terminal_reason",
        "provider_error_type",
        "provider_error_reason",
        "response_error",
        "usage_summary",
        "provider_trace_summary",
    }
)

_COMPLETED_TERMINAL_METADATA = (
    "completed",
    MODEL_EMBEDDING_RESPONSE_VALID_REASON,
    None,
    None,
    None,
)
_PROVIDER_FAILED_TERMINAL_METADATA = (
    "failed",
    MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
    MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
    MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
    None,
)
_PROVIDER_OUTCOME_UNKNOWN_TERMINAL_METADATA = (
    "failed",
    MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
    MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
    None,
)
_AUTHORITY_DENIED_TERMINAL_METADATA = (
    "failed",
    MODEL_EMBEDDING_AUTHORITY_DENIED_REASON,
    None,
    None,
    None,
)
_REVALIDATION_UNAVAILABLE_TERMINAL_METADATA = (
    "failed",
    MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
    None,
    None,
    None,
)
_RESPONSE_INVALID_TERMINAL_METADATA = (
    "response_invalid",
    MODEL_EMBEDDING_RESPONSE_CONTRACT_INVALID_REASON,
    None,
    None,
    MODEL_EMBEDDING_RESPONSE_ERROR_TYPE,
)
MODEL_EMBEDDING_TERMINAL_METADATA = frozenset(
    (
        _COMPLETED_TERMINAL_METADATA,
        _PROVIDER_FAILED_TERMINAL_METADATA,
        _PROVIDER_OUTCOME_UNKNOWN_TERMINAL_METADATA,
        _AUTHORITY_DENIED_TERMINAL_METADATA,
        _REVALIDATION_UNAVAILABLE_TERMINAL_METADATA,
        _RESPONSE_INVALID_TERMINAL_METADATA,
    )
)


class ModelEmbeddingInvocationValidationError(ValueError):
    """Raised when a model-embedding fact violates its closed schema."""


def model_embedding_started_payload(
    *,
    invocation_id: str,
    command_name: str,
    command_origin: str,
    caller_plugin_id: str,
    capability_name: str,
    selected_provider_id: str,
    selected_provider_plugin_id: str,
    selected_model_id: str,
    request_schema_id: str,
    response_schema_id: str,
    provider_class: str,
    data_egress_class: str,
    connection_type_id: str | None,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    activated_manifest_digest: str,
    runtime_artifact_revision: str,
    binding_schema_id: str,
    binding_digest: str,
    vector_space_schema_id: str,
    vector_space_digest: str,
    authority_scope_schema_id: str,
    authority_scope_digest: str,
    payload_persisted: bool,
    response_data_persisted: bool,
) -> Mapping[str, Any]:
    _require_not_persisted("payload_persisted", payload_persisted)
    _require_not_persisted("response_data_persisted", response_data_persisted)
    payload = {
        "schema_version": MODEL_EMBEDDING_SCHEMA_VERSION,
        "invocation_id": _required_text("invocation_id", invocation_id),
        "command_name": _required_text("command_name", command_name),
        "command_origin": _required_text("command_origin", command_origin),
        "caller_plugin_id": _required_text("caller_plugin_id", caller_plugin_id),
        "capability_name": _required_text("capability_name", capability_name),
        "selected_provider_id": _required_text("selected_provider_id", selected_provider_id),
        "selected_provider_plugin_id": _required_text(
            "selected_provider_plugin_id",
            selected_provider_plugin_id,
        ),
        "selected_model_id": _required_text("selected_model_id", selected_model_id),
        "request_schema_id": _required_text("request_schema_id", request_schema_id),
        "response_schema_id": _required_text("response_schema_id", response_schema_id),
        "provider_class": _required_text("provider_class", provider_class),
        "data_egress_class": _required_text("data_egress_class", data_egress_class),
        "connection_type_id": _optional_text("connection_type_id", connection_type_id),
        "contract_steward_plugin_id": _required_text(
            "contract_steward_plugin_id",
            contract_steward_plugin_id,
        ),
        "contract_id": _required_text("contract_id", contract_id),
        "contract_digest": _required_text("contract_digest", contract_digest),
        "activated_manifest_digest": _required_text(
            "activated_manifest_digest",
            activated_manifest_digest,
        ),
        "runtime_artifact_revision": _required_text(
            "runtime_artifact_revision",
            runtime_artifact_revision,
        ),
        "binding_schema_id": _required_text("binding_schema_id", binding_schema_id),
        "binding_digest": _required_text("binding_digest", binding_digest),
        "vector_space_schema_id": _required_text(
            "vector_space_schema_id",
            vector_space_schema_id,
        ),
        "vector_space_digest": _required_text("vector_space_digest", vector_space_digest),
        "authority_scope_schema_id": _required_text(
            "authority_scope_schema_id",
            authority_scope_schema_id,
        ),
        "authority_scope_digest": _required_text(
            "authority_scope_digest",
            authority_scope_digest,
        ),
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    _validate_started_invariants(payload)
    _validate_safe_metadata(payload)
    _validate_event_payload(payload)
    return freeze_json_like(payload)


def model_embedding_terminal_payload(
    *,
    invocation_id: str,
    caller_plugin_id: str,
    capability_name: str,
    selected_provider_id: str,
    selected_provider_plugin_id: str,
    selected_model_id: str,
    request_schema_id: str,
    response_schema_id: str,
    provider_class: str,
    data_egress_class: str,
    connection_type_id: str | None,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    activated_manifest_digest: str,
    runtime_artifact_revision: str,
    binding_schema_id: str,
    binding_digest: str,
    vector_space_schema_id: str,
    vector_space_digest: str,
    authority_scope_schema_id: str,
    authority_scope_digest: str,
    terminal_state: str,
    terminal_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
    usage_summary: Mapping[str, Any],
    provider_trace_summary: Mapping[str, Any],
    payload_persisted: bool,
    response_data_persisted: bool,
) -> Mapping[str, Any]:
    terminal_metadata = (
        _required_text("terminal_state", terminal_state),
        _required_text("terminal_reason", terminal_reason),
        _optional_text("provider_error_type", provider_error_type),
        _optional_text("provider_error_reason", provider_error_reason),
        _optional_text("response_error", response_error),
    )
    if terminal_metadata not in MODEL_EMBEDDING_TERMINAL_METADATA:
        raise ModelEmbeddingInvocationValidationError(
            "terminal metadata is not an accepted model-embedding outcome."
        )
    _require_empty_summary("usage_summary", usage_summary)
    _require_empty_summary("provider_trace_summary", provider_trace_summary)
    _require_not_persisted("payload_persisted", payload_persisted)
    _require_not_persisted("response_data_persisted", response_data_persisted)

    payload = _identity_payload(
        invocation_id=invocation_id,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        selected_provider_id=selected_provider_id,
        selected_provider_plugin_id=selected_provider_plugin_id,
        selected_model_id=selected_model_id,
        request_schema_id=request_schema_id,
        response_schema_id=response_schema_id,
        provider_class=provider_class,
        data_egress_class=data_egress_class,
        connection_type_id=connection_type_id,
        contract_steward_plugin_id=contract_steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
        binding_schema_id=binding_schema_id,
        binding_digest=binding_digest,
        vector_space_schema_id=vector_space_schema_id,
        vector_space_digest=vector_space_digest,
        authority_scope_schema_id=authority_scope_schema_id,
        authority_scope_digest=authority_scope_digest,
    )
    payload["schema_version"] = MODEL_EMBEDDING_SCHEMA_VERSION
    payload["payload_persisted"] = False
    payload["response_data_persisted"] = False
    payload.update(
        {
            "terminal_state": terminal_metadata[0],
            "terminal_reason": terminal_metadata[1],
            "provider_error_type": terminal_metadata[2],
            "provider_error_reason": terminal_metadata[3],
            "response_error": terminal_metadata[4],
            "usage_summary": {},
            "provider_trace_summary": {},
        }
    )
    _validate_identity_invariants(payload)
    _validate_safe_metadata(payload)
    _validate_event_payload(payload)
    return freeze_json_like(payload)


def parse_model_embedding_started_payload(
    payload: Mapping[str, Any],
) -> Mapping[str, Any]:
    _require_mapping_payload(payload, "started payload")
    if frozenset(payload) != MODEL_EMBEDDING_STARTED_PAYLOAD_FIELDS:
        raise ModelEmbeddingInvocationValidationError("started payload fields do not match schema.")
    _require_schema_version(payload["schema_version"])
    return model_embedding_started_payload(
        invocation_id=payload["invocation_id"],
        command_name=payload["command_name"],
        command_origin=payload["command_origin"],
        caller_plugin_id=payload["caller_plugin_id"],
        capability_name=payload["capability_name"],
        selected_provider_id=payload["selected_provider_id"],
        selected_provider_plugin_id=payload["selected_provider_plugin_id"],
        selected_model_id=payload["selected_model_id"],
        request_schema_id=payload["request_schema_id"],
        response_schema_id=payload["response_schema_id"],
        provider_class=payload["provider_class"],
        data_egress_class=payload["data_egress_class"],
        connection_type_id=payload["connection_type_id"],
        contract_steward_plugin_id=payload["contract_steward_plugin_id"],
        contract_id=payload["contract_id"],
        contract_digest=payload["contract_digest"],
        activated_manifest_digest=payload["activated_manifest_digest"],
        runtime_artifact_revision=payload["runtime_artifact_revision"],
        binding_schema_id=payload["binding_schema_id"],
        binding_digest=payload["binding_digest"],
        vector_space_schema_id=payload["vector_space_schema_id"],
        vector_space_digest=payload["vector_space_digest"],
        authority_scope_schema_id=payload["authority_scope_schema_id"],
        authority_scope_digest=payload["authority_scope_digest"],
        payload_persisted=payload["payload_persisted"],
        response_data_persisted=payload["response_data_persisted"],
    )


def parse_model_embedding_terminal_payload(
    payload: Mapping[str, Any],
) -> Mapping[str, Any]:
    _require_mapping_payload(payload, "terminal payload")
    if frozenset(payload) != MODEL_EMBEDDING_TERMINAL_PAYLOAD_FIELDS:
        raise ModelEmbeddingInvocationValidationError(
            "terminal payload fields do not match schema."
        )
    _require_schema_version(payload["schema_version"])
    return model_embedding_terminal_payload(
        invocation_id=payload["invocation_id"],
        caller_plugin_id=payload["caller_plugin_id"],
        capability_name=payload["capability_name"],
        selected_provider_id=payload["selected_provider_id"],
        selected_provider_plugin_id=payload["selected_provider_plugin_id"],
        selected_model_id=payload["selected_model_id"],
        request_schema_id=payload["request_schema_id"],
        response_schema_id=payload["response_schema_id"],
        provider_class=payload["provider_class"],
        data_egress_class=payload["data_egress_class"],
        connection_type_id=payload["connection_type_id"],
        contract_steward_plugin_id=payload["contract_steward_plugin_id"],
        contract_id=payload["contract_id"],
        contract_digest=payload["contract_digest"],
        activated_manifest_digest=payload["activated_manifest_digest"],
        runtime_artifact_revision=payload["runtime_artifact_revision"],
        binding_schema_id=payload["binding_schema_id"],
        binding_digest=payload["binding_digest"],
        vector_space_schema_id=payload["vector_space_schema_id"],
        vector_space_digest=payload["vector_space_digest"],
        authority_scope_schema_id=payload["authority_scope_schema_id"],
        authority_scope_digest=payload["authority_scope_digest"],
        terminal_state=payload["terminal_state"],
        terminal_reason=payload["terminal_reason"],
        provider_error_type=payload["provider_error_type"],
        provider_error_reason=payload["provider_error_reason"],
        response_error=payload["response_error"],
        usage_summary=payload["usage_summary"],
        provider_trace_summary=payload["provider_trace_summary"],
        payload_persisted=payload["payload_persisted"],
        response_data_persisted=payload["response_data_persisted"],
    )


def _validate_started_invariants(payload: Mapping[str, Any]) -> None:
    if payload["command_name"] != MODEL_EMBED_INVOKE_COMMAND_NAME:
        raise ModelEmbeddingInvocationValidationError("command_name is unsupported.")
    _validate_identity_invariants(payload)


def _validate_identity_invariants(payload: Mapping[str, Any]) -> None:
    if payload["capability_name"] != MODEL_EMBED_CAPABILITY_NAME:
        raise ModelEmbeddingInvocationValidationError("capability_name must be model.embed.")
    if payload["request_schema_id"] != MODEL_EMBED_REQUEST_SCHEMA_ID:
        raise ModelEmbeddingInvocationValidationError("request_schema_id is unsupported.")
    if payload["response_schema_id"] != MODEL_EMBED_RESPONSE_SCHEMA_ID:
        raise ModelEmbeddingInvocationValidationError("response_schema_id is unsupported.")
    if payload["contract_id"] != MODEL_EMBED_CONTRACT_ID:
        raise ModelEmbeddingInvocationValidationError("contract_id is unsupported.")
    if payload["contract_steward_plugin_id"] != MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID:
        raise ModelEmbeddingInvocationValidationError("contract_steward_plugin_id is unsupported.")
    if payload["contract_digest"] != MODEL_EMBED_CONTRACT_DIGEST:
        raise ModelEmbeddingInvocationValidationError("contract_digest is unsupported.")
    if payload["binding_schema_id"] != MODEL_EMBED_BINDING_SCHEMA_ID:
        raise ModelEmbeddingInvocationValidationError("binding_schema_id is unsupported.")
    if payload["vector_space_schema_id"] != MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID:
        raise ModelEmbeddingInvocationValidationError("vector_space_schema_id is unsupported.")
    if payload["authority_scope_schema_id"] != MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID:
        raise ModelEmbeddingInvocationValidationError("authority_scope_schema_id is unsupported.")
    try:
        CapabilityContractReference(
            steward_plugin_id=payload["contract_steward_plugin_id"],
            contract_id=payload["contract_id"],
            contract_digest=payload["contract_digest"],
        )
    except CapabilityContractDeclarationValidationError as exc:
        raise ModelEmbeddingInvocationValidationError("contract identity is invalid.") from exc
    for field_name in (
        "contract_digest",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "binding_digest",
        "vector_space_digest",
        "authority_scope_digest",
    ):
        _require_sha256_digest(field_name, payload[field_name])
    try:
        authority_scope = ModelEmbeddingAuthorityScope.from_parts(
            provider_id=payload["selected_provider_id"],
            provider_plugin_id=payload["selected_provider_plugin_id"],
            provider_class=payload["provider_class"],
            model_id=payload["selected_model_id"],
            vector_space_digest=payload["vector_space_digest"],
            data_egress_class=payload["data_egress_class"],
            connection_type_id=payload["connection_type_id"],
        )
    except ModelEmbeddingAuthorityValidationError as exc:
        raise ModelEmbeddingInvocationValidationError(
            "authority scope identity is invalid."
        ) from exc
    if authority_scope.digest != payload["authority_scope_digest"]:
        raise ModelEmbeddingInvocationValidationError(
            "authority_scope_digest does not match identity metadata."
        )


def _identity_payload(
    *,
    invocation_id: str,
    caller_plugin_id: str,
    capability_name: str,
    selected_provider_id: str,
    selected_provider_plugin_id: str,
    selected_model_id: str,
    request_schema_id: str,
    response_schema_id: str,
    provider_class: str,
    data_egress_class: str,
    connection_type_id: str | None,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    activated_manifest_digest: str,
    runtime_artifact_revision: str,
    binding_schema_id: str,
    binding_digest: str,
    vector_space_schema_id: str,
    vector_space_digest: str,
    authority_scope_schema_id: str,
    authority_scope_digest: str,
) -> dict[str, Any]:
    return {
        "invocation_id": _required_text("invocation_id", invocation_id),
        "caller_plugin_id": _required_text("caller_plugin_id", caller_plugin_id),
        "capability_name": _required_text("capability_name", capability_name),
        "selected_provider_id": _required_text("selected_provider_id", selected_provider_id),
        "selected_provider_plugin_id": _required_text(
            "selected_provider_plugin_id", selected_provider_plugin_id
        ),
        "selected_model_id": _required_text("selected_model_id", selected_model_id),
        "request_schema_id": _required_text("request_schema_id", request_schema_id),
        "response_schema_id": _required_text("response_schema_id", response_schema_id),
        "provider_class": _required_text("provider_class", provider_class),
        "data_egress_class": _required_text("data_egress_class", data_egress_class),
        "connection_type_id": _optional_text("connection_type_id", connection_type_id),
        "contract_steward_plugin_id": _required_text(
            "contract_steward_plugin_id", contract_steward_plugin_id
        ),
        "contract_id": _required_text("contract_id", contract_id),
        "contract_digest": _required_text("contract_digest", contract_digest),
        "activated_manifest_digest": _required_text(
            "activated_manifest_digest", activated_manifest_digest
        ),
        "runtime_artifact_revision": _required_text(
            "runtime_artifact_revision", runtime_artifact_revision
        ),
        "binding_schema_id": _required_text("binding_schema_id", binding_schema_id),
        "binding_digest": _required_text("binding_digest", binding_digest),
        "vector_space_schema_id": _required_text("vector_space_schema_id", vector_space_schema_id),
        "vector_space_digest": _required_text("vector_space_digest", vector_space_digest),
        "authority_scope_schema_id": _required_text(
            "authority_scope_schema_id", authority_scope_schema_id
        ),
        "authority_scope_digest": _required_text("authority_scope_digest", authority_scope_digest),
    }


def _require_mapping_payload(value: Any, field_name: str) -> None:
    if not isinstance(value, Mapping):
        raise ModelEmbeddingInvocationValidationError(f"{field_name} must be a JSON object.")


def _require_schema_version(value: Any) -> None:
    if type(value) is not int or value != MODEL_EMBEDDING_SCHEMA_VERSION:
        raise ModelEmbeddingInvocationValidationError(
            "unsupported model-embedding fact schema_version."
        )


def _required_text(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise ModelEmbeddingInvocationValidationError(f"{field_name} must be a string.")
    if not value or not is_capability_contract_unpadded(value):
        raise ModelEmbeddingInvocationValidationError(f"{field_name} must not be empty or padded.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ModelEmbeddingInvocationValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )
    return value


def _optional_text(field_name: str, value: Any) -> str | None:
    if value is None:
        return None
    return _required_text(field_name, value)


def _require_sha256_digest(field_name: str, value: Any) -> None:
    if _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ModelEmbeddingInvocationValidationError(
            f"{field_name} must be a lowercase sha256 digest."
        )


def _require_not_persisted(field_name: str, value: Any) -> None:
    if value is not False:
        raise ModelEmbeddingInvocationValidationError(f"{field_name} must be false.")


def _require_empty_summary(field_name: str, value: Any) -> None:
    if not isinstance(value, Mapping) or value != {}:
        raise ModelEmbeddingInvocationValidationError(f"{field_name} must be an empty object.")


def _validate_safe_metadata(payload: Mapping[str, Any]) -> None:
    for value in payload.values():
        if not isinstance(value, str):
            continue
        if is_raw_secret_shaped_scalar(value) or _is_known_secret_ref_shaped(value):
            raise ModelEmbeddingInvocationValidationError(
                "model-embedding fact metadata contains a forbidden scalar."
            )


def _is_known_secret_ref_shaped(value: str) -> bool:
    namespace, separator, name = value.partition(":")
    return separator == ":" and namespace in _SECRET_REF_NAMESPACES and bool(name)


def _validate_event_payload(payload: Mapping[str, Any]) -> None:
    try:
        validate_payload(payload)
    except EventValidationError as exc:
        raise ModelEmbeddingInvocationValidationError(
            "model-embedding fact payload is invalid."
        ) from exc


def model_multimodal_projection_fact_payload(*, terminal: bool = False, **metadata):
    """Closed, content-free facts for the independent projection contract."""
    from .model_embedding_authority import (
        MODEL_EMBED_MULTIMODAL_PROJECTION_BINDING_SCHEMA_ID,
        MODEL_EMBED_MULTIMODAL_PROJECTION_SCOPE_SCHEMA_ID,
        ModelMultimodalProjectionAuthorityScope,
    )
    from .model_embedding_multimodal import (
        MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
        MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
        MODEL_EMBED_MULTIMODAL_REQUEST_SCHEMA_ID,
        MODEL_EMBED_MULTIMODAL_RESPONSE_SCHEMA_ID,
        MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID,
    )

    fields = (
        MODEL_EMBEDDING_TERMINAL_PAYLOAD_FIELDS
        if terminal
        else MODEL_EMBEDDING_STARTED_PAYLOAD_FIELDS
    )
    if set(metadata) != fields - {"schema_version"}:
        raise ModelEmbeddingInvocationValidationError("multimodal fact fields are invalid")
    identities = {
        "capability_name": MODEL_EMBED_CAPABILITY_NAME,
        "contract_steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
        "contract_digest": MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
        "request_schema_id": MODEL_EMBED_MULTIMODAL_REQUEST_SCHEMA_ID,
        "response_schema_id": MODEL_EMBED_MULTIMODAL_RESPONSE_SCHEMA_ID,
        "vector_space_schema_id": MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID,
        "binding_schema_id": MODEL_EMBED_MULTIMODAL_PROJECTION_BINDING_SCHEMA_ID,
        "authority_scope_schema_id": MODEL_EMBED_MULTIMODAL_PROJECTION_SCOPE_SCHEMA_ID,
    }
    if any(metadata[key] != actual for key, actual in identities.items()):
        raise ModelEmbeddingInvocationValidationError("multimodal fact identity is invalid")
    scalar_fields = MODEL_EMBEDDING_STARTED_PAYLOAD_FIELDS - {
        "schema_version",
        "payload_persisted",
        "response_data_persisted",
        "command_name",
        "command_origin",
    }
    payload = _identity_payload(**{key: metadata[key] for key in scalar_fields})
    payload["schema_version"] = MODEL_EMBEDDING_SCHEMA_VERSION
    for key in ("payload_persisted", "response_data_persisted"):
        _require_not_persisted(key, metadata[key])
        payload[key] = False
    for key in (
        "contract_digest",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "binding_digest",
        "vector_space_digest",
        "authority_scope_digest",
    ):
        _require_sha256_digest(key, payload[key])
    scope = ModelMultimodalProjectionAuthorityScope(
        {
            "schema_version": 1,
            "caller_plugin_id": payload["caller_plugin_id"],
            "binding_digest": payload["binding_digest"],
            "provider": {
                "provider_id": payload["selected_provider_id"],
                "provider_plugin_id": payload["selected_provider_plugin_id"],
                "provider_class": payload["provider_class"],
            },
            "model": {"model_id": payload["selected_model_id"]},
            "vector_space": {
                "schema_id": MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID,
                "digest": payload["vector_space_digest"],
            },
            "data_egress": {"class": payload["data_egress_class"]},
            "connection": {"connection_type_id": payload["connection_type_id"]},
            "permitted_input": {
                "modalities": ["text", "raster_image"],
                "purposes": ["retrieval_query", "retrieval_document"],
            },
        }
    )
    if scope.digest != payload["authority_scope_digest"]:
        raise ModelEmbeddingInvocationValidationError("multimodal authority identity is invalid")
    if terminal:
        keys = (
            "terminal_state",
            "terminal_reason",
            "provider_error_type",
            "provider_error_reason",
            "response_error",
        )
        if tuple(metadata[key] for key in keys) not in MODEL_EMBEDDING_TERMINAL_METADATA:
            raise ModelEmbeddingInvocationValidationError("multimodal terminal metadata is invalid")
        payload.update({key: metadata[key] for key in keys})
        for key in ("usage_summary", "provider_trace_summary"):
            _require_empty_summary(key, metadata[key])
            payload[key] = {}
    else:
        if metadata["command_name"] != MODEL_EMBED_INVOKE_COMMAND_NAME:
            raise ModelEmbeddingInvocationValidationError("multimodal command is invalid")
        for key in ("command_name", "command_origin"):
            payload[key] = _required_text(key, metadata[key])
    _validate_safe_metadata(payload)
    _validate_event_payload(payload)
    return freeze_json_like(payload)
