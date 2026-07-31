from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
    CapabilityContractSchema,
)
from branespace.kernel.domain.capabilities.contract_encoding import (
    _is_integer,
    _iter_json_array,
    _unicode_scalar_utf8_width,
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractDeclarationValidationError,
    CapabilityContractInstanceBudgetExceeded,
    CapabilityContractInstanceValidationError,
    _InstanceValidationState,
)
from branespace.kernel.domain.capabilities.contract_schema import (
    _validate_contract_schema_document,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray


def validate_capability_contract_instance(
    schema: CapabilityContractSchema | Mapping[str, Any],
    value: Any,
    *,
    budget: CapabilityContractInstanceValidationBudget,
) -> None:
    if not isinstance(budget, CapabilityContractInstanceValidationBudget):
        raise CapabilityContractDeclarationValidationError(
            "budget must be a CapabilityContractInstanceValidationBudget."
        )
    document = _validate_contract_schema_document(
        schema.schema if isinstance(schema, CapabilityContractSchema) else schema,
        field_name="schema",
    )
    state = _InstanceValidationState()
    _validate_instance_node(document, value, budget=budget, state=state, depth=1, path="$")


def _validate_instance_node(
    schema: Any,
    value: Any,
    *,
    budget: CapabilityContractInstanceValidationBudget,
    state: _InstanceValidationState,
    depth: int,
    path: str,
) -> None:
    state.nodes += 1
    if state.nodes > budget.max_nodes:
        raise CapabilityContractInstanceBudgetExceeded("instance node budget exceeded.")
    if depth > budget.max_depth:
        raise CapabilityContractInstanceBudgetExceeded("instance depth budget exceeded.")
    mapping = schema
    if not isinstance(mapping, Mapping):
        raise CapabilityContractDeclarationValidationError("schema must be an object.")
    schema_type = mapping["type"]

    if schema_type == "object":
        if not isinstance(value, Mapping):
            raise CapabilityContractInstanceValidationError(f"{path} must be an object.")
        properties = mapping["properties"]
        instance_items: list[tuple[str, Any]] = []
        seen_keys: set[str] = set()
        for key, nested_value in value.items():
            if not isinstance(key, str):
                raise CapabilityContractInstanceValidationError(
                    f"{path} object keys must be strings."
                )
            key = _consume_instance_string(key, budget=budget, state=state)
            if key in seen_keys:
                raise CapabilityContractInstanceValidationError(
                    f"{path} object keys must be unique."
                )
            seen_keys.add(key)
            if key not in properties:
                raise CapabilityContractInstanceValidationError(
                    f"{path} contains unsupported fields."
                )
            instance_items.append((key, nested_value))
        missing = set(mapping["required"]) - seen_keys
        if missing:
            raise CapabilityContractInstanceValidationError(f"{path} is missing required fields.")
        for key, nested_value in instance_items:
            _validate_instance_node(
                properties[key],
                nested_value,
                budget=budget,
                state=state,
                depth=depth + 1,
                path=f"{path}.{key}",
            )
        return

    if schema_type == "array":
        if not isinstance(value, list | FrozenJsonArray):
            raise CapabilityContractInstanceValidationError(f"{path} must be an array.")
        items: list[Any] = []
        for item in _iter_json_array(value):
            state.array_items += 1
            if state.array_items > budget.max_array_items:
                raise CapabilityContractInstanceBudgetExceeded(
                    "instance array item budget exceeded."
                )
            items.append(item)
        item_count = len(items)
        minimum = mapping.get("minItems")
        maximum = mapping.get("maxItems")
        if minimum is not None and item_count < minimum:
            raise CapabilityContractInstanceValidationError(f"{path} has too few items.")
        if maximum is not None and item_count > maximum:
            raise CapabilityContractInstanceValidationError(f"{path} has too many items.")
        for index, item in enumerate(items):
            _validate_instance_node(
                mapping["items"],
                item,
                budget=budget,
                state=state,
                depth=depth + 1,
                path=f"{path}[{index}]",
            )
        return

    if schema_type == "string":
        if not isinstance(value, str):
            raise CapabilityContractInstanceValidationError(f"{path} must be a string.")
        value = _consume_instance_string(value, budget=budget, state=state)
        if "minLength" in mapping and len(value) < mapping["minLength"]:
            raise CapabilityContractInstanceValidationError(f"{path} is too short.")
        if "maxLength" in mapping and len(value) > mapping["maxLength"]:
            raise CapabilityContractInstanceValidationError(f"{path} is too long.")
        if "const" in mapping and value != mapping["const"]:
            raise CapabilityContractInstanceValidationError(f"{path} does not equal const.")
        if "enum" in mapping and value not in mapping["enum"]:
            raise CapabilityContractInstanceValidationError(f"{path} is not in enum.")
        if mapping.get("unpadded") is True and not is_capability_contract_unpadded(value):
            raise CapabilityContractInstanceValidationError(f"{path} must not be padded.")
        return

    if schema_type == "integer":
        if not _is_integer(value):
            raise CapabilityContractInstanceValidationError(f"{path} must be an integer.")
        if value.bit_length() > budget.max_integer_bits:
            raise CapabilityContractInstanceBudgetExceeded("instance integer bit budget exceeded.")
        if "minimum" in mapping and value < mapping["minimum"]:
            raise CapabilityContractInstanceValidationError(f"{path} is below minimum.")
        if "maximum" in mapping and value > mapping["maximum"]:
            raise CapabilityContractInstanceValidationError(f"{path} is above maximum.")
        if "const" in mapping and value != mapping["const"]:
            raise CapabilityContractInstanceValidationError(f"{path} does not equal const.")
        return

    if schema_type == "boolean":
        if not isinstance(value, bool):
            raise CapabilityContractInstanceValidationError(f"{path} must be a boolean.")
        if "const" in mapping and value is not mapping["const"]:
            raise CapabilityContractInstanceValidationError(f"{path} does not equal const.")
        return

    if schema_type == "null":
        if value is not None:
            raise CapabilityContractInstanceValidationError(f"{path} must be null.")
        return

    raise CapabilityContractDeclarationValidationError("schema type is not supported.")


def _consume_instance_string(
    value: str,
    *,
    budget: CapabilityContractInstanceValidationBudget,
    state: _InstanceValidationState,
) -> str:
    for character in str.__iter__(value):
        code_point = ord(character)
        if 0xD800 <= code_point <= 0xDFFF:
            raise CapabilityContractInstanceValidationError(
                "instance strings must contain only Unicode scalar values."
            )
        state.string_utf8_bytes += _unicode_scalar_utf8_width(code_point)
        if state.string_utf8_bytes > budget.max_string_utf8_bytes:
            raise CapabilityContractInstanceBudgetExceeded("instance string byte budget exceeded.")
    return value if type(value) is str else str.__str__(value)
