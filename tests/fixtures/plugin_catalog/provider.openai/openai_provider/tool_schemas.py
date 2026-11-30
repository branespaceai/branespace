"""Reversible adapter-private strict schemas for the exact supplied tool catalogue.

Only added omission markers are removed. Required nulls and optional explicit
nulls remain distinct; Core still validates and authorizes the portable proposal.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

from branespace.plugin_api.contracts.agent_tools_v1 import (
    AgentToolArgumentsSchema,
    AgentToolContractValidationError,
)
from branespace.plugin_api.contracts.models.infer_contextual_tools_v4 import (
    UnifiedOperationArgumentsSchema,
)
from branespace.plugin_api.runtime.agent_tool_contributions_v1.model_arguments import (
    ToolArgumentsJSONError,
    normalize_tool_arguments_json,
)

MAX_WIRE_ARGUMENT_BYTES = 2 * 1024 * 1024
_OPERATION_ALIASES = frozenset(f"operation_{index:04d}" for index in range(1, 6))
_NATIVE_FIELDS = {
    "object": {"type", "properties", "required", "additionalProperties"},
    "array": {"type", "items", "minItems", "maxItems"},
    "string": {"type", "minLength", "maxLength", "enum", "const"},
    "integer": {"type", "minimum", "maximum", "const"},
    "boolean": {"type", "const"},
    "null": {"type", "const"},
}


def _invalid():
    raise AgentToolContractValidationError("strict_tool_arguments_invalid")


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _compile(node):
    kind = node["type"]
    # In particular, Core's `unpadded` extension has no native equivalent here.
    # Reject unsupported keywords instead of forwarding or dropping constraints.
    if kind not in _NATIVE_FIELDS or set(node) - _NATIVE_FIELDS[kind]:
        raise AgentToolContractValidationError("unsupported_strict_tool_schema")
    if kind == "object":
        required = set(node["required"])
        properties = {}
        for name, child in node["properties"].items():
            value = _compile(child)
            if name not in required:
                if child["type"] == "null":
                    # A null marker alone cannot encode omission and explicit null.
                    value = {
                        "type": "object",
                        "properties": {"present": {"type": "boolean"}, "value": value},
                        "required": ["present", "value"],
                        "additionalProperties": False,
                        "description": "Use present=false to omit this field; present=true "
                        "supplies its explicit null value. value must be null.",
                    }
                else:
                    value = {
                        "anyOf": [value, {"type": "null"}],
                        "description": "Use null to omit this optional field.",
                    }
            properties[name] = value
        return dict(node) | {"properties": properties, "required": list(properties)}
    if kind == "array":
        return dict(node) | {"items": _compile(node["items"])}
    if kind in ("string", "integer", "boolean", "null"):
        return dict(node)
    raise AgentToolContractValidationError("unsupported_strict_tool_schema")


def _check_wire_schema(schema):
    # These native representation limits do not widen any portable contract.
    properties = enums = text_characters = 0

    def visit(node, depth):
        nonlocal properties, enums, text_characters
        kind = node.get("type")
        if kind in ("object", "array"):
            depth += 1
        if depth > 10:
            raise AgentToolContractValidationError("unsupported_strict_tool_schema")
        if kind == "object":
            properties += len(node["properties"])
            text_characters += sum(map(len, node["properties"]))
            for child in node["properties"].values():
                visit(child, depth)
        elif kind == "array":
            visit(node["items"], depth)
        for child in node.get("anyOf", ()):
            visit(child, depth)
        members = node.get("enum", ())
        enums += len(members)
        member_characters = sum(len(item) for item in members if type(item) is str)
        if len(members) > 250 and member_characters > 15_000:
            raise AgentToolContractValidationError("unsupported_strict_tool_schema")
        text_characters += member_characters
        if type(node.get("const")) is str:
            text_characters += len(node["const"])

    visit(schema, 0)
    if properties > 5000 or enums > 1000 or text_characters > 120_000:
        raise AgentToolContractValidationError("unsupported_strict_tool_schema")


def _encode(node, value):
    if node["type"] == "array":
        return [_encode(node["items"], item) for item in value]
    if node["type"] != "object":
        return value
    result = {}
    required = set(node["required"])
    for name, child in node["properties"].items():
        if name not in required and child["type"] == "null":
            result[name] = {"present": name in value, "value": None}
        elif name not in value:
            result[name] = None
        else:
            result[name] = _encode(child, value[name])
    return result


def _decode(node, value):
    kind = node["type"]
    if kind == "array":
        if type(value) is not list:
            _invalid()
        return [_decode(node["items"], item) for item in value]
    if kind != "object":
        return value
    if type(value) is not dict or set(value) != set(node["properties"]):
        _invalid()
    result = {}
    required = set(node["required"])
    for name, child in node["properties"].items():
        item = value[name]
        if name not in required:
            if child["type"] == "null":
                if (
                    type(item) is not dict
                    or set(item) != {"present", "value"}
                    or type(item["present"]) is not bool
                    or item["value"] is not None
                ):
                    _invalid()
                if item["present"]:
                    result[name] = None
                continue
            if item is None:
                continue
        result[name] = _decode(child, item)
    return result


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _invalid()
        result[key] = value
    return result


def _integer(source):
    # JSON decoding must not turn Core-invalid -0 or oversized integers into
    # another portable value before the unchanged Core parser sees the result.
    if source == "-0" or len(source) > 20:
        _invalid()
    value = int(source)
    if not -(2**63) <= value <= 2**63 - 1:
        _invalid()
    return value


def _invalid_number(_):
    _invalid()


class ToolSchemaCodec:
    """One exact definition, compiled afresh without registry or global state."""

    def __init__(self, definition):
        schema_type = (
            UnifiedOperationArgumentsSchema
            if definition["tool_alias"] in _OPERATION_ALIASES
            else AgentToolArgumentsSchema
        )
        self._validator = schema_type.from_canonical_json(
            definition["arguments_schema_canonical_json"]
        )
        self._schema = json.loads(self._validator.canonical_json)
        self.parameters = _compile(self._schema)
        _check_wire_schema(self.parameters)

    def encode_arguments(self, source):
        # This is the already admitted portable history, never model input repair.
        self._validator.parse_arguments(source)
        encoded = _json(_encode(self._schema, json.loads(source)))
        try:
            # Expanded omission markers also count toward the SDK node/depth
            # budget. Never dispatch history that our response path cannot read.
            return normalize_tool_arguments_json(encoded, max_bytes=MAX_WIRE_ARGUMENT_BYTES)
        except ToolArgumentsJSONError:
            raise AgentToolContractValidationError("strict_tool_history_limit_exceeded") from None

    def decode_arguments(self, source):
        # Normalize only complete, unambiguous formatting, then restore the
        # portable shape. Numeric lexemes retain the original parser safeguards.
        try:
            source = normalize_tool_arguments_json(source, max_bytes=MAX_WIRE_ARGUMENT_BYTES)
        except ToolArgumentsJSONError:
            raise AgentToolContractValidationError("strict_tool_arguments_invalid") from None
        value = json.loads(
            source,
            object_pairs_hook=_unique_object,
            parse_int=_integer,
            parse_float=_invalid_number,
            parse_constant=_invalid_number,
        )
        decoded = _json(_decode(self._schema, value))
        self._validator.parse_arguments(decoded)
        return decoded


def tool_schema_codecs(definitions):
    codecs = {}
    for definition in definitions:
        if not isinstance(definition, Mapping):
            raise AgentToolContractValidationError("unsupported_strict_tool_schema")
        alias = definition["tool_alias"]
        if type(alias) is not str or alias in codecs:
            raise AgentToolContractValidationError("unsupported_strict_tool_schema")
        codecs[alias] = ToolSchemaCodec(definition)
    return codecs
