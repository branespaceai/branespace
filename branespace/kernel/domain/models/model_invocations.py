from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.capabilities.provider_failures import (
    normalize_legacy_model_provider_failure_code,
    provider_failure_code_or_none,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID,
    MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_REQUEST_SCHEMA_ID,
    MODEL_INFER_TOOLS_REQUEST_SCHEMA_ID,
    MODEL_INFER_TOOLS_RESPONSE_SCHEMA_ID,
    MODEL_INFER_UNIFIED_TOOLS_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.substrate.events import (
    EventValidationError,
    require_non_empty,
    validate_payload,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.substrate.secrets import is_raw_secret_shaped_scalar
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
    INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    MODEL_TOOLS_SCOPE_ID,
    OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    UNIFIED_MODEL_TOOLS_SCOPE_ID,
)

MODEL_INVOCATION_EVENT_SOURCE = "kernel.model.invocation"
MODEL_INVOCATION_SCHEMA_VERSION = 1
MODEL_INVOCATION_STARTED_EVENT_TYPE = "kernel.model.invocation.started"
MODEL_INVOCATION_COMPLETED_EVENT_TYPE = "kernel.model.invocation.completed"
MODEL_INVOCATION_FAILED_EVENT_TYPE = "kernel.model.invocation.failed"
MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE = "kernel.model.invocation.response_invalid"
MODEL_INVOCATION_TERMINAL_STATES = frozenset(("completed", "failed", "response_invalid"))
MODEL_INVOCATION_RECORD_FAILED_REASON = "model_invocation_record_failed"
MODEL_CONTEXT_PREPARATION_FAILED_REASON = "context_preparation_failed"
MODEL_RESPONSE_VALID_REASON = "model_response_valid"
MODEL_RESULT_MAX_OUTPUT_TOKENS_REASON = "model_result_max_output_tokens"
MODEL_RESULT_PROVIDER_STOPPED_REASON = "model_result_provider_stopped"
MODEL_RESULT_REFUSED_REASON = "model_result_refused"
MODEL_PROVIDER_FAILED_REASON = "model_provider_failed"
MODEL_RESPONSE_CONTRACT_INVALID_REASON = "model_response_contract_invalid"
MODEL_GENERIC_RESPONSE_INVALID_REASON = "model_generic_response_invalid"
MODEL_DELEGATION_PROVENANCE_FAILED_REASON = "model_delegation_provenance_failed"
MODEL_PROVIDER_ERROR_TYPE = "provider_error"
MODEL_RESPONSE_ERROR_TYPE = "response_error"
_AUTHORITY_SCOPE_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_TERMINAL_CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:[._-][a-z0-9_]+)*$")
_SECRET_REF_NAMESPACES = frozenset(("os", "env", "dotenv", "local"))
_TOOL_REQUEST_SCOPES = {
    MODEL_INFER_TOOLS_REQUEST_SCHEMA_ID: MODEL_TOOLS_SCOPE_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_REQUEST_SCHEMA_ID: CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_REQUEST_SCHEMA_ID: OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_REQUEST_SCHEMA_ID: INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_REQUEST_SCHEMA_ID: UNIFIED_MODEL_TOOLS_SCOPE_ID,
}
_SUPPORTED_MODEL_INFER_REQUEST_SCHEMA_IDS = frozenset(
    (
        MODEL_INFER_REQUEST_SCHEMA_ID,
        MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
        MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID,
        *_TOOL_REQUEST_SCOPES,
    )
)

MODEL_INVOCATION_STARTED_PAYLOAD_FIELDS = frozenset(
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
        "authority_scope_schema_id",
        "authority_scope_digest",
        "payload_persisted",
        "response_data_persisted",
    }
)
MODEL_INVOCATION_TERMINAL_PAYLOAD_FIELDS = frozenset(
    {
        "schema_version",
        "invocation_id",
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
        "authority_scope_schema_id",
        "authority_scope_digest",
        "terminal_state",
        "terminal_reason",
        "provider_error_type",
        "provider_error_reason",
        "response_error",
        "usage_summary",
        "provider_trace_summary",
        "payload_persisted",
        "response_data_persisted",
    }
)


