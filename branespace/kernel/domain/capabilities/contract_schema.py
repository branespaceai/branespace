from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import (
    _require_canonical_json_byte_limit,
    _require_unicode_scalar_string,
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    ARRAY_SCHEMA_FIELDS,
    BOOLEAN_OR_NULL_SCHEMA_FIELDS,
    INTEGER_SCHEMA_FIELDS,
    MAX_CAPABILITY_CONTRACT_ARRAY_ITEMS,
    MAX_CAPABILITY_CONTRACT_ENUM_STRING_BYTES,
    MAX_CAPABILITY_CONTRACT_PROPERTY_NAME_BYTES,
    MAX_CAPABILITY_CONTRACT_SCHEMA_BYTES,
    MAX_CAPABILITY_CONTRACT_SCHEMA_DEPTH,
    MAX_CAPABILITY_CONTRACT_SCHEMA_ENUM_MEMBERS,
    MAX_CAPABILITY_CONTRACT_SCHEMA_NODES,
    MAX_CAPABILITY_CONTRACT_SCHEMA_PROPERTIES,
    MAX_CAPABILITY_CONTRACT_SCHEMA_REQUIRED_NAMES,
    MAX_CAPABILITY_CONTRACT_STRING_LENGTH,
    OBJECT_SCHEMA_FIELDS,
    SCHEMA_NODE_FIELDS,
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    STRING_SCHEMA_FIELDS,
    CapabilityContractDeclarationValidationError,
    _SchemaValidationState,
)
from branespace.kernel.domain.capabilities.contract_validation import (
    _optional_bounded_integer,
    _reject_duplicate_values,
    _require_bounded_integer,
    _require_exact_fields,
    _require_mapping,
    _require_ordered_bounds,
    _require_required_and_allowed_fields,
    _require_string_sequence,
    _snapshot_bounded_mapping,
)
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)


def normalize_capability_contract_schema(value: Any) -> Any:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise CapabilityContractDeclarationValidationError(
            "schema normalization input must be JSON-compatible."
        ) from exc
    return _normalize_json_compatible_schema(compatible)


def _normalize_json_compatible_schema(value: Any) -> Any:
    if isinstance(value, Mapping):
        normalized = {
            key: _normalize_json_compatible_schema(nested_value)
            for key, nested_value in value.items()
        }
        for field_name in ("required", "enum"):
            field_value = normalized.get(field_name)
            if isinstance(field_value, list):
                if not all(isinstance(item, str) for item in field_value):
                    raise CapabilityContractDeclarationValidationError(
                        f"schema {field_name} values must be strings."
                    )
                normalized[field_name] = sorted(field_value)
        return normalized
    if isinstance(value, list | FrozenJsonArray):
        return [_normalize_json_compatible_schema(item) for item in value]
    return value


def _validate_contract_schema_document(value: Any, *, field_name: str) -> Mapping[str, Any]:
    state = _SchemaValidationState()
    snapshot = _validate_schema_node(value, field_name=field_name, state=state, depth=1)
    normalized = _normalize_json_compatible_schema(snapshot)
    _require_canonical_json_byte_limit(
        normalized,
        maximum=MAX_CAPABILITY_CONTRACT_SCHEMA_BYTES,
        field_name=field_name,
    )
    return freeze_json_like(snapshot)


def _validate_schema_node(
    value: Any,
    *,
    field_name: str,
    state: _SchemaValidationState,
    depth: int,
) -> dict[str, Any]:
    if depth > MAX_CAPABILITY_CONTRACT_SCHEMA_DEPTH:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} exceeds the schema depth limit."
        )
    state.nodes += 1
    if state.nodes > MAX_CAPABILITY_CONTRACT_SCHEMA_NODES:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} exceeds the schema node limit."
        )
    mapping = _snapshot_bounded_mapping(
        field_name,
        value,
        allowed=SCHEMA_NODE_FIELDS,
    )
    raw_schema_type = mapping.get("type")
    if not isinstance(raw_schema_type, str):
        raise CapabilityContractDeclarationValidationError(f"{field_name}.type must be a string.")
    schema_type = _require_unicode_scalar_string(
        f"{field_name}.type",
        raw_schema_type,
        allow_empty=False,
        maximum_utf8_bytes=16,
    )
    mapping["type"] = schema_type
    if schema_type == "object":
        return _validate_object_schema(mapping, field_name=field_name, state=state, depth=depth)
    elif schema_type == "array":
        return _validate_array_schema(mapping, field_name=field_name, state=state, depth=depth)
    elif schema_type == "string":
        return _validate_string_schema(mapping, field_name=field_name)
    elif schema_type == "integer":
        return _validate_integer_schema(mapping, field_name=field_name)
    elif schema_type == "boolean":
        return _validate_boolean_schema(mapping, field_name=field_name)
    elif schema_type == "null":
        return _validate_null_schema(mapping, field_name=field_name)
    raise CapabilityContractDeclarationValidationError(f"{field_name}.type is not supported.")


