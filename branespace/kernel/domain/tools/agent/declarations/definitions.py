from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    BOUND_TOOL_DEFINITION_SCHEMA_ID,
    MAX_DEFINITION_SET_BYTES,
    MAX_SELECTED_TOOLS,
    AgentToolContractValidationError,
    require_digest,
    require_tool_alias,
)

DEFINITION_FIELDS = frozenset(
    {
        "tool_alias",
        "public_name",
        "public_description",
        "arguments_schema_digest",
        "arguments_schema_canonical_json",
        "definition_digest",
    }
)


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolDefinition:
    """Immutable display/schema data; this value is never invocation authority."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = self.payload
        if not isinstance(value, Mapping) or set(value) != DEFINITION_FIELDS:
            raise AgentToolContractValidationError("invalid_tool_definition")
        schema = AgentToolArgumentsSchema.from_canonical_json(
            value["arguments_schema_canonical_json"]
        )
        fields = {
            "tool_alias": require_tool_alias(value["tool_alias"]),
            "public_name": bounded_text(value["public_name"], 128, minimum=1),
            "public_description": bounded_text(value["public_description"], 2048),
            "arguments_schema_digest": require_digest(value["arguments_schema_digest"]),
            "arguments_schema_canonical_json": schema.canonical_json,
        }
        if schema.digest != fields["arguments_schema_digest"]:
            raise AgentToolContractValidationError("arguments_schema_digest_mismatch")
        expected = tool_value_digest(BOUND_TOOL_DEFINITION_SCHEMA_ID, fields)
        if require_digest(value["definition_digest"]) != expected:
            raise AgentToolContractValidationError("definition_digest_mismatch")
        object.__setattr__(
            self, "payload", freeze_json_like(fields | {"definition_digest": expected})
        )

    @classmethod
    def create(
        cls,
        *,
        tool_alias: str,
        public_name: str,
        public_description: str,
        arguments_schema: AgentToolArgumentsSchema,
    ) -> AgentToolDefinition:
        if not isinstance(arguments_schema, AgentToolArgumentsSchema):
            raise AgentToolContractValidationError("arguments_schema_invalid")
        fields = {
            "tool_alias": require_tool_alias(tool_alias),
            "public_name": bounded_text(public_name, 128, minimum=1),
            "public_description": bounded_text(public_description, 2048),
            "arguments_schema_digest": arguments_schema.digest,
            "arguments_schema_canonical_json": arguments_schema.canonical_json,
        }
        return cls(
            fields
            | {
                "definition_digest": tool_value_digest(BOUND_TOOL_DEFINITION_SCHEMA_ID, fields),
            }
        )


def validate_tool_definitions(value: Any) -> Any:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise AgentToolContractValidationError("invalid_tool_definitions")
    if len(value) > MAX_SELECTED_TOOLS:
        raise AgentToolContractValidationError("tool_definition_limit_exceeded")
    frozen = bounded_json_value(value, maximum_bytes=MAX_DEFINITION_SET_BYTES)
    definitions = [AgentToolDefinition(item).payload for item in frozen]
    aliases = [item["tool_alias"] for item in definitions]
    if aliases != sorted(set(aliases)):
        raise AgentToolContractValidationError("tool_definition_order_invalid")
    return freeze_json_like(definitions)


def tool_definition_set_digest(binding_set_digest: str, definitions: Any) -> str:
    return tool_value_digest(
        "agent.tool.definition_set.v1",
        {
            "saved_profile_tool_binding_set_digest": require_digest(binding_set_digest),
            "tool_definitions": validate_tool_definitions(definitions),
        },
    )