class ModelInvocationValidationError(ValueError):
    """Raised when model invocation event payload data violates invariants."""


def model_invocation_started_payload(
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
    authority_scope_schema_id: str,
    authority_scope_digest: str,
    payload_persisted: bool,
    response_data_persisted: bool,
) -> Mapping[str, Any]:
    _require_not_persisted("payload_persisted", payload_persisted)
    _require_not_persisted("response_data_persisted", response_data_persisted)
    payload = {
        "schema_version": MODEL_INVOCATION_SCHEMA_VERSION,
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
    _validate_model_contract_fields(payload)
    _validate_no_secret_shaped_metadata(payload)
    _validate_event_payload(payload)
    return freeze_json_like(payload)


def model_invocation_terminal_payload(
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
    validated_state = _required_text("terminal_state", terminal_state)
    if validated_state not in MODEL_INVOCATION_TERMINAL_STATES:
        raise ModelInvocationValidationError("terminal_state is unsupported.")
    validated_reason = _required_terminal_code("terminal_reason", terminal_reason)
    _require_empty_summary("usage_summary", usage_summary)
    _require_empty_summary("provider_trace_summary", provider_trace_summary)
    _require_not_persisted("payload_persisted", payload_persisted)
    _require_not_persisted("response_data_persisted", response_data_persisted)
    payload = {
        "schema_version": MODEL_INVOCATION_SCHEMA_VERSION,
        "invocation_id": _required_text("invocation_id", invocation_id),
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
        "authority_scope_schema_id": _required_text(
            "authority_scope_schema_id",
            authority_scope_schema_id,
        ),
        "authority_scope_digest": _required_text(
            "authority_scope_digest",
            authority_scope_digest,
        ),
        "terminal_state": validated_state,
        "terminal_reason": validated_reason,
        "provider_error_type": _optional_terminal_code(
            "provider_error_type",
            provider_error_type,
        ),
        "provider_error_reason": _optional_provider_failure_code(
            "provider_error_reason",
            provider_error_reason,
        ),
        "response_error": _optional_terminal_code("response_error", response_error),
        "usage_summary": {},
        "provider_trace_summary": {},
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    _validate_model_contract_fields(payload)
    _validate_no_secret_shaped_metadata(payload)
    _validate_event_payload(payload)
    return freeze_json_like(payload)


def parse_model_invocation_started_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    _require_mapping_payload(payload, "started payload")
    if frozenset(payload) != MODEL_INVOCATION_STARTED_PAYLOAD_FIELDS:
        raise ModelInvocationValidationError("started payload fields do not match schema.")
    _require_schema_version(payload["schema_version"])
    return model_invocation_started_payload(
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
        authority_scope_schema_id=payload["authority_scope_schema_id"],
        authority_scope_digest=payload["authority_scope_digest"],
        payload_persisted=payload["payload_persisted"],
        response_data_persisted=payload["response_data_persisted"],
    )


def parse_model_invocation_terminal_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    _require_mapping_payload(payload, "terminal payload")
    if frozenset(payload) != MODEL_INVOCATION_TERMINAL_PAYLOAD_FIELDS:
        raise ModelInvocationValidationError("terminal payload fields do not match schema.")
    _require_schema_version(payload["schema_version"])
    return model_invocation_terminal_payload(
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
        authority_scope_schema_id=payload["authority_scope_schema_id"],
        authority_scope_digest=payload["authority_scope_digest"],
        terminal_state=payload["terminal_state"],
        terminal_reason=payload["terminal_reason"],
        provider_error_type=payload["provider_error_type"],
        provider_error_reason=_parsed_provider_failure_code(payload["provider_error_reason"]),
        response_error=payload["response_error"],
        usage_summary=payload["usage_summary"],
        provider_trace_summary=payload["provider_trace_summary"],
        payload_persisted=payload["payload_persisted"],
        response_data_persisted=payload["response_data_persisted"],
    )


def _require_mapping_payload(value: Any, field_name: str) -> None:
    if not isinstance(value, Mapping):
        raise ModelInvocationValidationError(f"{field_name} must be a JSON object.")


def _require_schema_version(value: Any) -> None:
    if type(value) is not int or value != MODEL_INVOCATION_SCHEMA_VERSION:
        raise ModelInvocationValidationError("unsupported model invocation schema_version.")


def _required_text(field_name: str, value: Any) -> str:
    try:
        return require_non_empty(field_name, value)
    except EventValidationError as exc:
        raise ModelInvocationValidationError(str(exc)) from exc


def _optional_text(field_name: str, value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ModelInvocationValidationError(f"{field_name} must be a string or None.")
    return _required_text(field_name, value)


def _required_terminal_code(field_name: str, value: Any) -> str:
    text = _required_text(field_name, value)
    if _TERMINAL_CODE_PATTERN.fullmatch(text) is None:
        raise ModelInvocationValidationError(f"{field_name} must be a sanitized code.")
    return text


def _optional_terminal_code(field_name: str, value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ModelInvocationValidationError(f"{field_name} must be a string or None.")
    return _required_terminal_code(field_name, value)


def _optional_provider_failure_code(field_name: str, value: Any) -> str | None:
    if value is None:
        return None
    code = provider_failure_code_or_none(value)
    if code is None:
        raise ModelInvocationValidationError(
            f"{field_name} must be a capability.provider_failure.v1 code or None."
        )
    return code


def _parsed_provider_failure_code(value: Any) -> str | None:
    normalized = normalize_legacy_model_provider_failure_code(value)
    if value is not None and normalized is None:
        raise ModelInvocationValidationError(
            "provider_error_reason is not a recognized provider-failure code."
        )
    return normalized


def _require_not_persisted(field_name: str, value: Any) -> None:
    if value is not False:
        raise ModelInvocationValidationError(f"{field_name} must be false.")


def _require_empty_summary(field_name: str, value: Any) -> None:
    if not isinstance(value, Mapping) or value != {}:
        raise ModelInvocationValidationError(f"{field_name} must be an empty object.")


def _validate_model_contract_fields(payload: Mapping[str, Any]) -> None:
    if payload["capability_name"] != MODEL_INFER_CAPABILITY_NAME:
        raise ModelInvocationValidationError("capability_name must be model.infer.")
    if payload["request_schema_id"] not in _SUPPORTED_MODEL_INFER_REQUEST_SCHEMA_IDS:
        raise ModelInvocationValidationError("request_schema_id is unsupported.")
    tool_scope = _TOOL_REQUEST_SCOPES.get(payload["request_schema_id"])
    response_schema = (
        MODEL_INFER_TOOLS_RESPONSE_SCHEMA_ID if tool_scope else MODEL_INFER_RESPONSE_SCHEMA_ID
    )
    if payload["request_schema_id"] == MODEL_INFER_CONTEXTUAL_TOOLS_V4_REQUEST_SCHEMA_ID:
        response_schema = MODEL_INFER_UNIFIED_TOOLS_RESPONSE_SCHEMA_ID
    if payload["request_schema_id"] == MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID:
        response_schema = MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID
    if payload["response_schema_id"] != response_schema:
        raise ModelInvocationValidationError("response_schema_id is unsupported.")
    if tool_scope is not None and payload["authority_scope_schema_id"] != tool_scope:
        raise ModelInvocationValidationError("authority_scope_schema_id is unsupported.")
    if _AUTHORITY_SCOPE_DIGEST_PATTERN.fullmatch(payload["authority_scope_digest"]) is None:
        raise ModelInvocationValidationError("authority_scope_digest is unsupported.")


def _validate_no_secret_shaped_metadata(payload: Mapping[str, Any]) -> None:
    for value in payload.values():
        if not isinstance(value, str):
            continue
        if is_raw_secret_shaped_scalar(value) or _is_known_secret_ref_shaped(value):
            raise ModelInvocationValidationError(
                "model invocation metadata must not contain secret-shaped values."
            )


def _is_known_secret_ref_shaped(value: str) -> bool:
    namespace, separator, name = value.partition(":")
    return separator == ":" and namespace in _SECRET_REF_NAMESPACES and bool(name)


def _validate_event_payload(payload: Mapping[str, Any]) -> None:
    try:
        validate_payload(payload)
    except EventValidationError as exc:
        raise ModelInvocationValidationError(str(exc)) from exc