def _validate_object_schema(
    value: Mapping[str, Any],
    *,
    field_name: str,
    state: _SchemaValidationState,
    depth: int,
) -> dict[str, Any]:
    _require_exact_fields(field_name, value, OBJECT_SCHEMA_FIELDS)
    raw_properties = _require_mapping(f"{field_name}.properties", value["properties"])
    properties: dict[str, Any] = {}
    for index, (property_name, property_schema) in enumerate(raw_properties.items(), start=1):
        if index > MAX_CAPABILITY_CONTRACT_SCHEMA_PROPERTIES:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name}.properties exceeds the property limit."
            )
        name = _require_unicode_scalar_string(
            f"{field_name}.properties key",
            property_name,
            allow_empty=False,
            maximum_utf8_bytes=MAX_CAPABILITY_CONTRACT_PROPERTY_NAME_BYTES,
        )
        if not is_capability_contract_unpadded(name):
            raise CapabilityContractDeclarationValidationError(
                f"{field_name}.properties keys must not be padded."
            )
        if name in properties:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name}.properties contains duplicate fields."
            )
        properties[name] = _validate_schema_node(
            property_schema,
            field_name=f"{field_name}.properties.{name}",
            state=state,
            depth=depth + 1,
        )
    required = _require_string_sequence(
        f"{field_name}.required",
        value["required"],
        allow_empty_items=False,
        maximum_items=MAX_CAPABILITY_CONTRACT_SCHEMA_REQUIRED_NAMES,
        maximum_item_utf8_bytes=MAX_CAPABILITY_CONTRACT_PROPERTY_NAME_BYTES,
    )
    _reject_duplicate_values(f"{field_name}.required", required)
    if not set(required).issubset(properties):
        raise CapabilityContractDeclarationValidationError(
            f"{field_name}.required contains unknown property names."
        )
    if value["additionalProperties"] is not False:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name}.additionalProperties must be false."
        )
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


def _validate_array_schema(
    value: Mapping[str, Any],
    *,
    field_name: str,
    state: _SchemaValidationState,
    depth: int,
) -> dict[str, Any]:
    _require_required_and_allowed_fields(
        field_name,
        value,
        required=frozenset({"type", "items"}),
        allowed=ARRAY_SCHEMA_FIELDS,
    )
    minimum = _optional_bounded_integer(
        value,
        "minItems",
        field_name=field_name,
        minimum=0,
        maximum=MAX_CAPABILITY_CONTRACT_ARRAY_ITEMS,
    )
    maximum = _optional_bounded_integer(
        value,
        "maxItems",
        field_name=field_name,
        minimum=0,
        maximum=MAX_CAPABILITY_CONTRACT_ARRAY_ITEMS,
    )
    _require_ordered_bounds(field_name, minimum, maximum)
    item_schema = _validate_schema_node(
        value["items"], field_name=f"{field_name}.items", state=state, depth=depth + 1
    )
    snapshot: dict[str, Any] = {"type": "array", "items": item_schema}
    if minimum is not None:
        snapshot["minItems"] = minimum
    if maximum is not None:
        snapshot["maxItems"] = maximum
    return snapshot


