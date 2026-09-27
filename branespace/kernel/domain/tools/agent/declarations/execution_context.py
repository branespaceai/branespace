"""Opt-in invocation context declarations and exact prepared service coordinates."""

from collections.abc import Mapping, Sequence
from typing import Any

from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
    require_digest,
    require_identifier,
)

EXECUTION_CONTEXT_SCHEMA_ID = "agent.tool.execution_context.v1"


def validate_execution_context(value: Any) -> Mapping[str, Any]:
    value = bounded_json_value(value, maximum_bytes=32768)
    if (
        not isinstance(value, Mapping)
        or set(value) != {"schema_id", "schema_version", "host_services"}
        or value["schema_id"] != EXECUTION_CONTEXT_SCHEMA_ID
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
    ):
        raise AgentToolContractValidationError("tool_execution_context_invalid")
    _services(value["host_services"], descriptor=True)
    return value


def validate_host_service_bindings(value: Any) -> tuple[Mapping[str, Any], ...]:
    value = bounded_json_value(value, maximum_bytes=8192)
    _services(value, descriptor=False)
    return tuple(value)


def _services(value, *, descriptor):
    if not isinstance(value, Sequence) or isinstance(value, str | bytes) or len(value) > 8:
        raise AgentToolContractValidationError("tool_host_services_invalid")
    identifiers = []
    for item in value:
        fields = {"service_id", "scope" if descriptor else "binding_fingerprint"}
        if not isinstance(item, Mapping) or set(item) != fields:
            raise AgentToolContractValidationError("tool_host_services_invalid")
        require_identifier(item["service_id"], versioned=True)
        identifiers.append(item["service_id"])
        if descriptor:
            if not isinstance(item["scope"], Mapping):
                raise AgentToolContractValidationError("tool_host_services_invalid")
        else:
            require_digest(item["binding_fingerprint"])
    if len(identifiers) != len(set(identifiers)):
        raise AgentToolContractValidationError("tool_host_services_invalid")
