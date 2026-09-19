"""Metadata-only durable facts for closed sequential image/search Moves."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AgentRunSequentialContractValidationError,
    durable_flags,
    enum,
    exact_object,
    freeze,
    literal,
    profile,
    schema,
    sha256,
    text,
    uuid,
)
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from branespace.kernel.domain.tools.capabilities.web_search import WEB_SEARCH_CAPABILITY_NAME

SEQUENTIAL_NATIVE_TOOL_EVENT_SOURCE = "kernel.agent.runtime"
SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE = "kernel.agent.run.sequential.native_tool.intent_recorded"
SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE = "agent.run.sequential.native_tool_invocation.v1"
SEQUENTIAL_NATIVE_TOOL_INTENT_SCHEMA_ID = "agent.run.sequential.native_tool_intent.v1"

_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "move_role",
        "capability_name",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "provider_id",
        "provider_plugin_id",
        "model_id",
        "execution_profile",
        "binding_digest",
        "role_binding_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
        "payload_persisted",
        "response_data_persisted",
    }
)
_ROLE_CAPABILITIES = {
    "image_generation": IMAGE_GENERATE_CAPABILITY_NAME,
    "web_search": WEB_SEARCH_CAPABILITY_NAME,
}


def sequential_native_tool_intent_payload(payload: Any) -> Mapping[str, Any]:
    value = exact_object(payload, _FIELDS, "native-tool intent")
    schema(value, SEQUENTIAL_NATIVE_TOOL_INTENT_SCHEMA_ID)
    for field_name in ("invocation_id", "job_id", "run_id", "move_id"):
        uuid(field_name, value[field_name])
    role = enum("move_role", value["move_role"], set(_ROLE_CAPABILITIES))
    literal("capability_name", value["capability_name"], _ROLE_CAPABILITIES[role])
    for field_name in (
        "agent_provider_id",
        "agent_provider_plugin_id",
        "provider_id",
        "provider_plugin_id",
        "model_id",
        "authority_scope_schema_id",
    ):
        text(field_name, value[field_name])
    profile(value)
    for field_name in (
        "binding_digest",
        "role_binding_digest",
        "authority_scope_digest",
    ):
        sha256(field_name, value[field_name])
    durable_flags(value)
    return freeze(value)


def sequential_native_tool_relation_participants(
    *,
    move_id: str,
    intent_event_id: str,
    trace_event_id: str,
) -> tuple[RelationParticipant, ...]:
    ids = (move_id, intent_event_id, trace_event_id)
    if any(type(value) is not str or not value for value in ids) or len(set(ids)) != 3:
        raise AgentRunSequentialContractValidationError(
            "native-tool relation identifiers are invalid."
        )
    return (
        RelationParticipant(
            role="native_tool_move",
            target_type=RelationTargetType.MOVE,
            target_id=move_id,
            position=1,
        ),
        RelationParticipant(
            role="native_tool_intent_event",
            target_type=RelationTargetType.EVENT,
            target_id=intent_event_id,
            position=2,
        ),
        RelationParticipant(
            role="native_tool_trace_event",
            target_type=RelationTargetType.EVENT,
            target_id=trace_event_id,
            position=3,
        ),
    )


__all__ = (
    "SEQUENTIAL_NATIVE_TOOL_EVENT_SOURCE",
    "SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE",
    "SEQUENTIAL_NATIVE_TOOL_INTENT_SCHEMA_ID",
    "SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE",
    "sequential_native_tool_intent_payload",
    "sequential_native_tool_relation_participants",
)