def _validate_string_schema(value: Mapping[str, Any], *, field_name: str) -> dict[str, Any]:
    _require_required_and_allowed_fields(
        field_name,
        value,
        required=frozenset({"type"}),
        allowed=STRING_SCHEMA_FIELDS,
    )
    minimum = _optional_bounded_integer(
        value,
        "minLength",
        field_name=field_name,
        minimum=0,
        maximum=MAX_CAPABILITY_CONTRACT_STRING_LENGTH,
    )
    maximum = _optional_bounded_integer(
        value,
        "maxLength",
        field_name=field_name,
        minimum=0,
        maximum=MAX_CAPABILITY_CONTRACT_STRING_LENGTH,
    )
    _require_ordered_bounds(field_name, minimum, maximum)
    if "const" in value and "enum" in value:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must not declare both const and enum."
        )
    fixed_values: tuple[str, ...] = ()
    if "const" in value:
        fixed_values = (
            _require_unicode_scalar_string(
                f"{field_name}.const",
                value["const"],
                allow_empty=True,
                maximum_utf8_bytes=MAX_CAPABILITY_CONTRACT_SCHEMA_BYTES,
            ),
        )
    if "enum" in value:
        fixed_values = _require_string_sequence(
            f"{field_name}.enum",
            value["enum"],
            allow_empty_items=True,
            maximum_items=MAX_CAPABILITY_CONTRACT_SCHEMA_ENUM_MEMBERS,
            maximum_item_utf8_bytes=MAX_CAPABILITY_CONTRACT_ENUM_STRING_BYTES,
        )
        if not fixed_values:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name}.enum must not be empty."
            )
        _reject_duplicate_values(f"{field_name}.enum", fixed_values)
    if "unpadded" in value and value["unpadded"] is not True:
        raise CapabilityContractDeclarationValidationError(f"{field_name}.unpadded must be true.")
    for item in fixed_values:
        if minimum is not None and len(item) < minimum:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} fixed value is shorter than minLength."
            )
        if maximum is not None and len(item) > maximum:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} fixed value is longer than maxLength."
            )
        if value.get("unpadded") is True and not is_capability_contract_unpadded(item):
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} fixed value must not be padded."
            )
    snapshot = dict(value)
    if "const" in snapshot:
        snapshot["const"] = fixed_values[0]
    if "enum" in snapshot:
        snapshot["enum"] = list(fixed_values)
    return snapshot


def _validate_integer_schema(value: Mapping[str, Any], *, field_name: str) -> dict[str, Any]:
    _require_required_and_allowed_fields(
        field_name,
        value,
        required=frozenset({"type"}),
        allowed=INTEGER_SCHEMA_FIELDS,
    )
    minimum = _optional_bounded_integer(
        value, "minimum", field_name=field_name, minimum=SIGNED_64_MIN, maximum=SIGNED_64_MAX
    )
    maximum = _optional_bounded_integer(
        value, "maximum", field_name=field_name, minimum=SIGNED_64_MIN, maximum=SIGNED_64_MAX
    )
    _require_ordered_bounds(field_name, minimum, maximum)
    if "const" in value:
        constant = _require_bounded_integer(
            f"{field_name}.const", value["const"], minimum=SIGNED_64_MIN, maximum=SIGNED_64_MAX
        )
        if minimum is not None and constant < minimum:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name}.const is below minimum."
            )
        if maximum is not None and constant > maximum:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name}.const is above maximum."
            )
    return dict(value)


def _validate_boolean_schema(value: Mapping[str, Any], *, field_name: str) -> dict[str, Any]:
    _require_required_and_allowed_fields(
        field_name,
        value,
        required=frozenset({"type"}),
        allowed=BOOLEAN_OR_NULL_SCHEMA_FIELDS,
    )
    if "const" in value and not isinstance(value["const"], bool):
        raise CapabilityContractDeclarationValidationError(f"{field_name}.const must be a boolean.")
    return dict(value)


def _validate_null_schema(value: Mapping[str, Any], *, field_name: str) -> dict[str, Any]:
    _require_required_and_allowed_fields(
        field_name,
        value,
        required=frozenset({"type"}),
        allowed=BOOLEAN_OR_NULL_SCHEMA_FIELDS,
    )
    if "const" in value and value["const"] is not None:
        raise CapabilityContractDeclarationValidationError(f"{field_name}.const must be null.")
    return dict(value)
