from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractDeclarationValidationError,
    CapabilityContractInstanceBudgetExceeded,
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    parse_bounded_json,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    ARGUMENTS_SCHEMA_ID,
    MAX_ARGUMENT_BYTES,
    MAX_ARRAY_ITEMS,
    MAX_ENUM_MEMBER_BYTES,
    MAX_ENUM_MEMBERS,
    MAX_PROPERTY_NAME_BYTES,
    MAX_SCHEMA_BYTES,
    MAX_SCHEMA_DEPTH,
    MAX_SCHEMA_NODES,
    MAX_SCHEMA_PROPERTIES,
    MAX_VALUE_DEPTH,
    MAX_VALUE_NODES,
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    AgentToolContractValidationError,
)


def normalize_agent_tool_arguments_schema(value: Any) -> Mapping[str, Any]:
    source = bounded_json_value(value, maximum_bytes=MAX_SCHEMA_BYTES, maximum_depth=32)
    nodes = 0

    def fail() -> None:
        raise AgentToolContractValidationError("arguments_schema_invalid")

    def integer(value: Any, low: int, high: int) -> int:
        if type(value) is not int or not low <= value <= high:
            fail()
        return value

    def names(value: Any, limit: int, maximum: int) -> list[str]:
        if not isinstance(value, Sequence) or isinstance(value, str | bytes):
            fail()
        if len(value) > limit:
            fail()
        result = [bounded_text(item, maximum, minimum=1) for item in value]
        if len(set(result)) != len(result):
            fail()
        return sorted(result)

    def visit(node: Any, depth: int) -> dict[str, Any]:
        nonlocal nodes
        nodes += 1
        if nodes > MAX_SCHEMA_NODES or depth > MAX_SCHEMA_DEPTH or not isinstance(node, Mapping):
            fail()
        kind = node.get("type")
        if kind == "object":
            if set(node) != {"type", "properties", "required", "additionalProperties"}:
                fail()
            properties = node["properties"]
            if not isinstance(properties, Mapping) or len(properties) > MAX_SCHEMA_PROPERTIES:
                fail()
            keys = names(list(properties), MAX_SCHEMA_PROPERTIES, MAX_PROPERTY_NAME_BYTES)
            if any(name != name.strip() for name in keys):
                fail()
            required = names(node["required"], MAX_SCHEMA_PROPERTIES, MAX_PROPERTY_NAME_BYTES)
            if not set(required) <= set(keys) or node["additionalProperties"] is not False:
                fail()
            return {
                "type": kind,
                "properties": {name: visit(properties[name], depth + 1) for name in keys},
                "required": required,
                "additionalProperties": False,
            }
        if kind == "array":
            if set(node) - {"type", "items", "minItems", "maxItems"} or "items" not in node:
                fail()
            low = integer(node.get("minItems", 0), 0, MAX_ARRAY_ITEMS)
            high = integer(node.get("maxItems", MAX_ARRAY_ITEMS), low, MAX_ARRAY_ITEMS)
            return {
                "type": kind,
                "items": visit(node["items"], depth + 1),
                "minItems": low,
                "maxItems": high,
            }
        if kind == "string":
            if set(node) - {"type", "minLength", "maxLength", "enum", "const"}:
                fail()
            low = integer(node.get("minLength", 0), 0, MAX_ARGUMENT_BYTES)
            high = integer(node.get("maxLength", MAX_ARGUMENT_BYTES), low, MAX_ARGUMENT_BYTES)
            result = {"type": kind, "minLength": low, "maxLength": high}
            if "const" in node and "enum" in node:
                fail()
            if "const" in node:
                constant = bounded_text(node["const"], MAX_SCHEMA_BYTES)
                if not low <= len(constant) <= high:
                    fail()
                result["const"] = constant
            if "enum" in node:
                values = node["enum"]
                if not isinstance(values, Sequence) or isinstance(values, str | bytes):
                    fail()
                if not 1 <= len(values) <= MAX_ENUM_MEMBERS:
                    fail()
                members = [bounded_text(item, MAX_ENUM_MEMBER_BYTES) for item in values]
                if len(set(members)) != len(members) or any(
                    not low <= len(x) <= high for x in members
                ):
                    fail()
                result["enum"] = sorted(members)
            return result
        if kind == "integer":
            if set(node) - {"type", "minimum", "maximum", "const"}:
                fail()
            low = integer(node.get("minimum", SIGNED_64_MIN), SIGNED_64_MIN, SIGNED_64_MAX)
            high = integer(node.get("maximum", SIGNED_64_MAX), low, SIGNED_64_MAX)
            result = {"type": kind, "minimum": low, "maximum": high}
            if "const" in node:
                result["const"] = integer(node["const"], low, high)
            return result
        if kind in ("boolean", "null"):
            if set(node) - {"type", "const"}:
                fail()
            if "const" in node:
                constant = node["const"]
                if (kind == "boolean" and type(constant) is not bool) or (
                    kind == "null" and constant is not None
                ):
                    fail()
            return dict(node)
        fail()

    if not isinstance(source, Mapping) or source.get("type") != "object":
        fail()
    normalized = visit(source, 1)
    if len(canonical_json_bytes(normalized)) > MAX_SCHEMA_BYTES:
        fail()
    return freeze_json_like(normalized)


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolArgumentsSchema:
    schema: Mapping[str, Any]
    canonical_json: str = field(init=False)
    digest: str = field(init=False)

    def __post_init__(self) -> None:
        normalized = normalize_agent_tool_arguments_schema(self.schema)
        object.__setattr__(self, "schema", normalized)
        object.__setattr__(self, "canonical_json", canonical_json_bytes(normalized).decode("utf-8"))
        object.__setattr__(self, "digest", tool_value_digest(ARGUMENTS_SCHEMA_ID, normalized))

    @classmethod
    def from_canonical_json(cls, source: str) -> AgentToolArgumentsSchema:
        value = parse_bounded_json(
            source, maximum_bytes=MAX_SCHEMA_BYTES, maximum_depth=32, require_canonical=True
        )
        result = cls(value)
        if result.canonical_json != source:
            raise AgentToolContractValidationError("arguments_schema_not_normalized")
        return result

    def validate_arguments(self, value: Any) -> Mapping[str, Any]:
        arguments = bounded_json_value(value)
        try:
            validate_capability_contract_instance(
                self.schema,
                arguments,
                budget=CapabilityContractInstanceValidationBudget(
                    max_depth=MAX_VALUE_DEPTH,
                    max_nodes=MAX_VALUE_NODES,
                    max_array_items=MAX_VALUE_NODES,
                    max_string_utf8_bytes=MAX_ARGUMENT_BYTES,
                    max_integer_bits=64,
                ),
            )
        except (
            CapabilityContractDeclarationValidationError,
            CapabilityContractInstanceBudgetExceeded,
            CapabilityContractInstanceValidationError,
        ):
            raise AgentToolContractValidationError("arguments_schema_invalid") from None
        return arguments

    def parse_arguments(self, source: str) -> Mapping[str, Any]:
        return self.validate_arguments(parse_bounded_json(source))
