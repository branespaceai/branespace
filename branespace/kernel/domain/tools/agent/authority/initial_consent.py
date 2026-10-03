"""Exact ADR-159 initial variants; unconsumed values convey no authority."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
    validate_remote_prepare_context,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    _DISPLAYED_PLAN_FIELDS,
    _HMAC_PATTERN,
    _PREPARE_REQUEST_V2_FIELDS,
    SEQUENTIAL_RUN_MAX_DISPLAYED_PLAN_ENVELOPE_BYTES,
    SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES,
    SequentialRunChallengeValidationError,
    _validate_agent_request,
    _validate_common_displayed_plan_fields,
    _validate_common_prepare_fields,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    canonical_limit,
    exact_array,
    exact_object,
    freeze,
    literal,
    schema,
    sha256,
    strict_json_snapshot,
)
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.governance.agent_run_policy import (
    agent_run_policy_snapshot_from_value,
)
from branespace.kernel.domain.tools.agent.authority.delegation_requests import (
    require_tool_delegation_deadline,
    validate_tool_delegation_requests,
)
from branespace.kernel.domain.tools.agent.authority.response_construction import (
    construction_selection,
    validate_construction_display,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    SIGNED_64_MAX,
    require_correlation_id,
)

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
FUNCTION_TOOL_DELEGATED_CHALLENGE_SCHEMAS = {
    name: f"agent.run.{name}.sequential_function_tools_delegated_trusted_host.v1"
    for name in FUNCTION_TOOL_CHALLENGE_SCHEMAS
}
FUNCTION_TOOL_CONSTRUCTION_CHALLENGE_SCHEMAS = {
    name: f"agent.run.{name}.sequential_function_tools_constructed_trusted_host.v1"
    for name in FUNCTION_TOOL_CHALLENGE_SCHEMAS
}
FUNCTION_TOOL_DELEGATED_CONSTRUCTION_CHALLENGE_SCHEMAS = {
    name: f"agent.run.{name}.sequential_function_tools_delegated_constructed_trusted_host.v1"
    for name in FUNCTION_TOOL_CHALLENGE_SCHEMAS
}
FUNCTION_TOOL_REMOTE_CHALLENGE_SCHEMAS = {
    name: f"agent.run.{name}.remote_function_tools_trusted_host.v1"
    for name in FUNCTION_TOOL_CHALLENGE_SCHEMAS
}
FUNCTION_TOOL_REMOTE_CONSTRUCTION_CHALLENGE_SCHEMAS = {
    name: f"agent.run.{name}.remote_function_tools_constructed_trusted_host.v1"
    for name in FUNCTION_TOOL_CHALLENGE_SCHEMAS
}
_VARIANTS = (
    FUNCTION_TOOL_CHALLENGE_SCHEMAS,
    FUNCTION_TOOL_DELEGATED_CHALLENGE_SCHEMAS,
    FUNCTION_TOOL_CONSTRUCTION_CHALLENGE_SCHEMAS,
    FUNCTION_TOOL_DELEGATED_CONSTRUCTION_CHALLENGE_SCHEMAS,
    FUNCTION_TOOL_REMOTE_CHALLENGE_SCHEMAS,
    FUNCTION_TOOL_REMOTE_CONSTRUCTION_CHALLENGE_SCHEMAS,
)


def function_tool_initial_schemas(*, delegated=False, constructed=False, remote=False):
    if remote:
        if delegated:
            raise SequentialRunChallengeValidationError("remote initial delegation is unavailable.")
        return _VARIANTS[4 + int(constructed)]
    return _VARIANTS[int(delegated) + 2 * int(constructed)]


def _variant(value, kind):
    for index, schemas in enumerate(_VARIANTS):
        if value.get("schema_id") == schemas[kind]:
            return schemas, index < 4 and bool(index & 1), index in (2, 3, 5)
    raise SequentialRunChallengeValidationError("function-tool consent variant is invalid.")


def is_remote_function_tool_variant(value, kind):
    return isinstance(value, Mapping) and value.get("schema_id") in {
        schemas[kind] for schemas in _VARIANTS[4:]
    }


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
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE: (
        "agent.run.request.sequential_conversation_contextual.v4"
    ),
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE: (
        "agent.run.request.sequential_conversation_contextual.v4"
    ),
    UNIFIED_FUNCTION_TOOLS_PROFILE: ("agent.run.request.sequential_conversation_contextual.v4"),
}


def function_tool_request_schema_id(execution_profile: str) -> str:
    try:
        return _PROFILE_REQUEST_SCHEMAS[execution_profile]
    except (KeyError, TypeError) as exc:
        raise SequentialRunChallengeValidationError(
            "function-tool execution profile is unsupported."
        ) from exc


def is_function_tool_variant(payload, kind):
    return isinstance(payload, Mapping) and payload.get("schema_id") in {
        schemas[kind] for schemas in _VARIANTS
    }


def function_tool_challenge_schema(kind: str, *, function_tools, legacy: str) -> str:
    """Select by an already validated nested variant, never by a caller's label."""
    if isinstance(function_tools, Mapping):
        identity = function_tools.get("schema_id")
        for schemas in _VARIANTS:
            if identity in schemas.values():
                return schemas[kind]
        return legacy
    return FUNCTION_TOOL_CHALLENGE_SCHEMAS[kind] if function_tools is True else legacy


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
    schemas, delegated, constructed = _variant(snapshot, "prepare_request")
    fields = _REQUEST_FIELDS | {"function_tool_delegations"} if delegated else _REQUEST_FIELDS
    if constructed:
        fields = fields | {"response_construction"}
    remote = is_remote_function_tool_variant(snapshot, "prepare_request")
    if remote:
        fields = fields | {"remote_channel"}
    payload = exact_object(snapshot, fields, "function-tool prepare request")
    schema(payload, schemas["prepare_request"])
    if constructed:
        payload["response_construction"] = construction_selection(
            payload["response_construction"]
        ).payload
    _validate_common_prepare_fields(payload, native_tools=True)
    if remote:
        try:
            validate_remote_prepare_context(payload)
        except ValueError, KeyError, TypeError:
            raise SequentialRunChallengeValidationError(
                "remote initial context is invalid."
            ) from None
    _validate_profile_request(payload)
    if delegated:
        payload["function_tool_delegations"] = validate_tool_delegation_requests(
            payload["function_tool_delegations"]
        )
    canonical_limit(
        payload,
        maximum=SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES,
        label="function-tool prepare request",
    )
    return freeze(payload)


