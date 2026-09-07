"""Exact ADR-159 initial consent variant; no operation or delegation authority.

The common scalar checks retain the existing trusted-host ceremony. Separate
schema tags and packet/plan correlation prevent a legacy packet from authorizing
function tools. This first executable variant admits per-operation selections;
it cannot silently grant a typed tool a Run delegation allowance.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.agent_tools.authority import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.agent_tools.bindings import SavedToolBinding, SavedToolBindingSet
from branespace.kernel.domain.agent_tools.primitives import SIGNED_64_MAX, require_correlation_id
from branespace.kernel.domain.agents.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sequential_contract_primitives import (
    canonical_limit,
    exact_array,
    exact_object,
    freeze,
    literal,
    schema,
    sha256,
    strict_json_snapshot,
)
from branespace.kernel.domain.agents.sequential_run_challenge_primitives import (
    _DISPLAYED_PLAN_FIELDS,
    _HMAC_PATTERN,
    _PREPARE_REQUEST_V2_FIELDS,
    _TOOL_PREPARE_FIELDS,
    SEQUENTIAL_RUN_MAX_DISPLAYED_PLAN_ENVELOPE_BYTES,
    SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES,
    SequentialRunChallengeValidationError,
    _validate_agent_request,
    _validate_common_displayed_plan_fields,
    _validate_common_prepare_fields,
)
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL

FUNCTION_TOOL_CHALLENGE_SCHEMAS = {
    name: f"agent.run.{name}.sequential_function_tools_trusted_host.v1"
    for name in (
        "prepare_request",
        "plan",
        "challenge_packet",
        "prepare_result",
        "approval_decision",
    )
}
FUNCTION_TOOL_PREPARE_REQUEST_SCHEMA_ID = FUNCTION_TOOL_CHALLENGE_SCHEMAS["prepare_request"]
FUNCTION_TOOL_PLAN_SCHEMA_ID = FUNCTION_TOOL_CHALLENGE_SCHEMAS["plan"]
FUNCTION_TOOL_PLAN_COMMITMENT_PROTOCOL = "agent.run.plan_commitment.function_tools.hmac_sha256.v1"
FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE = "kernel.conversation.turn.agent_run_bound"
FUNCTION_TOOL_TURN_RUN_BOUND_FIELDS = frozenset(
    {
        "schema_version",
        "turn_id",
        "conversation_id",
        "accepted_event_id",
        "previous_revision",
        "generation_id",
        "host_generation_id",
        "execution_profile",
        "preset_id",
        "preset_revision",
        "agent_run_invocation_id",
        "job_id",
        "run_id",
        "agent_binding_digest",
        "initial_challenge_id",
        "plan_commitment",
    }
)
FUNCTION_TOOL_WARNING_ID = "agent.run.warning.function_tools_trusted_host.v1"
_PROFILE_FIELDS = frozenset(
    {"saved_profile_id", "saved_profile_revision", "function_tool_binding_set_digest"}
)
_REQUEST_FIELDS = _PREPARE_REQUEST_V2_FIELDS | _PROFILE_FIELDS
_PLAN_FIELDS = (
    _DISPLAYED_PLAN_FIELDS
    | _PROFILE_FIELDS
    | {"function_tool_bindings", "function_tool_warning_id"}
)
_PROFILE_REQUEST_SCHEMAS = {
    FUNCTION_TOOLS_PROFILE: "agent.run.request.sequential_conversation.v2",
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE: "agent.run.request.sequential_conversation_contextual.v3",
}


def function_tool_challenge_schema(kind: str, *, function_tools: bool, legacy: str) -> str:
    """Select by an already validated nested variant, never by a caller's label."""
    return FUNCTION_TOOL_CHALLENGE_SCHEMAS[kind] if function_tools else legacy


def validate_function_tool_turn_run_bound(value: Any) -> Mapping[str, Any]:
    """Validate immutable correlation metadata; this never binds or authorizes a Run."""
    try:
        payload = exact_object(
            strict_json_snapshot(value, "function-tool turn binding"),
            FUNCTION_TOOL_TURN_RUN_BOUND_FIELDS,
            "function-tool turn binding",
        )
        literal("schema_version", payload["schema_version"], 1)
        if (
            payload["execution_profile"] not in _PROFILE_REQUEST_SCHEMAS
            or type(payload["previous_revision"]) is not int
            or not 1 <= payload["previous_revision"] < SIGNED_64_MAX
        ):
            raise ValueError
        for key in (
            "turn_id",
            "conversation_id",
            "accepted_event_id",
            "generation_id",
            "host_generation_id",
            "agent_run_invocation_id",
            "job_id",
            "run_id",
            "initial_challenge_id",
        ):
            require_correlation_id(payload[key])
        validate_preset_id(payload["preset_id"])
        validate_preset_revision(payload["preset_revision"])
        sha256("agent_binding_digest", payload["agent_binding_digest"])
        if type(payload["plan_commitment"]) is not str or not _HMAC_PATTERN.fullmatch(
            payload["plan_commitment"]
        ):
            raise ValueError
        canonical_limit(payload, maximum=8192, label="function-tool turn binding")
        return freeze(payload)
    except Exception:
        raise SequentialRunChallengeValidationError(
            "function_tool_turn_run_binding_invalid"
        ) from None


