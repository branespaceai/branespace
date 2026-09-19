"""Steward-authored identity projections, with no executable mapping language."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Never

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
    CapabilityContractPackage,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
    capability_contract_schema_digest,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractDeclarationValidationError,
    CapabilityContractInstanceBudgetExceeded,
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_ARGUMENT_BYTES,
    MAX_PROPERTY_NAME_BYTES,
    MAX_SCHEMA_PROPERTIES,
    AgentToolContractValidationError,
)

REQUEST_PROJECTION_SCHEMA_ID = "agent.tool.request_projection.v1"
RESPONSE_PROJECTION_SCHEMA_ID = "agent.tool.response_projection.v1"
_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=4096,
    max_depth=16,
    max_string_utf8_bytes=MAX_ARGUMENT_BYTES,
    max_array_items=4096,
    max_integer_bits=64,
)


def _invalid() -> Never:
    raise AgentToolContractValidationError("tool_projection_invalid")


def _names(value: Any, *, allow_empty: bool = False) -> tuple[str, ...]:
    if (
        isinstance(value, str | bytes)
        or not isinstance(value, Sequence)
        or not (0 if allow_empty else 1) <= len(value) <= MAX_SCHEMA_PROPERTIES
    ):
        _invalid()
    names = tuple(bounded_text(item, MAX_PROPERTY_NAME_BYTES, minimum=1) for item in value)
    if names != tuple(sorted(set(names))):
        _invalid()
    return names


def _coordinates(package: CapabilityContractPackage, steward: str) -> dict[str, Any]:
    if type(package) is not CapabilityContractPackage:
        _invalid()
    try:
        digest = capability_contract_digest(steward_plugin_id=steward, package=package)
    except CapabilityContractDeclarationValidationError:
        _invalid()
    return {
        "schema_version": 1,
        "contract_steward_plugin_id": steward,
        "capability_name": package.capability_name,
        "contract_id": package.contract_id,
        "contract_digest": digest,
        "mapping": "closed_top_level_identity",
    }


def _schema_digest(package: CapabilityContractPackage, steward: str, role: str) -> str:
    return capability_contract_schema_digest(
        steward_plugin_id=steward,
        capability_name=package.capability_name,
        schema_role=role,
        schema=getattr(package, role + "_schema"),
    )


def _validate_instance(schema: Any, value: Any) -> None:
    try:
        validate_capability_contract_instance(schema, value, budget=_BUDGET)
    except (
        CapabilityContractDeclarationValidationError,
        CapabilityContractInstanceValidationError,
        CapabilityContractInstanceBudgetExceeded,
    ):
        _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolRequestProjection:
    payload: Mapping[str, Any]
    package: CapabilityContractPackage
    arguments_schema: AgentToolArgumentsSchema = field(init=False)

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=16_384)
        if not isinstance(value, Mapping):
            _invalid()
        expected, schema = self._derive(
            self.package,
            value.get("contract_steward_plugin_id"),
            value.get("model_authorable_fields"),
        )
        if (
            type(value.get("schema_version")) is not int
            or type(value.get("request_schema_version")) is not int
            or value != expected
        ):
            _invalid()
        object.__setattr__(self, "payload", value)
        object.__setattr__(self, "arguments_schema", schema)

    @staticmethod
    def _derive(package: CapabilityContractPackage, steward: str, model_authorable_fields: Any):
        fields = _names(model_authorable_fields, allow_empty=True)
        coordinates = _coordinates(package, steward)
        source = to_json_compatible(package.request_schema.schema)
        if source.get("type") != "object" or set(source) != {
            "type",
            "properties",
            "required",
            "additionalProperties",
        }:
            _invalid()
        properties = source["properties"]
        version = properties.get("schema_version", {})
        if (
            version.get("type") != "integer"
            or type(version.get("const")) is not int
            or "schema_version" not in source["required"]
        ):
            _invalid()
        # Classification is explicit steward evidence. No field-name heuristics or defaults.
        if set(fields) != set(properties) - {"schema_version"}:
            _invalid()
        schema = AgentToolArgumentsSchema(
            {
                "type": "object",
                "properties": {name: properties[name] for name in fields},
                "required": [name for name in source["required"] if name != "schema_version"],
                "additionalProperties": False,
            }
        )
        return bounded_json_value(
            coordinates
            | {
                "schema_id": REQUEST_PROJECTION_SCHEMA_ID,
                "request_schema_digest": _schema_digest(package, steward, "request"),
                "arguments_schema_digest": schema.digest,
                "request_schema_version": version["const"],
                "request_fields": sorted(properties),
                "model_authorable_fields": list(fields),
            }
        ), schema

    @classmethod
    def from_package(
        cls,
        package: CapabilityContractPackage,
        *,
        steward_plugin_id: str,
        model_authorable_fields: Sequence[str],
    ) -> AgentToolRequestProjection:
        value, _ = cls._derive(package, steward_plugin_id, model_authorable_fields)
        return cls(value, package)

    @property
    def digest(self) -> str:
        return tool_value_digest(REQUEST_PROJECTION_SCHEMA_ID, self.payload)

    def materialize_request(self, arguments: Any) -> Mapping[str, Any]:
        value = self.arguments_schema.validate_arguments(arguments)
        request = bounded_json_value(
            {"schema_version": self.payload["request_schema_version"]} | dict(value),
            maximum_bytes=MAX_ARGUMENT_BYTES + 64,
        )
        _validate_instance(self.package.request_schema, request)
        return request


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolResponseProjection:
    payload: Mapping[str, Any]
    package: CapabilityContractPackage
    result_schema: AgentToolArgumentsSchema = field(init=False)

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=16_384)
        if not isinstance(value, Mapping):
            _invalid()
        expected, schema = self._derive(
            self.package,
            value.get("contract_steward_plugin_id"),
            value.get("model_disclosable_fields"),
        )
        if type(value.get("schema_version")) is not int or value != expected:
            _invalid()
        object.__setattr__(self, "payload", value)
        object.__setattr__(self, "result_schema", schema)

    @staticmethod
    def _derive(package: CapabilityContractPackage, steward: str, model_disclosable_fields: Any):
        fields = _names(model_disclosable_fields)
        coordinates = _coordinates(package, steward)
        source = to_json_compatible(package.response_schema.schema)
        if source.get("type") != "object" or not set(fields) <= set(source["properties"]):
            _invalid()
        schema = AgentToolArgumentsSchema(
            {
                "type": "object",
                "properties": {name: source["properties"][name] for name in fields},
                "required": [name for name in source["required"] if name in fields],
                "additionalProperties": False,
            }
        )
        return bounded_json_value(
            coordinates
            | {
                "schema_id": RESPONSE_PROJECTION_SCHEMA_ID,
                "response_schema_digest": _schema_digest(package, steward, "response"),
                "result_schema_digest": tool_value_digest(
                    "agent.tool.result_schema.v1", schema.schema
                ),
                "model_disclosable_fields": list(fields),
            }
        ), schema

    @classmethod
    def from_package(
        cls,
        package: CapabilityContractPackage,
        *,
        steward_plugin_id: str,
        model_disclosable_fields: Sequence[str],
    ) -> AgentToolResponseProjection:
        value, _ = cls._derive(package, steward_plugin_id, model_disclosable_fields)
        return cls(value, package)

    @property
    def digest(self) -> str:
        return tool_value_digest(RESPONSE_PROJECTION_SCHEMA_ID, self.payload)

    def project_result(self, response: Any) -> Mapping[str, Any]:
        value = bounded_json_value(response)
        _validate_instance(self.package.response_schema, value)
        result = {
            name: value[name] for name in self.payload["model_disclosable_fields"] if name in value
        }
        return self.result_schema.validate_arguments(result)
