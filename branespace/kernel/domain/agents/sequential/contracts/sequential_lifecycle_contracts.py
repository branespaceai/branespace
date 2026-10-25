"""Closed ADR-123 Move, terminal, observation, and response values."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, final

from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_MAX_PROVIDER_RESULT_BYTES,
    AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_INTENT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_MODEL_INPUT_SELECTION_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MOVE_METADATA_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_OBSERVATION_CLAIM_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_OBSERVATION_TERMINAL_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_TERMINAL_CLOSURE_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    CANCELLATION_REASONS,
    FAILURE_REASONS,
    AgentRunSequentialContractValidationError,
    canonical_limit,
    common_durable_identity,
    durable_flags,
    enum,
    exact_array,
    exact_object,
    freeze,
    integer,
    literal,
    local_initiator,
    optional_uuid,
    schema,
    sha256,
    text,
    timestamp,
    uuid,
    validate_text_blocks,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.models.model_inference import MODEL_INFER_REQUEST_SCHEMA_ID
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
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    MODEL_TOOLS_SCOPE_ID,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
    UNIFIED_MODEL_TOOLS_SCOPE_ID,
)

AGENT_RUN_SEQUENTIAL_MAX_COMPUTER_ALLOWANCE = MAX_EXACT_INTEGER

_MOVE_METADATA_COMMON_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "invocation_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
        "delegation_id",
        "delegation_scope_digest",
        "delegation_revision_at_admission",
        "move_role",
        "role_binding_digest",
        "payload_persisted",
        "response_data_persisted",
    }
)
_MOVE_METADATA_VARIANT_FIELDS = {
    "memory_recall": frozenset(
        {"memory_provider_id", "memory_plugin_id", "memory_authority_scope_digest"}
    ),
    "model_inference": frozenset(
        {
            "model_provider_id",
            "model_provider_plugin_id",
            "model_id",
            "model_authority_scope_digest",
        }
    ),
    "computer_execution": frozenset(
        {
            "computer_provider_id",
            "computer_provider_plugin_id",
            "resource_reference",
            "allowance_ordinal",
        }
    ),
    "image_generation": frozenset(
        {
            "image_generation_provider_id",
            "image_generation_provider_plugin_id",
            "image_generation_model_id",
            "image_generation_authority_scope_digest",
        }
    ),
    "web_search": frozenset(
        {
            "web_search_provider_id",
            "web_search_provider_plugin_id",
            "web_search_model_id",
            "web_search_authority_scope_digest",
        }
    ),
}
_MODEL_INPUT_SELECTION_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
        "authority_scope_digest",
        "memory_mode",
        "memory_recall_move_id",
        "layout_entries",
        "payload_persisted",
        "response_data_persisted",
    }
)
_MODEL_INPUT_LAYOUT_ENTRY_FIELDS = frozenset({"position", "kind", "handle_ordinal"})
_MODEL_INFERENCE_INTENT_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "invocation_id",
        "child_model_invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "model_input_selection_event_id",
        "initiator",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
        "execution_profile",
        "binding_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
        "model_authority_scope_schema_id",
        "model_authority_scope_digest",
        "request_schema_id",
        "response_schema_id",
        "payload_persisted",
        "response_data_persisted",
    }
)
_TERMINAL_CLOSURE_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "terminal_kind",
        "invocation_id",
        "job_id",
        "run_id",
        "initiator",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
        "authority_scope_digest",
        "delegation_id",
        "delegation_scope_digest",
        "delegation_revision_before_close",
        "completed_prefix_count",
        "tail_move_id",
        "tail_move_sequence",
        "tail_move_type",
        "tail_intent_event_id",
        "tail_terminal_event_id",
        "tail_trace_event_id",
        "tail_relation_id",
        "reason_code",
        "worker_termination_proven",
        "outer_trace_recorded",
        "payload_persisted",
        "response_data_persisted",
        "recorded_at",
    }
)
_OBSERVATION_CLAIM_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "invocation_id",
        "job_id",
        "run_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
        "authority_scope_digest",
        "memory_observe_provider_id",
        "memory_observe_binding_digest",
        "memory_scope_digest",
        "parent_operation_id",
        "payload_persisted",
        "response_data_persisted",
        "recorded_at",
    }
)
_OBSERVATION_TERMINAL_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "invocation_id",
        "job_id",
        "run_id",
        "claim_event_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
        "authority_scope_digest",
        "memory_observe_provider_id",
        "memory_observe_binding_digest",
        "memory_scope_digest",
        "observation_lane_state",
        "memory_intent_event_id",
        "memory_outcome_event_id",
        "payload_persisted",
        "response_data_persisted",
        "recorded_at",
    }
)
_RESPONSE_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "job_id",
        "run_id",
        "move_count",
        "final_move_id",
        "output",
    }
)


@dataclass(frozen=True, slots=True, repr=False)
class _LifecycleValue:
    payload: Mapping[str, Any] = field(repr=False)

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"


def _value_class(validator: Any) -> Any:
    def __post_init__(self: Any) -> None:
        object.__setattr__(self, "payload", validator(self.payload))

    return __post_init__


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialMoveMetadata(_LifecycleValue):
    __post_init__ = _value_class(
        lambda value: validate_agent_run_sequential_move_metadata_payload(value)
    )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialModelInputSelection(_LifecycleValue):
    __post_init__ = _value_class(
        lambda value: validate_agent_run_sequential_model_input_selection_payload(value)
    )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialModelInferenceIntent(_LifecycleValue):
    __post_init__ = _value_class(
        lambda value: validate_agent_run_sequential_model_inference_intent_payload(value)
    )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialTerminalClosure(_LifecycleValue):
    __post_init__ = _value_class(
        lambda value: validate_agent_run_sequential_terminal_closure_payload(value)
    )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialObservationClaim(_LifecycleValue):
    __post_init__ = _value_class(
        lambda value: validate_agent_run_sequential_observation_claim_payload(value)
    )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialObservationTerminal(_LifecycleValue):
    __post_init__ = _value_class(
        lambda value: validate_agent_run_sequential_observation_terminal_payload(value)
    )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialResponse(_LifecycleValue):
    __post_init__ = _value_class(
        lambda value: validate_agent_run_sequential_response_payload(value)
    )


def validate_agent_run_sequential_move_metadata_payload(payload: Any) -> Mapping[str, Any]:
    if type(payload) not in {dict, MappingProxyType}:
        raise AgentRunSequentialContractValidationError("Move metadata must be an exact object.")
    role = payload.get("move_role")
    if role not in _MOVE_METADATA_VARIANT_FIELDS:
        raise AgentRunSequentialContractValidationError("Move metadata role is unsupported.")
    value = exact_object(
        payload,
        _MOVE_METADATA_COMMON_FIELDS | _MOVE_METADATA_VARIANT_FIELDS[role],
        "Move metadata",
    )
    schema(value, AGENT_RUN_SEQUENTIAL_MOVE_METADATA_SCHEMA_ID)
    enum("move_role", value["move_role"], set(_MOVE_METADATA_VARIANT_FIELDS))
    common_durable_identity(value)
    text("authority_scope_schema_id", value["authority_scope_schema_id"])
    uuid("delegation_id", value["delegation_id"])
    sha256("delegation_scope_digest", value["delegation_scope_digest"])
    integer(
        "delegation_revision_at_admission", value["delegation_revision_at_admission"], minimum=1
    )
    sha256("role_binding_digest", value["role_binding_digest"])
    durable_flags(value)
    if role == "memory_recall":
        text("memory_provider_id", value["memory_provider_id"])
        text("memory_plugin_id", value["memory_plugin_id"])
        sha256("memory_authority_scope_digest", value["memory_authority_scope_digest"])
    elif role == "model_inference":
        text("model_provider_id", value["model_provider_id"])
        text("model_provider_plugin_id", value["model_provider_plugin_id"])
        text("model_id", value["model_id"])
        sha256("model_authority_scope_digest", value["model_authority_scope_digest"])
    elif role == "computer_execution":
        text("computer_provider_id", value["computer_provider_id"])
        text("computer_provider_plugin_id", value["computer_provider_plugin_id"])
        uuid("resource_reference", value["resource_reference"])
        integer(
            "allowance_ordinal",
            value["allowance_ordinal"],
            minimum=1,
            maximum=AGENT_RUN_SEQUENTIAL_MAX_COMPUTER_ALLOWANCE,
        )
    elif role == "image_generation":
        text("image_generation_provider_id", value["image_generation_provider_id"])
        text(
            "image_generation_provider_plugin_id",
            value["image_generation_provider_plugin_id"],
        )
        text("image_generation_model_id", value["image_generation_model_id"])
        sha256(
            "image_generation_authority_scope_digest",
            value["image_generation_authority_scope_digest"],
        )
    else:
        text("web_search_provider_id", value["web_search_provider_id"])
        text("web_search_provider_plugin_id", value["web_search_provider_plugin_id"])
        text("web_search_model_id", value["web_search_model_id"])
        sha256(
            "web_search_authority_scope_digest",
            value["web_search_authority_scope_digest"],
        )
    return freeze(value)


def validate_agent_run_sequential_model_input_selection_payload(payload: Any) -> Mapping[str, Any]:
    instructed = (
        isinstance(payload, Mapping)
        and payload.get("schema_id") == "agent.run.sequential.model_input_selection.v3"
    )
    composed = isinstance(payload, Mapping) and payload.get("schema_id") in {
        "agent.run.sequential.model_input_selection.v2",
        "agent.run.sequential.model_input_selection.v3",
    }
    fields = _MODEL_INPUT_SELECTION_FIELDS | ({"text_composition"} if composed else set())
    if instructed:
        fields |= {"instruction_entries"}
    value = exact_object(payload, fields, "model-input selection")
    if composed:
        version = 3 if instructed else 2
        literal(
            "schema_id",
            value["schema_id"],
            f"agent.run.sequential.model_input_selection.v{version}",
        )
        literal("schema_version", value["schema_version"], version)
        literal("text_composition", value["text_composition"], "ordered_text.v1")
        enum(
            "execution_profile",
            value["execution_profile"],
            {INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE, UNIFIED_FUNCTION_TOOLS_PROFILE}
            if instructed
            else {
                FUNCTION_TOOLS_PROFILE,
                CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            },
        )
    else:
        schema(value, AGENT_RUN_SEQUENTIAL_MODEL_INPUT_SELECTION_SCHEMA_ID)
    common_durable_identity(value)
    if not instructed and value["execution_profile"] in {
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
    }:
        raise AgentRunSequentialContractValidationError(
            "instruction profile requires selection v3."
        )
    for field_name in ("job_id", "run_id", "move_id"):
        uuid(field_name, value[field_name])
    mode = enum("memory_mode", value["memory_mode"], {"disabled", "bound"})
    recall_move_id = optional_uuid("memory_recall_move_id", value["memory_recall_move_id"])
    entries = exact_array(value["layout_entries"], "layout_entries")
    if not entries:
        raise AgentRunSequentialContractValidationError("layout_entries must not be empty.")
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    if instructed:
        instruction_entries = exact_array(value["instruction_entries"], "instruction_entries")
        if not instruction_entries:
            raise AgentRunSequentialContractValidationError(
                "instruction_entries must not be empty."
            )
        normalized_instructions = []
        for position, item in enumerate(instruction_entries, start=1):
            entry = exact_object(item, _MODEL_INPUT_LAYOUT_ENTRY_FIELDS, "instruction entry")
            literal("position", entry["position"], position)
            literal("kind", entry["kind"], "transient")
            ordinal = integer("handle_ordinal", entry["handle_ordinal"], minimum=0)
            key = ("transient", ordinal)
            if key in seen:
                raise AgentRunSequentialContractValidationError(
                    "instruction_entries repeat a handle."
                )
            seen.add(key)
            normalized_instructions.append(entry)
        value["instruction_entries"] = normalized_instructions
    memory_present = False
    for expected_position, item in enumerate(entries, start=1):
        entry = exact_object(item, _MODEL_INPUT_LAYOUT_ENTRY_FIELDS, "layout entry")
        literal("position", entry["position"], expected_position)
        kind = enum("kind", entry["kind"], {"base", "memory", "transient", "history"})
        ordinal = integer("handle_ordinal", entry["handle_ordinal"], minimum=0)
        key = (kind, ordinal)
        if key in seen:
            raise AgentRunSequentialContractValidationError("layout_entries repeat a handle.")
        seen.add(key)
        memory_present = memory_present or kind == "memory"
        normalized.append(entry)
    if memory_present != (recall_move_id is not None):
        raise AgentRunSequentialContractValidationError(
            "memory_recall_move_id and Memory layout entries are inconsistent."
        )
    if mode == "disabled" and memory_present:
        raise AgentRunSequentialContractValidationError(
            "disabled Memory mode forbids Memory layout entries."
        )
    value["layout_entries"] = normalized
    durable_flags(value)
    return freeze(value)


def validate_agent_run_sequential_model_inference_intent_payload(payload: Any) -> Mapping[str, Any]:
    value = exact_object(payload, _MODEL_INFERENCE_INTENT_FIELDS, "model inference intent")
    schema(value, AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_INTENT_SCHEMA_ID)
    common_durable_identity(value)
    for field_name in (
        "child_model_invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "model_input_selection_event_id",
    ):
        uuid(field_name, value[field_name])
    value["initiator"] = local_initiator(
        value["initiator"],
        remote=isinstance(value["initiator"], Mapping)
        and value["initiator"].get("kind") == "remote_channel",
    )
    for field_name in (
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
        "authority_scope_schema_id",
        "model_authority_scope_schema_id",
    ):
        text(field_name, value[field_name])
    sha256("model_authority_scope_digest", value["model_authority_scope_digest"])
    tool_contract = {
        FUNCTION_TOOLS_PROFILE: (MODEL_INFER_TOOLS_REQUEST_SCHEMA_ID, MODEL_TOOLS_SCOPE_ID),
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE: (
            MODEL_INFER_CONTEXTUAL_TOOLS_REQUEST_SCHEMA_ID,
            CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
        ),
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE: (
            MODEL_INFER_CONTEXTUAL_TOOLS_V2_REQUEST_SCHEMA_ID,
            OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
        ),
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE: (
            MODEL_INFER_CONTEXTUAL_TOOLS_V3_REQUEST_SCHEMA_ID,
            INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
        ),
        UNIFIED_FUNCTION_TOOLS_PROFILE: (
            MODEL_INFER_CONTEXTUAL_TOOLS_V4_REQUEST_SCHEMA_ID,
            UNIFIED_MODEL_TOOLS_SCOPE_ID,
        ),
    }.get(value["execution_profile"])
    if tool_contract is not None:
        request, authority = tool_contract
        literal("request_schema_id", value["request_schema_id"], request)
        literal(
            "response_schema_id",
            value["response_schema_id"],
            MODEL_INFER_UNIFIED_TOOLS_RESPONSE_SCHEMA_ID
            if value["execution_profile"] == UNIFIED_FUNCTION_TOOLS_PROFILE
            else MODEL_INFER_TOOLS_RESPONSE_SCHEMA_ID,
        )
        literal(
            "model_authority_scope_schema_id", value["model_authority_scope_schema_id"], authority
        )
    else:
        if value["request_schema_id"] not in {
            MODEL_INFER_REQUEST_SCHEMA_ID,
            MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
        }:
            raise AgentRunSequentialContractValidationError("request_schema_id is unsupported.")
        literal("response_schema_id", value["response_schema_id"], "model.infer.response.v1")
    durable_flags(value)
    return freeze(value)


def validate_agent_run_sequential_terminal_closure_payload(payload: Any) -> Mapping[str, Any]:
    value = exact_object(payload, _TERMINAL_CLOSURE_FIELDS, "terminal closure")
    schema(value, AGENT_RUN_SEQUENTIAL_TERMINAL_CLOSURE_SCHEMA_ID)
    common_durable_identity(value)
    for field_name in ("job_id", "run_id", "delegation_id"):
        uuid(field_name, value[field_name])
    value["initiator"] = local_initiator(
        value["initiator"],
        remote=isinstance(value["initiator"], Mapping)
        and value["initiator"].get("kind") == "remote_channel",
    )
    sha256("delegation_scope_digest", value["delegation_scope_digest"])
    integer(
        "delegation_revision_before_close", value["delegation_revision_before_close"], minimum=1
    )
    prefix = integer("completed_prefix_count", value["completed_prefix_count"], minimum=0)
    kind = enum("terminal_kind", value["terminal_kind"], {"failed", "cancelled"})
    enum(
        "reason_code",
        value["reason_code"],
        FAILURE_REASONS if kind == "failed" else CANCELLATION_REASONS,
    )
    tail_id = optional_uuid("tail_move_id", value["tail_move_id"])
    tail_sequence = value["tail_move_sequence"]
    tail_type = value["tail_move_type"]
    tail_intent = optional_uuid("tail_intent_event_id", value["tail_intent_event_id"])
    tail_terminal = optional_uuid("tail_terminal_event_id", value["tail_terminal_event_id"])
    tail_trace = optional_uuid("tail_trace_event_id", value["tail_trace_event_id"])
    if value["tail_relation_id"] is not None:
        raise AgentRunSequentialContractValidationError("tail_relation_id must be null.")
    if tail_id is None:
        if any(
            item is not None
            for item in (tail_sequence, tail_type, tail_intent, tail_terminal, tail_trace)
        ):
            raise AgentRunSequentialContractValidationError(
                "terminal closure tail fields are inconsistent."
            )
    else:
        literal("tail_move_sequence", tail_sequence, prefix + 1)
        enum(
            "tail_move_type",
            tail_type,
            {
                AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
                AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
                AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
                AGENT_RUN_SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
            },
        )
        if tail_intent is None:
            raise AgentRunSequentialContractValidationError("failed tail requires an intent event.")
        if tail_type == AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE and tail_trace is not None:
            raise AgentRunSequentialContractValidationError(
                "Memory failed tail forbids a model trace."
            )
        if (
            tail_type == AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
            and tail_trace is not None
            and tail_terminal is None
        ):
            raise AgentRunSequentialContractValidationError(
                "model failed tail trace requires a terminal event."
            )
        if tail_type in {
            AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
            AGENT_RUN_SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
        } and (tail_terminal is not None or tail_trace is None):
            raise AgentRunSequentialContractValidationError(
                "native-tool failed tail requires exactly its invocation trace."
            )
        ids = tuple(
            item for item in (tail_id, tail_intent, tail_terminal, tail_trace) if item is not None
        )
        if len(ids) != len(set(ids)):
            raise AgentRunSequentialContractValidationError(
                "terminal closure tail fact ids must be unique."
            )
    literal("worker_termination_proven", value["worker_termination_proven"], True)
    literal("outer_trace_recorded", value["outer_trace_recorded"], False)
    durable_flags(value)
    timestamp("recorded_at", value["recorded_at"])
    return freeze(value)


def validate_agent_run_sequential_observation_claim_payload(payload: Any) -> Mapping[str, Any]:
    value = exact_object(payload, _OBSERVATION_CLAIM_FIELDS, "observation claim")
    schema(value, AGENT_RUN_SEQUENTIAL_OBSERVATION_CLAIM_SCHEMA_ID)
    common_durable_identity(value)
    for field_name in ("job_id", "run_id", "parent_operation_id"):
        uuid(field_name, value[field_name])
    if value["parent_operation_id"] != value["invocation_id"]:
        raise AgentRunSequentialContractValidationError(
            "parent_operation_id must equal invocation_id."
        )
    text("memory_observe_provider_id", value["memory_observe_provider_id"])
    sha256("memory_observe_binding_digest", value["memory_observe_binding_digest"])
    sha256("memory_scope_digest", value["memory_scope_digest"])
    durable_flags(value)
    timestamp("recorded_at", value["recorded_at"])
    return freeze(value)


def validate_agent_run_sequential_observation_terminal_payload(payload: Any) -> Mapping[str, Any]:
    value = exact_object(payload, _OBSERVATION_TERMINAL_FIELDS, "observation terminal")
    schema(value, AGENT_RUN_SEQUENTIAL_OBSERVATION_TERMINAL_SCHEMA_ID)
    common_durable_identity(value)
    for field_name in ("job_id", "run_id", "claim_event_id"):
        uuid(field_name, value[field_name])
    text("memory_observe_provider_id", value["memory_observe_provider_id"])
    sha256("memory_observe_binding_digest", value["memory_observe_binding_digest"])
    sha256("memory_scope_digest", value["memory_scope_digest"])
    state = enum(
        "observation_lane_state",
        value["observation_lane_state"],
        {"succeeded", "failed", "outcome_unknown"},
    )
    intent_id = optional_uuid("memory_intent_event_id", value["memory_intent_event_id"])
    outcome_id = optional_uuid("memory_outcome_event_id", value["memory_outcome_event_id"])
    if outcome_id is not None and intent_id is None:
        raise AgentRunSequentialContractValidationError(
            "Memory outcome event requires its intent event."
        )
    if intent_id is not None and intent_id == outcome_id:
        raise AgentRunSequentialContractValidationError(
            "Memory observation fact ids must be unique."
        )
    if state == "succeeded" and (intent_id is None or outcome_id is None):
        raise AgentRunSequentialContractValidationError(
            "successful observation requires intent and outcome facts."
        )
    if state == "failed" and ((intent_id is None) != (outcome_id is None)):
        raise AgentRunSequentialContractValidationError(
            "failed observation facts must be both present or both absent."
        )
    durable_flags(value)
    timestamp("recorded_at", value["recorded_at"])
    return freeze(value)


def validate_agent_run_sequential_response_payload(payload: Any) -> Mapping[str, Any]:
    value = exact_object(payload, _RESPONSE_FIELDS, "sequential response")
    schema(value, AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID)
    uuid("job_id", value["job_id"])
    uuid("run_id", value["run_id"])
    move_count = integer("move_count", value["move_count"], minimum=0)
    final_move_id = optional_uuid("final_move_id", value["final_move_id"])
    if (move_count == 0) != (final_move_id is None):
        raise AgentRunSequentialContractValidationError(
            "move_count and final_move_id are inconsistent."
        )
    value["output"] = validate_text_blocks(
        value["output"],
        label="sequential response output",
        allow_empty_text=False,
    )
    canonical_limit(
        {"schema_version": 1, "output": value["output"]},
        maximum=AGENT_RUN_SEQUENTIAL_MAX_PROVIDER_RESULT_BYTES,
        label="agent provider result",
    )
    return freeze(value)
