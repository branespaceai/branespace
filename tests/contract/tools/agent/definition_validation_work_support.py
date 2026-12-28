"""Model scope construction validates each current definition once, without caching."""

from __future__ import annotations

from uuid import UUID

from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import (
    AgentToolDefinition,
)
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest

from .test_binding_authority import (
    remote_binding_payload,
    typed_binding_payload,
)


def binding_set(kinds=("remote", "remote", "remote")):
    bindings = []
    for ordinal, kind in enumerate(kinds, 1):
        value = typed_binding_payload() if kind == "typed" else remote_binding_payload()
        value.update(binding_id=str(UUID(int=ordinal)), ordinal=ordinal)
        definition = AgentToolDefinition.create(
            tool_alias=f"tool_{ordinal:04d}",
            public_name=value["public_name"],
            public_description=value["public_description"],
            arguments_schema=AgentToolArgumentsSchema.from_canonical_json(
                value["arguments_schema_canonical_json"]
            ),
        )
        value.update({key: item for key, item in definition.payload.items() if key != "tool_alias"})
        if kind == "remote":
            value["remote_tool_id"] += str(ordinal)
            value["observed_remote_definition_digest"] = tool_value_digest(
                "agent.tool.remote_definition.v1",
                {
                    key: value[key]
                    for key in (
                        "remote_tool_id",
                        "public_name",
                        "public_description",
                        "arguments_schema_digest",
                        "arguments_schema_canonical_json",
                    )
                },
            )
        bindings.append(SavedToolBinding(value))
    return SavedToolBindingSet(tuple(bindings))