def validate_function_tool_prepare_request_payload(value: Any) -> Mapping[str, Any]:
    snapshot = strict_json_snapshot(value, "sequential Run prepare request")
    payload = exact_object(snapshot, _REQUEST_FIELDS, "function-tool prepare request")
    schema(payload, FUNCTION_TOOL_PREPARE_REQUEST_SCHEMA_ID)
    _validate_common_prepare_fields(payload, native_tools=True)
    _validate_profile_request(payload)
    if any(payload[name] is not None for name in _TOOL_PREPARE_FIELDS):
        raise SequentialRunChallengeValidationError(
            "function-tool initial native roles are unavailable."
        )
    canonical_limit(
        payload,
        maximum=SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES,
        label="function-tool prepare request",
    )
    return freeze(payload)


def validate_function_tool_displayed_plan_payload(value: Any) -> Mapping[str, Any]:
    snapshot = strict_json_snapshot(value, "sequential Run displayed plan")
    payload = exact_object(snapshot, _PLAN_FIELDS, "function-tool displayed plan")
    schema(payload, FUNCTION_TOOL_PLAN_SCHEMA_ID)
    _validate_common_displayed_plan_fields(payload)
    if _PROFILE_REQUEST_SCHEMAS.get(payload["execution_profile"]) != payload["request_schema_id"]:
        raise SequentialRunChallengeValidationError(
            "function-tool profile and request schema differ."
        )
    payload["request"] = _validate_agent_request(payload["request"])
    _validate_profile_request(payload)
    literal(
        "function_tool_warning_id", payload["function_tool_warning_id"], FUNCTION_TOOL_WARNING_ID
    )
    bindings = SavedToolBindingSet(
        tuple(
            SavedToolBinding(item)
            for item in exact_array(payload["function_tool_bindings"], "function_tool_bindings")
        )
    )
    if bindings.digest != payload["function_tool_binding_set_digest"] or any(
        item.payload["effective_policy"]["operation_approval_class"] != "per_operation"
        for item in bindings.bindings
    ):
        raise SequentialRunChallengeValidationError("function-tool consent binding set is invalid.")
    payload["function_tool_bindings"] = [item.payload for item in bindings.bindings]
    canonical_limit(
        {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "digest_protocol": FUNCTION_TOOL_PLAN_COMMITMENT_PROTOCOL,
            "plan": payload,
        },
        maximum=SEQUENTIAL_RUN_MAX_DISPLAYED_PLAN_ENVELOPE_BYTES,
        label="function-tool displayed plan envelope",
    )
    return freeze(payload)


def validate_function_tool_packet_plan_correlation(
    prepare: Mapping[str, Any], plan: Mapping[str, Any]
) -> None:
    request_is_function_tool = prepare["schema_id"] == FUNCTION_TOOL_PREPARE_REQUEST_SCHEMA_ID
    plan_is_function_tool = plan["schema_id"] == FUNCTION_TOOL_PLAN_SCHEMA_ID
    if request_is_function_tool != plan_is_function_tool or (
        request_is_function_tool and any(prepare[name] != plan[name] for name in _PROFILE_FIELDS)
    ):
        raise SequentialRunChallengeValidationError(
            "function-tool packet and plan do not correlate."
        )


def _validate_profile_request(payload: Mapping[str, Any]) -> None:
    validate_preset_id(payload["saved_profile_id"])
    validate_preset_revision(payload["saved_profile_revision"])
    sha256("function_tool_binding_set_digest", payload["function_tool_binding_set_digest"])
    request = payload["request"]
    turn = request.get("metadata", {}).get("branespace.conversation_turn.v1")
    if (
        payload["memory_mode"] != "disabled"
        or "attachments" in request
        or not isinstance(turn, Mapping)
        or turn["preset_id"] != payload["saved_profile_id"]
        or turn["preset_revision"] != payload["saved_profile_revision"]
        or turn["conversation_authority_agent_provider_id"] != payload["agent_provider_id"]
    ):
        raise SequentialRunChallengeValidationError(
            "function-tool initial profile request is invalid."
        )
    if "agent_provider_plugin_id" in payload and (
        turn["conversation_authority_agent_provider_plugin_id"]
        != payload["agent_provider_plugin_id"]
    ):
        raise SequentialRunChallengeValidationError("function-tool conversation Agent differs.")