def validate_function_tool_displayed_plan_payload(value: Any) -> Mapping[str, Any]:
    snapshot = strict_json_snapshot(value, "sequential Run displayed plan")
    schemas, delegated, constructed = _variant(snapshot, "plan")
    fields = (
        _PLAN_FIELDS | {"function_tool_delegations", "function_tool_delegation_deadline"}
        if delegated
        else _PLAN_FIELDS
    )
    if constructed:
        fields = fields | {"response_construction"}
    remote = is_remote_function_tool_variant(snapshot, "plan")
    if remote:
        fields = fields | {"remote_channel"}
    if "agent_run_policy" in snapshot:
        fields = fields | {"agent_run_policy"}
    payload = exact_object(snapshot, fields, "function-tool displayed plan")
    schema(payload, schemas["plan"])
    if "agent_run_policy" in payload:
        payload["agent_run_policy"] = agent_run_policy_snapshot_from_value(
            payload["agent_run_policy"]
        ).value()
    if constructed:
        payload["response_construction"] = validate_construction_display(
            payload["response_construction"]
        )
    _validate_common_displayed_plan_fields(payload, remote=remote)
    if (
        function_tool_request_schema_id(payload["execution_profile"])
        != payload["request_schema_id"]
    ):
        raise SequentialRunChallengeValidationError(
            "function-tool profile and request schema differ."
        )
    payload["request"] = _validate_agent_request(payload["request"])
    if remote:
        try:
            validate_remote_prepare_context(payload)
        except ValueError, KeyError, TypeError:
            raise SequentialRunChallengeValidationError(
                "remote initial context is invalid."
            ) from None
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
        item.payload["effective_policy"]["operation_approval_class"]
        not in ({"per_operation", "run_delegated"} if delegated else {"per_operation"})
        for item in bindings.bindings
    ):
        raise SequentialRunChallengeValidationError("function-tool consent binding set is invalid.")
    payload["function_tool_bindings"] = [item.payload for item in bindings.bindings]
    if delegated:
        payload["function_tool_delegations"] = validate_tool_delegation_requests(
            payload["function_tool_delegations"], bindings=bindings, displayed=True
        )
        require_tool_delegation_deadline(payload)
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
    request_is_function_tool = is_function_tool_variant(prepare, "prepare_request")
    plan_is_function_tool = is_function_tool_variant(plan, "plan")
    if request_is_function_tool != plan_is_function_tool or (
        request_is_function_tool
        and (
            any(prepare[name] != plan[name] for name in _PROFILE_FIELDS)
            or function_tool_challenge_schema("plan", function_tools=prepare, legacy="")
            != plan["schema_id"]
        )
    ):
        raise SequentialRunChallengeValidationError(
            "function-tool packet and plan do not correlate."
        )
    if is_remote_function_tool_variant(prepare, "prepare_request") and (
        prepare["remote_channel"] != plan["remote_channel"]
    ):
        raise SequentialRunChallengeValidationError("remote packet and plan do not correlate.")
    if request_is_function_tool and "function_tool_delegations" in prepare:
        displayed = [
            {key: item for key, item in entry.items() if key != "destination"}
            for entry in plan["function_tool_delegations"]
        ]
        if prepare["function_tool_delegations"] != freeze(displayed):
            raise SequentialRunChallengeValidationError("function-tool request sets differ.")
    if (
        request_is_function_tool
        and "response_construction" in prepare
        and (prepare["response_construction"] != plan["response_construction"]["selection"])
    ):
        raise SequentialRunChallengeValidationError("function-tool construction selections differ.")


def _validate_profile_request(payload: Mapping[str, Any]) -> None:
    validate_preset_id(payload["saved_profile_id"])
    validate_preset_revision(payload["saved_profile_revision"])
    sha256("function_tool_binding_set_digest", payload["function_tool_binding_set_digest"])
    request = payload["request"]
    turn = request.get("metadata", {}).get("branespace.conversation_turn.v1")
    if (
        "attachments" in request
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
