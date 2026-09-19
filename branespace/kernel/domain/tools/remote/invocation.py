from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    parse_bounded_json,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_ARGUMENT_BYTES,
    MAX_RESULT_BYTES,
    AgentToolContractValidationError,
    require_digest,
)

MCP_TOOL_INVOKE_CAPABILITY_NAME = "mcp.tool.invoke"
MCP_TOOL_INVOKE_CONTRACT_ID = "mcp.tool.invoke.v1"
MCP_TOOL_INVOKE_CONTRACT_DIGEST = (
    "sha256:dfa337a5ec78c80d7ac316f61a58b36cf2d1f2d6127221ed5a95d4dc6aebc654"
)
MCP_TOOL_INVOKE_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.tools"
MCP_TOOL_INVOKE_SEMANTIC_PROFILE_ID = "mcp.tool.invoke.semantics.v1"
MCP_TOOL_INVOKE_REQUEST_SCHEMA_ID = "mcp.tool.invoke.request.v1"
MCP_TOOL_INVOKE_RESPONSE_SCHEMA_ID = "mcp.tool.invoke.response.v1"

_REQUEST_FIELDS = frozenset(
    {
        "schema_version",
        "observed_catalog_digest",
        "remote_tool_id",
        "definition_digest",
        "arguments_schema_digest",
        "arguments_schema_canonical_json",
        "arguments_canonical_json",
        "request_commitment_digest",
    }
)
_RESPONSE_FIELDS = frozenset(
    {
        "schema_version",
        "remote_tool_id",
        "definition_digest",
        "status",
        "request_commitment_digest",
        "dispatch_evidence",
    }
)
_FAILURES = frozenset(
    {
        "provider_unavailable",
        "tool_rejected",
        "tool_failed",
        "response_invalid",
        "authorization_required",
        "credential_reflection_blocked",
    }
)
_ABSENT = object()


def validate_mcp_tool_invoke_request_payload(value: Any) -> Mapping[str, Any]:
    value = bounded_json_value(value, maximum_bytes=6 * (MAX_ARGUMENT_BYTES + 16_384) + 4096)
    if not isinstance(value, Mapping) or set(value) != _REQUEST_FIELDS:
        raise AgentToolContractValidationError("invalid_remote_invocation_request")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise AgentToolContractValidationError("invalid_remote_invocation_request")
    bounded_text(value["remote_tool_id"], 255, minimum=1)
    for name in (
        "observed_catalog_digest",
        "definition_digest",
        "arguments_schema_digest",
        "request_commitment_digest",
    ):
        require_digest(value[name])
    schema = AgentToolArgumentsSchema.from_canonical_json(value["arguments_schema_canonical_json"])
    if value["arguments_schema_digest"] != schema.digest:
        raise AgentToolContractValidationError("arguments_schema_digest_mismatch")
    arguments = parse_bounded_json(value["arguments_canonical_json"], require_canonical=True)
    schema.validate_arguments(arguments)
    return value


def validate_mcp_tool_invoke_response_payload(value: Any) -> Mapping[str, Any]:
    value = bounded_json_value(value, maximum_bytes=6 * MAX_RESULT_BYTES + 4096, maximum_depth=4)
    if not isinstance(value, Mapping) or not set(value) >= _RESPONSE_FIELDS:
        raise AgentToolContractValidationError("invalid_remote_invocation_response")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise AgentToolContractValidationError("invalid_remote_invocation_response")
    bounded_text(value["remote_tool_id"], 255, minimum=1)
    require_digest(value["definition_digest"])
    require_digest(value["request_commitment_digest"])
    if value["dispatch_evidence"] not in ("proven_no_bytes_sent", "remote_response_received"):
        raise AgentToolContractValidationError("invalid_dispatch_evidence")
    if value["status"] == "failed":
        if set(value) != _RESPONSE_FIELDS | {"failure_code"}:
            raise AgentToolContractValidationError("invalid_remote_invocation_response")
        code = value["failure_code"]
        if not isinstance(code, str) or code not in _FAILURES:
            raise AgentToolContractValidationError("invalid_remote_invocation_response")
        return value
    content = {"result_text", "result_canonical_json"} & set(value)
    if (
        value["status"] != "succeeded"
        or not content
        or set(value) - (_RESPONSE_FIELDS | content | {"result_schema_digest"})
    ):
        raise AgentToolContractValidationError("invalid_remote_invocation_response")
    if value["dispatch_evidence"] != "remote_response_received":
        raise AgentToolContractValidationError("invalid_dispatch_evidence")
    size = 0
    for field in content:
        text = bounded_text(value[field], MAX_RESULT_BYTES)
        size += len(text.encode("utf-8"))
        if field == "result_canonical_json":
            parse_bounded_json(text, maximum_bytes=MAX_RESULT_BYTES, require_canonical=True)
    if size > MAX_RESULT_BYTES:
        raise AgentToolContractValidationError("tool_result_limit_exceeded")
    if "result_schema_digest" in value:
        require_digest(value["result_schema_digest"])
        if "result_canonical_json" not in content:
            raise AgentToolContractValidationError("unexpected_result_schema")
    return value


def validate_mcp_tool_invoke_response_for_request(
    response: Any, request: Any, *, result_schema: Mapping[str, Any] | None = None
) -> Mapping[str, Any]:
    """Check correlation; this function cannot attest to dispatch or bearer admission."""
    sent = validate_mcp_tool_invoke_request_payload(request)
    result = validate_mcp_tool_invoke_response_payload(response)
    for field in ("remote_tool_id", "definition_digest", "request_commitment_digest"):
        if result[field] != sent[field]:
            raise AgentToolContractValidationError("remote_response_correlation_mismatch")
    if result_schema is None:
        if "result_schema_digest" in result:
            raise AgentToolContractValidationError("unexpected_result_schema")
    elif result["status"] == "succeeded":
        schema = AgentToolArgumentsSchema(result_schema)
        expected = tool_value_digest("agent.tool.result_schema.v1", schema.schema)
        if result.get("result_schema_digest") != expected or "result_canonical_json" not in result:
            raise AgentToolContractValidationError("result_schema_digest_mismatch")
        schema.parse_arguments(result["result_canonical_json"])
    return result


@dataclass(frozen=True, slots=True, repr=False)
class McpToolInvokeRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_mcp_tool_invoke_request_payload(self.payload))

    @classmethod
    def from_payload(cls, value: Any) -> McpToolInvokeRequest:
        return cls(value)


@dataclass(frozen=True, slots=True, repr=False)
class McpToolInvokeResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_mcp_tool_invoke_response_payload(self.payload))

    @classmethod
    def from_payload(cls, value: Any) -> McpToolInvokeResponse:
        return cls(value)

    @classmethod
    def from_result(
        cls, request: Any, *, result_text: str, result_json_value: Any = _ABSENT
    ) -> McpToolInvokeResponse:
        """Encode a bounded result; correlation is data, never dispatch evidence."""
        sent = validate_mcp_tool_invoke_request_payload(request)
        fields = {
            "schema_version": 1,
            "status": "succeeded",
            "dispatch_evidence": "remote_response_received",
            "result_text": bounded_text(result_text, MAX_RESULT_BYTES),
            **{
                name: sent[name]
                for name in ("remote_tool_id", "definition_digest", "request_commitment_digest")
            },
        }
        if result_json_value is not _ABSENT:
            value = bounded_json_value(result_json_value, maximum_bytes=MAX_RESULT_BYTES)
            fields["result_canonical_json"] = canonical_json_bytes(value).decode("utf-8")
        return cls(fields)
