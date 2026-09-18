from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agent_tools.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.agent_tools.values.json_values import (
    bounded_json_value,
    bounded_text,
    parse_bounded_json,
    tool_value_digest,
)
from branespace.kernel.domain.agent_tools.values.primitives import (
    MAX_CATALOG_TOOLS,
    AgentToolContractValidationError,
    require_digest,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray, freeze_json_like

MCP_CATALOG_READ_CAPABILITY_NAME = "mcp.catalog.read"
MCP_CATALOG_READ_CONTRACT_ID = "mcp.catalog.read.v1"
MCP_CATALOG_READ_CONTRACT_DIGEST = (
    "sha256:0efca1873d7576b60d48c596e94d5aa4dddae99cde9d8e9ef401c7341f45bff7"
)
MCP_CATALOG_READ_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.tools"
MCP_CATALOG_READ_SEMANTIC_PROFILE_ID = "mcp.catalog.read.semantics.v1"
MCP_CATALOG_READ_REQUEST_SCHEMA_ID = "mcp.catalog.read.request.v1"
MCP_CATALOG_READ_RESPONSE_SCHEMA_ID = "mcp.catalog.read.response.v1"
MAX_CATALOG_BYTES = 1_048_576
MAX_CATALOG_PAGES = 16
_DEFINITION_FIELDS = frozenset(
    {
        "remote_tool_id",
        "public_name",
        "public_description",
        "arguments_schema_canonical_json",
        "arguments_schema_digest",
        "definition_digest",
    }
)
MCP_CATALOG_FAILURE_CODES = frozenset(
    {
        "provider_unavailable",
        "catalog_invalid",
        "catalog_limit_exceeded",
        "endpoint_rejected",
        "authorization_required",
        "credential_reflection_blocked",
    }
)


def validate_remote_tool_definition(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or set(value) != _DEFINITION_FIELDS:
        raise AgentToolContractValidationError("invalid_remote_definition")
    schema = AgentToolArgumentsSchema.from_canonical_json(value["arguments_schema_canonical_json"])
    fields = {
        "remote_tool_id": bounded_text(value["remote_tool_id"], 255, minimum=1),
        "public_name": bounded_text(value["public_name"], 128, minimum=1),
        "public_description": bounded_text(value["public_description"], 2048),
        "arguments_schema_canonical_json": schema.canonical_json,
        "arguments_schema_digest": require_digest(value["arguments_schema_digest"]),
    }
    if schema.digest != fields["arguments_schema_digest"]:
        raise AgentToolContractValidationError("arguments_schema_digest_mismatch")
    expected = tool_value_digest("agent.tool.remote_definition.v1", fields)
    if require_digest(value["definition_digest"]) != expected:
        raise AgentToolContractValidationError("definition_digest_mismatch")
    return freeze_json_like(fields | {"definition_digest": expected})


def validate_mcp_catalog_read_request_payload(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or set(value) != {"schema_version"}:
        raise AgentToolContractValidationError("invalid_catalog_request")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise AgentToolContractValidationError("invalid_catalog_request")
    return freeze_json_like({"schema_version": 1})


def validate_mcp_catalog_read_response_payload(value: Any) -> Mapping[str, Any]:
    value = bounded_json_value(value, maximum_bytes=6 * MAX_CATALOG_BYTES + 4096, maximum_depth=4)
    if not isinstance(value, Mapping) or type(value.get("schema_version")) is not int:
        raise AgentToolContractValidationError("invalid_catalog_response")
    if value["schema_version"] != 1:
        raise AgentToolContractValidationError("invalid_catalog_response")
    common = {"schema_version", "status"}
    if value.get("status") == "failed":
        if set(value) != common | {"failure_code"} or not isinstance(value["failure_code"], str):
            raise AgentToolContractValidationError("invalid_catalog_response")
        if value["failure_code"] not in MCP_CATALOG_FAILURE_CODES:
            raise AgentToolContractValidationError("invalid_catalog_response")
        return value
    if value.get("status") != "succeeded" or set(value) != common | {
        "catalog_canonical_json",
        "observed_catalog_digest",
        "tool_count",
    }:
        raise AgentToolContractValidationError("invalid_catalog_response")
    catalog = parse_bounded_json(
        value["catalog_canonical_json"], maximum_bytes=MAX_CATALOG_BYTES, require_canonical=True
    )
    if not isinstance(catalog, FrozenJsonArray) or len(catalog) > MAX_CATALOG_TOOLS:
        raise AgentToolContractValidationError("catalog_limit_exceeded")
    if type(value["tool_count"]) is not int or value["tool_count"] != len(catalog):
        raise AgentToolContractValidationError("catalog_count_mismatch")
    definitions = [validate_remote_tool_definition(item) for item in catalog]
    names = [item["remote_tool_id"] for item in definitions]
    if names != sorted(set(names)):
        raise AgentToolContractValidationError("catalog_identity_invalid")
    digest = tool_value_digest("agent.tool.remote_catalog.v1", definitions)
    if require_digest(value["observed_catalog_digest"]) != digest:
        raise AgentToolContractValidationError("catalog_digest_mismatch")
    return value


@dataclass(frozen=True, slots=True)
class McpCatalogReadRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_mcp_catalog_read_request_payload(self.payload))

    @classmethod
    def from_payload(cls, value: Any) -> McpCatalogReadRequest:
        return cls(value)

    @property
    def digest(self) -> str:
        return tool_value_digest(MCP_CATALOG_READ_REQUEST_SCHEMA_ID, self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class McpCatalogReadResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "payload", validate_mcp_catalog_read_response_payload(self.payload)
        )

    @classmethod
    def from_payload(cls, value: Any) -> McpCatalogReadResponse:
        return cls(value)

    @classmethod
    def from_definitions(cls, definitions: Sequence[Mapping[str, Any]]) -> McpCatalogReadResponse:
        """Encode complete normalized definitions using the steward's exact preimages.

        The caller supplies the five definition fields preceding definition_digest.
        This pure constructor grants neither catalog publication nor invocation.
        """
        if (
            not isinstance(definitions, Sequence)
            or isinstance(definitions, str | bytes)
            or len(definitions) > MAX_CATALOG_TOOLS
        ):
            raise AgentToolContractValidationError("catalog_limit_exceeded")
        result = []
        for item in definitions:
            item = bounded_json_value(item)
            if not isinstance(item, Mapping) or set(item) != _DEFINITION_FIELDS - {
                "definition_digest"
            }:
                raise AgentToolContractValidationError("invalid_remote_definition")
            result.append(
                validate_remote_tool_definition(
                    dict(item)
                    | {
                        "definition_digest": tool_value_digest(
                            "agent.tool.remote_definition.v1", item
                        )
                    }
                )
            )
        result.sort(key=lambda item: item["remote_tool_id"])
        return cls(
            {
                "schema_version": 1,
                "status": "succeeded",
                "catalog_canonical_json": canonical_json_bytes(result).decode("utf-8"),
                "observed_catalog_digest": tool_value_digest(
                    "agent.tool.remote_catalog.v1", result
                ),
                "tool_count": len(result),
            }
        )
