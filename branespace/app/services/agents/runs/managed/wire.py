"""Closed JSON codecs for bounded managed text and contextual execution.

Decoded values are claims, never admission. Service owners still compare every
identity and event with canonical facts. No runtime, preparation, path or secret
vault object crosses this boundary. HTTP owns TLS, body intake and authentication.
"""

import json
from dataclasses import fields
from functools import wraps
from uuid import UUID

from branespace.app.services.agents.runs.core.context import (
    BOUND_MODEL_UNAVAILABLE_REASON,
    AgentRunBoundModelAttemptResult,
    BoundModelControllerSnapshot,
)
from branespace.app.services.governance.capabilities.invocation_traces.dtos import (
    TRACE_RECORDED_REASON,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.models.inference.dtos import BoundModelInferenceInvocationResult
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunAuthorityScope,
    AgentRunBinding,
    AgentRunInitiator,
    AgentRunProviderResult,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    parse_agent_run_model_inference_intent_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.binding_facts import AgentRunBindingFacts
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.agents.runs.managed_execution import MANAGED_AGENT_RUN_INITIATOR_KIND
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_default,
    provider_failure_code_or_none,
)
from branespace.kernel.domain.models.model_inference import ModelInferenceRequest, selected_model_id
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.models.model_inference_contextual import (
    ContextualModelInferenceRequest,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    parse_model_invocation_started_payload,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.governance.managed_access import MAX_MANAGED_CONTEXTUAL_EXCHANGE_BYTES

from .contracts import ManagedModelDispatch, OriginEngineResult

MAX_MANAGED_WIRE_BYTES = 2_097_152
_COMMAND_REASON = "managed parent authority retained"
_REASONS = {
    "succeeded": CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    "provider_failed": CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    "response_invalid": CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
    "outcome_unknown": "managed_model_outcome_unknown",
    "admission_denied": "managed_model_authority_denied",
    "unavailable": BOUND_MODEL_UNAVAILABLE_REASON,
}
_ATTEMPT_STATES = frozenset(
    {
        "succeeded",
        "failed",
        "response_invalid",
        "authority_denied",
        "request_invalid",
        "unavailable",
        "provenance_invalid",
        "outcome_unknown",
    }
)
_EVENT_PARSERS = {
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE: parse_agent_run_model_inference_intent_payload,
    MODEL_INVOCATION_STARTED_EVENT_TYPE: parse_model_invocation_started_payload,
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE: parse_model_invocation_terminal_payload,
    MODEL_INVOCATION_FAILED_EVENT_TYPE: parse_model_invocation_terminal_payload,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE: parse_model_invocation_terminal_payload,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE: parse_capability_invocation_trace_payload,
}


class ManagedWireError(ValueError):
    """A content-free rejection; never echo untrusted credentials or payloads."""


def _closed(function):
    @wraps(function)
    def call(value, **options):
        try:
            return function(value, **options)
        except Exception:
            raise ManagedWireError(
                "Managed execution JSON does not match the closed contract."
            ) from None

    return call


def _object(value, names, *, maximum_bytes=MAX_MANAGED_WIRE_BYTES):
    if type(value) is not dict or set(value) != set(names):
        raise ValueError
    if (
        len(json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode())
        > maximum_bytes
    ):
        raise ValueError
    return value


def _json(value):
    return to_json_compatible(value)


def _text(value, limit=255):
    if type(value) is not str or not 1 <= len(value) <= limit or value != value.strip():
        raise ValueError
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError
    return value


def _uuid(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise ValueError
    return value


def _positive(value):
    if type(value) is not int or value < 1:
        raise ValueError
    return value


def _bool(value):
    if type(value) is not bool:
        raise ValueError
    return value


def _fields(value, expected):
    if type(value) is not expected:
        raise ValueError
    return {item.name: getattr(value, item.name) for item in fields(expected)}


@_closed
def encode_request(value, *, contextual=False):
    encoded = _json(_fields(value, CapabilityInvocationRequestEnvelope))
    decode_request(encoded, contextual=contextual)
    return encoded


@_closed
def decode_request(value, *, contextual=False):
    data = _object(
        value,
        (field.name for field in fields(CapabilityInvocationRequestEnvelope)),
        maximum_bytes=MAX_MANAGED_CONTEXTUAL_EXCHANGE_BYTES
        if contextual
        else MAX_MANAGED_WIRE_BYTES,
    )
    request = CapabilityInvocationRequestEnvelope(**data)
    _uuid(request.invocation_id)
    for field in ("caller_plugin_id", "selected_provider_id", "selected_provider_plugin_id"):
        _text(getattr(request, field))
    if (
        request.command_name != "kernel.capability_invocations.invoke"
        or request.command_origin != "managed.http"
        or request.capability_name != "model.infer"
        or request.selected_capability_name != "model.infer"
        or request.selected_risk_class != "high"
        or request.requested_provider_id != request.selected_provider_id
        or selected_model_id(request.payload) is None
    ):
        raise ValueError
    (ContextualModelInferenceRequest if contextual else ModelInferenceRequest).from_payload(
        request.payload
    )
    return request


def _encode_response(value):
    return None if value is None else _json(_fields(value, CapabilityInvocationResponseEnvelope))


def _decode_response(value):
    if value is None:
        return None
    data = _object(value, (field.name for field in fields(CapabilityInvocationResponseEnvelope)))
    response = CapabilityInvocationResponseEnvelope(**data)
    _uuid(response.invocation_id)
    for field in ("provider_id", "provider_plugin_id", "capability_name"):
        _text(getattr(response, field))
    return response


@_closed
def encode_facts(value):
    _fields(value, AgentRunBindingFacts)
    encoded = _json(
        {
            "initiator": value.initiator.payload,
            "binding": value.binding.payload,
            "authority_scope": value.authority_scope.payload,
            "model_authority_scope": value.model_authority_scope.payload,
        }
    )
    decode_facts(encoded)
    return encoded


@_closed
def decode_facts(value):
    data = _object(value, {"initiator", "binding", "authority_scope", "model_authority_scope"})
    facts = AgentRunBindingFacts(
        AgentRunInitiator.from_payload(data["initiator"]),
        AgentRunBinding.from_payload(data["binding"]),
        AgentRunAuthorityScope.from_payload(data["authority_scope"]),
        ModelInferenceAuthorityScope.from_payload(data["model_authority_scope"]),
    )
    if facts.initiator.kind != MANAGED_AGENT_RUN_INITIATOR_KIND:
        raise ValueError
    return facts


def _encode_event(value):
    return None if value is None else _json(_fields(value, Event))


def _decode_event(value):
    if value is None:
        return None
    data = _object(value, (field.name for field in fields(Event)))
    _uuid(data["id"])
    _positive(data["sequence"])
    _text(data["created_at"])
    _text(data["source"])
    if data["actor_id"] is not None:
        _text(data["actor_id"])
    parser = _EVENT_PARSERS[data["event_type"]]
    parser(data["payload"])
    return Event(**data)


@_closed
def encode_dispatch(value):
    data = _fields(value, ManagedModelDispatch)
    data["intent_event"] = _encode_event(value.intent_event)
    data["started_event"] = _encode_event(value.started_event)
    decode_dispatch(data)
    return data


@_closed
def decode_dispatch(value):
    data = dict(_object(value, (field.name for field in fields(ManagedModelDispatch))))
    data["intent_event"] = _decode_event(data["intent_event"])
    data["started_event"] = _decode_event(data["started_event"])
    dispatch = ManagedModelDispatch(**data)
    if (
        dispatch.intent_event.event_type != AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        or dispatch.started_event.event_type != MODEL_INVOCATION_STARTED_EVENT_TYPE
    ):
        raise ValueError
    return dispatch


_MODEL_FIELDS = frozenset(item.name for item in fields(CapabilityProviderInvocationResult)) - {
    "app_home",
    "preparation",
}


@_closed
def encode_model_result(value, *, contextual=False):
    original = _fields(value, CapabilityProviderInvocationResult)
    state = value.invocation_state
    data = {name: original[name] for name in _MODEL_FIELDS}
    data.update(
        command_reason=_COMMAND_REASON,
        invocation_reason=_REASONS[state],
        provider_error_type=CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE
        if state == "provider_failed"
        else None,
        provider_error_reason=provider_failure_code_or_default(value.provider_error_reason)
        if state == "provider_failed"
        else None,
        response_error=CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON
        if state == "response_invalid"
        else None,
        request_envelope=encode_request(value.request_envelope, contextual=contextual),
        response_envelope=_encode_response(value.response_envelope)
        if state == "succeeded"
        else None,
    )
    decode_model_result(data, contextual=contextual)
    return data


@_closed
def decode_model_result(value, *, contextual=False):
    data = dict(
        _object(
            value,
            _MODEL_FIELDS,
            maximum_bytes=MAX_MANAGED_CONTEXTUAL_EXCHANGE_BYTES
            if contextual
            else MAX_MANAGED_WIRE_BYTES,
        )
    )
    state = data["invocation_state"]
    if _bool(data["command_allowed"]) is not True:
        raise ValueError
    if data["command_reason"] != _COMMAND_REASON or data["invocation_reason"] != _REASONS[state]:
        raise ValueError
    _error_codes(data, state)
    request = decode_request(data["request_envelope"], contextual=contextual)
    response = _decode_response(data["response_envelope"])
    for field in (
        "command_name",
        "command_origin",
        "caller_plugin_id",
        "capability_name",
        "requested_provider_id",
    ):
        if data[field] != getattr(request, field):
            raise ValueError
    if response is not None and (
        state != "succeeded"
        or response.invocation_id != request.invocation_id
        or response.provider_id != request.selected_provider_id
        or response.provider_plugin_id != request.selected_provider_plugin_id
        or response.capability_name != request.selected_capability_name
    ):
        raise ValueError
    data.update(
        app_home=None, preparation=None, request_envelope=request, response_envelope=response
    )
    return CapabilityProviderInvocationResult(**data)


def _error_codes(data, state):
    if state == "provider_failed":
        if (
            data["provider_error_type"] != CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE
            or provider_failure_code_or_none(data["provider_error_reason"]) is None
        ):
            raise ValueError
    elif data["provider_error_type"] is not None or data["provider_error_reason"] is not None:
        raise ValueError
    if data["response_error"] != (
        CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON if state == "response_invalid" else None
    ):
        raise ValueError


def _encode_bound(value):
    data = _fields(value, BoundModelInferenceInvocationResult)
    data["response_envelope"] = _encode_response(value.response_envelope)
    return data


def _decode_bound(value):
    data = dict(_object(value, (item.name for item in fields(BoundModelInferenceInvocationResult))))
    state = data["invocation_state"]
    if (
        state not in {"succeeded", "provider_failed", "response_invalid", "unavailable"}
        or data["invocation_reason"] != _REASONS[state]
    ):
        raise ValueError
    _error_codes(data, state)
    data["response_envelope"] = _decode_response(data["response_envelope"])
    if state != "succeeded" and data["response_envelope"] is not None:
        raise ValueError
    if data["trace_state"] == "recorded":
        _uuid(data["trace_event_id"])
        _positive(data["trace_event_sequence"])
        if data["trace_reason"] != TRACE_RECORDED_REASON:
            raise ValueError
    elif not (
        data["trace_state"] == "failed"
        and data["trace_reason"] == BOUND_MODEL_UNAVAILABLE_REASON
        and data["trace_event_id"] is None
        and data["trace_event_sequence"] is None
    ):
        raise ValueError
    return BoundModelInferenceInvocationResult(**data)


@_closed
def encode_attempt(value):
    data = _fields(value, AgentRunBoundModelAttemptResult)
    data["provider_result"] = _encode_bound(value.provider_result)
    for name in ("intent_event", "started_event", "terminal_event", "trace_event"):
        data[name] = _encode_event(getattr(value, name))
    decode_attempt(data)
    return data


@_closed
def decode_attempt(value):
    data = dict(_object(value, (item.name for item in fields(AgentRunBoundModelAttemptResult))))
    if data["attempt_state"] not in _ATTEMPT_STATES:
        raise ValueError
    if data["child_model_invocation_id"] is not None:
        _uuid(data["child_model_invocation_id"])
    data["provider_result"] = _decode_bound(data["provider_result"])
    for name in ("intent_event", "started_event", "terminal_event", "trace_event"):
        data[name] = _decode_event(data[name])
    return AgentRunBoundModelAttemptResult(**data)


@_closed
def encode_engine_result(value):
    _fields(value, OriginEngineResult)
    if value.provider_result is not None:
        _fields(value.provider_result, AgentRunProviderResult)
    data = {
        "provider_result": None
        if value.provider_result is None
        else _json(value.provider_result.payload),
        "provider_failed": value.provider_failed,
        "snapshot": _fields(value.snapshot, BoundModelControllerSnapshot),
    }
    data["snapshot"]["attempt"] = (
        None if value.snapshot.attempt is None else encode_attempt(value.snapshot.attempt)
    )
    data["snapshot"]["conversation_history_message_ids"] = list(
        value.snapshot.conversation_history_message_ids
    )
    decode_engine_result(data)
    return data


@_closed
def decode_engine_result(value):
    data = _object(value, {"provider_result", "provider_failed", "snapshot"})
    snapshot = dict(
        _object(data["snapshot"], (item.name for item in fields(BoundModelControllerSnapshot)))
    )
    _bool(data["provider_failed"])
    _bool(snapshot["cardinality_violated"])
    _bool(snapshot["conversation_history_read"])
    if (
        type(snapshot["callback_attempt_count"]) is not int
        or snapshot["callback_attempt_count"] not in {0, 1}
        or snapshot["conversation_history_read"]
        or snapshot["conversation_history_message_ids"] != []
        or snapshot["conversation_history_failure_state"] is not None
    ):
        raise ValueError
    snapshot["conversation_history_message_ids"] = ()
    snapshot["attempt"] = (
        None if snapshot["attempt"] is None else decode_attempt(snapshot["attempt"])
    )
    if (snapshot["callback_attempt_count"] == 0) != (snapshot["attempt"] is None):
        raise ValueError
    return OriginEngineResult(
        None
        if data["provider_result"] is None
        else AgentRunProviderResult.from_payload(data["provider_result"]),
        data["provider_failed"],
        BoundModelControllerSnapshot(**snapshot),
    )
