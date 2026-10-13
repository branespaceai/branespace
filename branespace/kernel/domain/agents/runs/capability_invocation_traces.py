from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.agents.runs.managed_execution import (
    MANAGED_AGENT_RUN_INITIATOR_KIND,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    normalize_legacy_capability_provider_failure_code,
    provider_failure_code_or_none,
)
from branespace.kernel.domain.substrate.events import (
    EventValidationError,
    require_non_empty,
    validate_payload,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

CAPABILITY_INVOCATION_TRACED_EVENT_TYPE = "kernel.capability.invocation.traced"
CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE = "kernel.capabilities.invocation"
CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION = 1
CAPABILITY_INVOCATION_TRACE_INITIATOR_SCHEMA_VERSION = 2
CAPABILITY_INVOCATION_TRACE_REMOTE_SCHEMA_VERSION = 3
CAPABILITY_INVOCATION_TRACE_MANAGED_SCHEMA_VERSION = 4
CAPABILITY_INVOCATION_SUCCEEDED_REASON = "provider handler returned a JSON object."
CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON = "provider handler raised an exception."
CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE = "ProviderError"
CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON = "provider response was not a valid JSON object."
CAPABILITY_INVOCATION_TRACE_PAYLOAD_FIELDS = frozenset(
    {
        "schema_version",
        "invocation_id",
        "command_name",
        "command_origin",
        "caller_plugin_id",
        "capability_name",
        "requested_provider_id",
        "selected_provider_id",
        "selected_provider_plugin_id",
        "selected_capability_name",
        "selected_risk_class",
        "invocation_state",
        "invocation_reason",
        "provider_error_type",
        "provider_error_reason",
        "response_error",
        "payload_persisted",
        "response_data_persisted",
    }
)
CAPABILITY_INVOCATION_TRACE_INITIATOR_PAYLOAD_FIELDS = frozenset(
    (CAPABILITY_INVOCATION_TRACE_PAYLOAD_FIELDS - {"caller_plugin_id"}) | {"initiator"}
)

TRACEABLE_CAPABILITY_INVOCATION_STATES = frozenset(
    {
        "unavailable",
        "not_routed",
        "admission_denied",
        "handler_missing",
        "provider_failed",
        "response_invalid",
        "succeeded",
    }
)


class CapabilityInvocationTraceValidationError(ValueError):
    """Raised when capability invocation trace payload data violates invariants."""


def capability_invocation_trace_payload(
    *,
    invocation_id: str | None,
    command_name: str,
    command_origin: str,
    caller_plugin_id: str,
    capability_name: str,
    requested_provider_id: str | None,
    selected_provider_id: str | None,
    selected_provider_plugin_id: str | None,
    selected_capability_name: str | None,
    selected_risk_class: str | None,
    invocation_state: str,
    invocation_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    validated_state = _required_text("invocation_state", invocation_state)
    if validated_state not in TRACEABLE_CAPABILITY_INVOCATION_STATES:
        raise CapabilityInvocationTraceValidationError("invocation_state is not traceable.")

    payload = {
        "schema_version": CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION,
        "invocation_id": _optional_text("invocation_id", invocation_id),
        "command_name": _required_text("command_name", command_name),
        "command_origin": _required_text("command_origin", command_origin),
        "caller_plugin_id": _required_text("caller_plugin_id", caller_plugin_id),
        "capability_name": _required_text("capability_name", capability_name),
        "requested_provider_id": _optional_text(
            "requested_provider_id",
            requested_provider_id,
        ),
        "selected_provider_id": _optional_text("selected_provider_id", selected_provider_id),
        "selected_provider_plugin_id": _optional_text(
            "selected_provider_plugin_id",
            selected_provider_plugin_id,
        ),
        "selected_capability_name": _optional_text(
            "selected_capability_name",
            selected_capability_name,
        ),
        "selected_risk_class": _optional_text("selected_risk_class", selected_risk_class),
        "invocation_state": validated_state,
        "invocation_reason": _required_text("invocation_reason", invocation_reason),
        "provider_error_type": _optional_text("provider_error_type", provider_error_type),
        "provider_error_reason": _optional_provider_failure_code(
            "provider_error_reason",
            provider_error_reason,
        ),
        "response_error": _optional_text("response_error", response_error),
        "payload_persisted": _required_boolean("payload_persisted", payload_persisted),
        "response_data_persisted": _required_boolean(
            "response_data_persisted",
            response_data_persisted,
        ),
    }
    try:
        validate_payload(payload)
    except EventValidationError as exc:
        raise CapabilityInvocationTraceValidationError(str(exc)) from exc
    return freeze_json_like(payload)


def capability_invocation_trace_payload_with_agent_run_initiator(
    *,
    invocation_id: str | None,
    command_name: str,
    command_origin: str,
    initiator: Mapping[str, Any],
    capability_name: str,
    requested_provider_id: str | None,
    selected_provider_id: str | None,
    selected_provider_plugin_id: str | None,
    selected_capability_name: str | None,
    selected_risk_class: str | None,
    invocation_state: str,
    invocation_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
    from branespace.kernel.domain.agents.runs.agent_run_primitives import (
        AGENT_RUN_CAPABILITY_NAME,
        AGENT_RUN_INVOKE_COMMAND,
        AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
        AGENT_RUN_RISK_CLASS,
        AgentRunContractValidationError,
    )

    validated_state = _required_text("invocation_state", invocation_state)
    if validated_state not in TRACEABLE_CAPABILITY_INVOCATION_STATES:
        raise CapabilityInvocationTraceValidationError("invocation_state is not traceable.")
    if capability_name != AGENT_RUN_CAPABILITY_NAME:
        raise CapabilityInvocationTraceValidationError(
            "trace schema_version 2 is reserved for direct agent runs."
        )
    if (
        command_name != AGENT_RUN_INVOKE_COMMAND
        or selected_capability_name != AGENT_RUN_CAPABILITY_NAME
        or selected_risk_class != AGENT_RUN_RISK_CLASS
        or requested_provider_id is None
        or selected_provider_id is None
        or selected_provider_plugin_id is None
        or requested_provider_id != selected_provider_id
        or invocation_id is None
        or validated_state not in {"succeeded", "provider_failed"}
    ):
        raise CapabilityInvocationTraceValidationError(
            "trace schema_version 2 requires exact direct agent run metadata."
        )
    try:
        validated_initiator = AgentRunInitiator.from_payload(initiator)
    except AgentRunContractValidationError as exc:
        raise CapabilityInvocationTraceValidationError(
            "direct agent run initiator is invalid."
        ) from exc
    if validated_initiator.kind not in (
        AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
        "remote_channel",
        MANAGED_AGENT_RUN_INITIATOR_KIND,
    ):
        raise CapabilityInvocationTraceValidationError(
            "trace schema_version 2 requires a local operator initiator."
        )
    if validated_initiator.command_origin != command_origin:
        raise CapabilityInvocationTraceValidationError(
            "direct agent run initiator origin does not match trace origin."
        )
    if (
        validated_initiator.kind == MANAGED_AGENT_RUN_INITIATOR_KIND
        and validated_initiator.payload["managed"]["operation_id"] != invocation_id
    ):
        raise CapabilityInvocationTraceValidationError("managed trace operation differs.")
    try:
        compatible_initiator = to_json_compatible(validated_initiator.payload)
    except JsonValueValidationError as exc:
        raise CapabilityInvocationTraceValidationError(
            "direct agent run initiator is invalid."
        ) from exc
    if not isinstance(compatible_initiator, dict):
        raise CapabilityInvocationTraceValidationError("initiator must be a JSON object.")

    payload = {
        "schema_version": CAPABILITY_INVOCATION_TRACE_MANAGED_SCHEMA_VERSION
        if validated_initiator.kind == MANAGED_AGENT_RUN_INITIATOR_KIND
        else CAPABILITY_INVOCATION_TRACE_REMOTE_SCHEMA_VERSION
        if validated_initiator.kind == "remote_channel"
        else CAPABILITY_INVOCATION_TRACE_INITIATOR_SCHEMA_VERSION,
        "invocation_id": _optional_text("invocation_id", invocation_id),
        "command_name": _required_text("command_name", command_name),
        "command_origin": _required_text("command_origin", command_origin),
        "initiator": compatible_initiator,
        "capability_name": _required_text("capability_name", capability_name),
        "requested_provider_id": _optional_text(
            "requested_provider_id",
            requested_provider_id,
        ),
        "selected_provider_id": _optional_text("selected_provider_id", selected_provider_id),
        "selected_provider_plugin_id": _optional_text(
            "selected_provider_plugin_id",
            selected_provider_plugin_id,
        ),
        "selected_capability_name": _optional_text(
            "selected_capability_name",
            selected_capability_name,
        ),
        "selected_risk_class": _optional_text("selected_risk_class", selected_risk_class),
        "invocation_state": validated_state,
        "invocation_reason": _required_text("invocation_reason", invocation_reason),
        "provider_error_type": _optional_text("provider_error_type", provider_error_type),
        "provider_error_reason": _optional_provider_failure_code(
            "provider_error_reason",
            provider_error_reason,
        ),
        "response_error": _optional_text("response_error", response_error),
        "payload_persisted": _required_boolean("payload_persisted", payload_persisted),
        "response_data_persisted": _required_boolean(
            "response_data_persisted",
            response_data_persisted,
        ),
    }
    try:
        validate_payload(payload)
    except EventValidationError as exc:
        raise CapabilityInvocationTraceValidationError(str(exc)) from exc
    return freeze_json_like(payload)


def parse_capability_invocation_trace_payload_union(
    payload: Mapping[str, Any],
) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise CapabilityInvocationTraceValidationError("trace payload must be an object.")
    schema_version = payload.get("schema_version")
    if type(schema_version) is not int:
        raise CapabilityInvocationTraceValidationError("unsupported trace schema_version.")
    if schema_version in (
        CAPABILITY_INVOCATION_TRACE_INITIATOR_SCHEMA_VERSION,
        CAPABILITY_INVOCATION_TRACE_REMOTE_SCHEMA_VERSION,
        CAPABILITY_INVOCATION_TRACE_MANAGED_SCHEMA_VERSION,
    ):
        if frozenset(payload) != CAPABILITY_INVOCATION_TRACE_INITIATOR_PAYLOAD_FIELDS:
            raise CapabilityInvocationTraceValidationError(
                "trace payload fields do not match schema."
            )
        parsed = capability_invocation_trace_payload_with_agent_run_initiator(
            invocation_id=payload["invocation_id"],
            command_name=payload["command_name"],
            command_origin=payload["command_origin"],
            initiator=payload["initiator"],
            capability_name=payload["capability_name"],
            requested_provider_id=payload["requested_provider_id"],
            selected_provider_id=payload["selected_provider_id"],
            selected_provider_plugin_id=payload["selected_provider_plugin_id"],
            selected_capability_name=payload["selected_capability_name"],
            selected_risk_class=payload["selected_risk_class"],
            invocation_state=payload["invocation_state"],
            invocation_reason=payload["invocation_reason"],
            provider_error_type=payload["provider_error_type"],
            provider_error_reason=_parsed_provider_failure_code(payload["provider_error_reason"]),
            response_error=payload["response_error"],
            payload_persisted=payload["payload_persisted"],
            response_data_persisted=payload["response_data_persisted"],
        )
        if parsed["schema_version"] != schema_version:
            raise CapabilityInvocationTraceValidationError("trace initiator variant differs.")
        return parsed
    return parse_capability_invocation_trace_payload(payload)


def parse_capability_invocation_trace_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise CapabilityInvocationTraceValidationError("trace payload must be an object.")
    schema_version = payload.get("schema_version")
    if (
        type(schema_version) is not int
        or schema_version != CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION
    ):
        raise CapabilityInvocationTraceValidationError("unsupported trace schema_version.")
    if frozenset(payload) != CAPABILITY_INVOCATION_TRACE_PAYLOAD_FIELDS:
        raise CapabilityInvocationTraceValidationError("trace payload fields do not match schema.")
    return capability_invocation_trace_payload(
        invocation_id=payload["invocation_id"],
        command_name=payload["command_name"],
        command_origin=payload["command_origin"],
        caller_plugin_id=payload["caller_plugin_id"],
        capability_name=payload["capability_name"],
        requested_provider_id=payload["requested_provider_id"],
        selected_provider_id=payload["selected_provider_id"],
        selected_provider_plugin_id=payload["selected_provider_plugin_id"],
        selected_capability_name=payload["selected_capability_name"],
        selected_risk_class=payload["selected_risk_class"],
        invocation_state=payload["invocation_state"],
        invocation_reason=payload["invocation_reason"],
        provider_error_type=payload["provider_error_type"],
        provider_error_reason=_parsed_provider_failure_code(payload["provider_error_reason"]),
        response_error=payload["response_error"],
        payload_persisted=payload["payload_persisted"],
        response_data_persisted=payload["response_data_persisted"],
    )


def _required_text(field_name: str, value: Any) -> str:
    try:
        return require_non_empty(field_name, value)
    except EventValidationError as exc:
        raise CapabilityInvocationTraceValidationError(str(exc)) from exc


def _optional_text(field_name: str, value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise CapabilityInvocationTraceValidationError(f"{field_name} must be a string or None.")
    return _required_text(field_name, value)


def _optional_provider_failure_code(field_name: str, value: Any) -> str | None:
    if value is None:
        return None
    code = provider_failure_code_or_none(value)
    if code is None:
        raise CapabilityInvocationTraceValidationError(
            f"{field_name} must be a capability.provider_failure.v1 code or None."
        )
    return code


def _parsed_provider_failure_code(value: Any) -> str | None:
    normalized = normalize_legacy_capability_provider_failure_code(value)
    if value is not None and normalized is None:
        raise CapabilityInvocationTraceValidationError(
            "provider_error_reason is not a recognized provider-failure code."
        )
    return normalized


def _required_boolean(field_name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise CapabilityInvocationTraceValidationError(f"{field_name} must be a boolean.")
    return value
