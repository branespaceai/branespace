from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.json_values import (
    FrozenJsonArray,
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

CAPABILITY_CONTRACT_SCHEMA_LANGUAGE = "branespace.closed_json_schema.v1"
CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE = "text/markdown;charset=utf-8"
CANONICAL_JSON_PROTOCOL = "branespace.canonical_json.v1"
SEMANTIC_PROFILE_DIGEST_PROTOCOL = "branespace.capability_semantic_profile_digest.v1"
CONTRACT_SCHEMA_DIGEST_PROTOCOL = "branespace.capability_contract_schema_digest.v1"
CAPABILITY_CONTRACT_DIGEST_PROTOCOL = "branespace.capability_contract_digest.v1"

MAX_CAPABILITY_CONTRACT_PACKAGES = 32
MAX_CAPABILITY_CONTRACT_REQUIREMENTS = 32
MAX_CAPABILITY_CONTRACT_REFERENCES_PER_DECLARATION = 32
MAX_CAPABILITY_CONTRACT_REFERENCES = 256
MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES = 255
MAX_CAPABILITY_CONTRACT_SEMANTIC_PROFILE_BYTES = 32_768
MAX_CAPABILITY_CONTRACT_SCHEMA_BYTES = 65_536
MAX_CAPABILITY_CONTRACT_AGGREGATE_BYTES = 196_608
MAX_CAPABILITY_CONTRACT_SCHEMA_DEPTH = 16
MAX_CAPABILITY_CONTRACT_SCHEMA_NODES = 512
MAX_CAPABILITY_CONTRACT_SCHEMA_PROPERTIES = 128
MAX_CAPABILITY_CONTRACT_SCHEMA_REQUIRED_NAMES = 128
MAX_CAPABILITY_CONTRACT_SCHEMA_ENUM_MEMBERS = 128
MAX_CAPABILITY_CONTRACT_PROPERTY_NAME_BYTES = 128
MAX_CAPABILITY_CONTRACT_ENUM_STRING_BYTES = 4_096
MAX_CAPABILITY_CONTRACT_STRING_LENGTH = 1_048_576
MAX_CAPABILITY_CONTRACT_ARRAY_ITEMS = 10_000
MAX_VERSION_COMPONENT = 2_147_483_647

SIGNED_64_MIN = -(2**63)
SIGNED_64_MAX = 2**63 - 1

IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
VERSIONED_IDENTIFIER_PATTERN = re.compile(r"^(?P<prefix>.+)\.v(?P<version>[1-9][0-9]*)$")
DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")

CAPABILITY_CONTRACT_PACKAGE_FIELDS = frozenset(
    {
        "contract_id",
        "capability_name",
        "semantic_profile",
        "request_schema",
        "response_schema",
    }
)
SEMANTIC_PROFILE_FIELDS = frozenset({"profile_id", "media_type", "document"})
CONTRACT_SCHEMA_FIELDS = frozenset({"schema_id", "schema_language", "schema"})
CONTRACT_REFERENCE_FIELDS = frozenset({"steward_plugin_id", "contract_id", "contract_digest"})
CONTRACT_REQUIREMENT_FIELDS = frozenset({"name", "accepts"})

OBJECT_SCHEMA_FIELDS = frozenset({"type", "properties", "required", "additionalProperties"})
ARRAY_SCHEMA_FIELDS = frozenset({"type", "items", "minItems", "maxItems"})
STRING_SCHEMA_FIELDS = frozenset({"type", "minLength", "maxLength", "const", "enum", "unpadded"})
INTEGER_SCHEMA_FIELDS = frozenset({"type", "minimum", "maximum", "const"})
BOOLEAN_OR_NULL_SCHEMA_FIELDS = frozenset({"type", "const"})
SCHEMA_NODE_FIELDS = (
    OBJECT_SCHEMA_FIELDS
    | ARRAY_SCHEMA_FIELDS
    | STRING_SCHEMA_FIELDS
    | INTEGER_SCHEMA_FIELDS
    | BOOLEAN_OR_NULL_SCHEMA_FIELDS
)

UNPADDED_WHITESPACE_CODE_POINTS = frozenset(
    {
        *range(0x0009, 0x000E),
        *range(0x001C, 0x0021),
        0x0085,
        0x00A0,
        0x1680,
        *range(0x2000, 0x200B),
        0x2028,
        0x2029,
        0x202F,
        0x205F,
        0x3000,
    }
)
UNPADDED_WHITESPACE = "".join(chr(value) for value in UNPADDED_WHITESPACE_CODE_POINTS)


class CapabilityContractDeclarationValidationError(ValueError):
    """Raised when capability contract declaration data is invalid."""


class CapabilityContractInstanceValidationError(ValueError):
    """Raised when a value does not satisfy a capability contract schema."""


class CapabilityContractInstanceBudgetExceeded(ValueError):
    """Raised when finite instance-validation work limits are exhausted."""


class CapabilityContractSchemaRole(StrEnum):
    REQUEST = "request"
    RESPONSE = "response"


class CapabilityContractReferenceDirection(StrEnum):
    PROVIDES = "provides"
    REQUIRES = "requires"


@dataclass(frozen=True)
class CapabilityContractSemanticProfile:
    profile_id: str
    media_type: str
    document: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "profile_id",
            _validate_versioned_identifier("semantic profile id", self.profile_id),
        )
        object.__setattr__(
            self,
            "media_type",
            _require_exact_string(
                "semantic profile media type",
                self.media_type,
                CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
            ),
        )
        object.__setattr__(
            self,
            "document",
            _require_unicode_scalar_string(
                "semantic profile document",
                self.document,
                allow_empty=False,
                maximum_utf8_bytes=MAX_CAPABILITY_CONTRACT_SEMANTIC_PROFILE_BYTES,
            ),
        )


@dataclass(frozen=True)
class CapabilityContractSchema:
    schema_id: str
    schema_language: str
    schema: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "schema_id",
            _validate_versioned_identifier("capability contract schema id", self.schema_id),
        )
        object.__setattr__(
            self,
            "schema_language",
            _require_exact_string(
                "capability contract schema language",
                self.schema_language,
                CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            ),
        )
        object.__setattr__(
            self,
            "schema",
            _validate_contract_schema_document(
                self.schema,
                field_name="capability contract schema",
            ),
        )


@dataclass(frozen=True)
class CapabilityContractPackage:
    contract_id: str
    capability_name: str
    semantic_profile: CapabilityContractSemanticProfile
    request_schema: CapabilityContractSchema
    response_schema: CapabilityContractSchema

    def __post_init__(self) -> None:
        capability_name = _validate_identifier("capability name", self.capability_name)
        contract_id = _validate_versioned_identifier("contract id", self.contract_id)
        _require_identifier_prefix("contract id", contract_id, capability_name + ".")
        if not isinstance(self.semantic_profile, CapabilityContractSemanticProfile):
            raise CapabilityContractDeclarationValidationError(
                "semantic_profile must be a CapabilityContractSemanticProfile."
            )
        if not isinstance(self.request_schema, CapabilityContractSchema):
            raise CapabilityContractDeclarationValidationError(
                "request_schema must be a CapabilityContractSchema."
            )
        if not isinstance(self.response_schema, CapabilityContractSchema):
            raise CapabilityContractDeclarationValidationError(
                "response_schema must be a CapabilityContractSchema."
            )
        _require_identifier_prefix(
            "semantic profile id",
            self.semantic_profile.profile_id,
            capability_name + ".semantics.",
        )
        _require_identifier_prefix(
            "request schema id",
            self.request_schema.schema_id,
            capability_name + ".request.",
        )
        _require_identifier_prefix(
            "response schema id",
            self.response_schema.schema_id,
            capability_name + ".response.",
        )
        if self.request_schema.schema_id == self.response_schema.schema_id:
            raise CapabilityContractDeclarationValidationError(
                "capability contract request and response schema ids must differ."
            )
        object.__setattr__(self, "contract_id", contract_id)
        object.__setattr__(self, "capability_name", capability_name)


@dataclass(frozen=True)
class CapabilityContractReference:
    steward_plugin_id: str
    contract_id: str
    contract_digest: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "steward_plugin_id",
            _validate_identifier("contract steward plugin id", self.steward_plugin_id),
        )
        object.__setattr__(
            self,
            "contract_id",
            _validate_versioned_identifier("referenced contract id", self.contract_id),
        )
        object.__setattr__(
            self,
            "contract_digest",
            _validate_digest("referenced contract digest", self.contract_digest),
        )


@dataclass(frozen=True)
class RequiredCapabilityContractRequirement:
    name: str
    accepts: tuple[CapabilityContractReference, ...]

    def __post_init__(self) -> None:
        name = _validate_identifier("required capability name", self.name)
        references = _snapshot_bounded_sequence(
            "accepted contract references",
            self.accepts,
            maximum_items=MAX_CAPABILITY_CONTRACT_REFERENCES_PER_DECLARATION,
            limit_message="accepted contract references exceed the per-declaration limit.",
        )
        if not references:
            raise CapabilityContractDeclarationValidationError(
                "accepted contract references must not be empty."
            )
        if not all(isinstance(item, CapabilityContractReference) for item in references):
            raise CapabilityContractDeclarationValidationError(
                "accepted contract references must contain CapabilityContractReference values."
            )
        frozen_references = references
        _reject_duplicate_values(
            "accepted contract reference identities",
            [f"{item.steward_plugin_id}\0{item.contract_id}" for item in frozen_references],
        )
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "accepts", frozen_references)


@dataclass(frozen=True)
class CapabilityContractInstanceValidationBudget:
    max_nodes: int
    max_depth: int
    max_string_utf8_bytes: int
    max_array_items: int
    max_integer_bits: int

    def __post_init__(self) -> None:
        for field_name in (
            "max_nodes",
            "max_depth",
            "max_string_utf8_bytes",
            "max_array_items",
            "max_integer_bits",
        ):
            value = getattr(self, field_name)
            if not _is_integer(value) or value <= 0:
                raise CapabilityContractDeclarationValidationError(
                    f"{field_name} must be a positive integer."
                )


@dataclass
class _SchemaValidationState:
    nodes: int = 0


@dataclass
class _InstanceValidationState:
    nodes: int = 0
    string_utf8_bytes: int = 0
    array_items: int = 0


@dataclass
class _CanonicalByteLimitState:
    maximum: int
    field_name: str
    count: int = 0

    def consume(self, amount: int) -> None:
        self.count += amount
        if self.count > self.maximum:
            raise CapabilityContractDeclarationValidationError(
                f"{self.field_name} exceeds the byte limit."
            )


def parse_capability_contract_packages(value: Any) -> tuple[CapabilityContractPackage, ...]:
    items = _snapshot_bounded_sequence(
        "capabilities.contracts",
        value,
        maximum_items=MAX_CAPABILITY_CONTRACT_PACKAGES,
        limit_message=(
            "capabilities.contracts must not contain more than "
            f"{MAX_CAPABILITY_CONTRACT_PACKAGES} items."
        ),
    )

    packages = tuple(_parse_capability_contract_package(item) for item in items)
    _reject_duplicate_values(
        "capabilities.contracts contract ids",
        [package.contract_id for package in packages],
    )
    aggregate_bytes = sum(
        len(package.semantic_profile.document.encode("utf-8"))
        + len(
            canonical_json_bytes(
                normalize_capability_contract_schema(package.request_schema.schema)
            )
        )
        + len(
            canonical_json_bytes(
                normalize_capability_contract_schema(package.response_schema.schema)
            )
        )
        for package in packages
    )
    if aggregate_bytes > MAX_CAPABILITY_CONTRACT_AGGREGATE_BYTES:
        raise CapabilityContractDeclarationValidationError(
            "capabilities.contracts aggregate profile and schema bytes exceed the limit."
        )
    return packages


def parse_capability_contract_references(
    value: Any,
    *,
    field_name: str,
    require_non_empty: bool = False,
) -> tuple[CapabilityContractReference, ...]:
    items = _snapshot_bounded_sequence(
        field_name,
        value,
        maximum_items=MAX_CAPABILITY_CONTRACT_REFERENCES_PER_DECLARATION,
        limit_message=(
            f"{field_name} must not contain more than "
            f"{MAX_CAPABILITY_CONTRACT_REFERENCES_PER_DECLARATION} items."
        ),
    )
    if require_non_empty and not items:
        raise CapabilityContractDeclarationValidationError(f"{field_name} must not be empty.")
    references = tuple(
        _parse_capability_contract_reference(item, field_name=field_name) for item in items
    )
    _reject_duplicate_values(
        f"{field_name} identities",
        [f"{item.steward_plugin_id}\0{item.contract_id}" for item in references],
    )
    return references


def parse_required_capability_contract_requirements(
    value: Any,
    *,
    required_capability_names: tuple[str, ...],
    maximum_total_references: int = MAX_CAPABILITY_CONTRACT_REFERENCES,
) -> tuple[RequiredCapabilityContractRequirement, ...]:
    items = _snapshot_bounded_sequence(
        "capabilities.contract_requirements",
        value,
        maximum_items=MAX_CAPABILITY_CONTRACT_REQUIREMENTS,
        limit_message=(
            "capabilities.contract_requirements must not contain more than "
            f"{MAX_CAPABILITY_CONTRACT_REQUIREMENTS} items."
        ),
    )

    requirements: list[RequiredCapabilityContractRequirement] = []
    reference_count = 0
    for item in items:
        requirement = _parse_required_capability_contract_requirement(item)
        reference_count += len(requirement.accepts)
        if reference_count > maximum_total_references:
            raise CapabilityContractDeclarationValidationError(
                "capabilities compatibility references exceed the per-manifest limit."
            )
        requirements.append(requirement)
    frozen_requirements = tuple(requirements)
    _reject_duplicate_values(
        "capabilities.contract_requirements names",
        [requirement.name for requirement in frozen_requirements],
    )
    required_names = set(required_capability_names)
    for requirement in frozen_requirements:
        if requirement.name not in required_names:
            raise CapabilityContractDeclarationValidationError(
                "capabilities.contract_requirements.name must also appear in capabilities.requires."
            )
    return frozen_requirements


def capability_contract_reference_count(
    *,
    provided_references: Sequence[Sequence[CapabilityContractReference]],
    requirements: Sequence[RequiredCapabilityContractRequirement],
) -> int:
    count = sum(len(references) for references in provided_references) + sum(
        len(requirement.accepts) for requirement in requirements
    )
    if count > MAX_CAPABILITY_CONTRACT_REFERENCES:
        raise CapabilityContractDeclarationValidationError(
            "capabilities compatibility references exceed the per-manifest limit."
        )
    return count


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


def canonical_json_bytes(value: Any) -> bytes:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise CapabilityContractDeclarationValidationError(
            "canonical JSON input must be JSON-compatible."
        ) from exc
    return _canonical_json_text(compatible).encode("utf-8")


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


def capability_semantic_profile_digest(
    *,
    steward_plugin_id: str,
    capability_name: str,
    profile: CapabilityContractSemanticProfile,
) -> str:
    steward_plugin_id = _validate_identifier("steward_plugin_id", steward_plugin_id)
    capability_name = _validate_identifier("capability_name", capability_name)
    if not isinstance(profile, CapabilityContractSemanticProfile):
        raise CapabilityContractDeclarationValidationError(
            "profile must be a CapabilityContractSemanticProfile."
        )
    _require_identifier_prefix(
        "semantic profile id",
        profile.profile_id,
        capability_name + ".semantics.",
    )
    return _sha256_digest(
        {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "digest_protocol": SEMANTIC_PROFILE_DIGEST_PROTOCOL,
            "steward_plugin_id": steward_plugin_id,
            "capability_name": capability_name,
            "profile_id": profile.profile_id,
            "media_type": profile.media_type,
            "document": profile.document,
        }
    )


def capability_contract_schema_digest(
    *,
    steward_plugin_id: str,
    capability_name: str,
    schema_role: CapabilityContractSchemaRole | str,
    schema: CapabilityContractSchema,
) -> str:
    steward_plugin_id = _validate_identifier("steward_plugin_id", steward_plugin_id)
    capability_name = _validate_identifier("capability_name", capability_name)
    role = _validate_schema_role(schema_role)
    if not isinstance(schema, CapabilityContractSchema):
        raise CapabilityContractDeclarationValidationError(
            "schema must be a CapabilityContractSchema."
        )
    _require_identifier_prefix(
        "schema id",
        schema.schema_id,
        f"{capability_name}.{role.value}.",
    )
    return _sha256_digest(
        {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "digest_protocol": CONTRACT_SCHEMA_DIGEST_PROTOCOL,
            "steward_plugin_id": steward_plugin_id,
            "capability_name": capability_name,
            "schema_role": role.value,
            "schema_id": schema.schema_id,
            "schema_language": schema.schema_language,
            "schema": normalize_capability_contract_schema(schema.schema),
        }
    )


def capability_contract_digest(
    *,
    steward_plugin_id: str,
    package: CapabilityContractPackage,
) -> str:
    steward_plugin_id = _validate_identifier("steward_plugin_id", steward_plugin_id)
    if not isinstance(package, CapabilityContractPackage):
        raise CapabilityContractDeclarationValidationError(
            "package must be a CapabilityContractPackage."
        )
    semantic_digest = capability_semantic_profile_digest(
        steward_plugin_id=steward_plugin_id,
        capability_name=package.capability_name,
        profile=package.semantic_profile,
    )
    request_digest = capability_contract_schema_digest(
        steward_plugin_id=steward_plugin_id,
        capability_name=package.capability_name,
        schema_role=CapabilityContractSchemaRole.REQUEST,
        schema=package.request_schema,
    )
    response_digest = capability_contract_schema_digest(
        steward_plugin_id=steward_plugin_id,
        capability_name=package.capability_name,
        schema_role=CapabilityContractSchemaRole.RESPONSE,
        schema=package.response_schema,
    )
    return _sha256_digest(
        {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "digest_protocol": CAPABILITY_CONTRACT_DIGEST_PROTOCOL,
            "steward_plugin_id": steward_plugin_id,
            "contract_id": package.contract_id,
            "capability_name": package.capability_name,
            "semantic_profile": {
                "profile_id": package.semantic_profile.profile_id,
                "media_type": package.semantic_profile.media_type,
                "semantic_profile_digest": semantic_digest,
            },
            "request_schema": {
                "schema_id": package.request_schema.schema_id,
                "schema_language": package.request_schema.schema_language,
                "schema_digest": request_digest,
            },
            "response_schema": {
                "schema_id": package.response_schema.schema_id,
                "schema_language": package.response_schema.schema_language,
                "schema_digest": response_digest,
            },
        }
    )


def capability_contract_package_manifest_value(
    package: CapabilityContractPackage,
) -> Mapping[str, Any]:
    return {
        "contract_id": package.contract_id,
        "capability_name": package.capability_name,
        "semantic_profile": {
            "profile_id": package.semantic_profile.profile_id,
            "media_type": package.semantic_profile.media_type,
            "document": package.semantic_profile.document,
        },
        "request_schema": _contract_schema_manifest_value(package.request_schema),
        "response_schema": _contract_schema_manifest_value(package.response_schema),
    }


def capability_contract_reference_manifest_value(
    reference: CapabilityContractReference,
) -> Mapping[str, str]:
    return {
        "steward_plugin_id": reference.steward_plugin_id,
        "contract_id": reference.contract_id,
        "contract_digest": reference.contract_digest,
    }


def required_capability_contract_requirement_manifest_value(
    requirement: RequiredCapabilityContractRequirement,
) -> Mapping[str, Any]:
    return {
        "name": requirement.name,
        "accepts": [
            capability_contract_reference_manifest_value(reference)
            for reference in requirement.accepts
        ],
    }


def _parse_capability_contract_package(value: Any) -> CapabilityContractPackage:
    mapping = _require_mapping("capabilities.contracts item", value)
    _require_exact_fields(
        "capabilities.contracts item", mapping, CAPABILITY_CONTRACT_PACKAGE_FIELDS
    )
    capability_name = _validate_identifier(
        "capabilities.contracts.capability_name", mapping["capability_name"]
    )
    contract_id = _validate_versioned_identifier(
        "capabilities.contracts.contract_id", mapping["contract_id"]
    )
    _require_identifier_prefix(
        "capabilities.contracts.contract_id", contract_id, capability_name + "."
    )
    semantic_profile = _parse_semantic_profile(
        mapping["semantic_profile"], capability_name=capability_name
    )
    request_schema = _parse_contract_schema(
        mapping["request_schema"],
        capability_name=capability_name,
        role=CapabilityContractSchemaRole.REQUEST,
    )
    response_schema = _parse_contract_schema(
        mapping["response_schema"],
        capability_name=capability_name,
        role=CapabilityContractSchemaRole.RESPONSE,
    )
    if request_schema.schema_id == response_schema.schema_id:
        raise CapabilityContractDeclarationValidationError(
            "capability contract request and response schema ids must differ."
        )
    return CapabilityContractPackage(
        contract_id=contract_id,
        capability_name=capability_name,
        semantic_profile=semantic_profile,
        request_schema=request_schema,
        response_schema=response_schema,
    )


def _parse_semantic_profile(
    value: Any,
    *,
    capability_name: str,
) -> CapabilityContractSemanticProfile:
    mapping = _require_mapping("capabilities.contracts.semantic_profile", value)
    _require_exact_fields(
        "capabilities.contracts.semantic_profile", mapping, SEMANTIC_PROFILE_FIELDS
    )
    profile_id = _validate_versioned_identifier(
        "capabilities.contracts.semantic_profile.profile_id", mapping["profile_id"]
    )
    _require_identifier_prefix(
        "capabilities.contracts.semantic_profile.profile_id",
        profile_id,
        capability_name + ".semantics.",
    )
    media_type = _require_exact_string(
        "capabilities.contracts.semantic_profile.media_type",
        mapping["media_type"],
        CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
    )
    document = _require_unicode_scalar_string(
        "capabilities.contracts.semantic_profile.document",
        mapping["document"],
        allow_empty=False,
        maximum_utf8_bytes=MAX_CAPABILITY_CONTRACT_SEMANTIC_PROFILE_BYTES,
    )
    return CapabilityContractSemanticProfile(
        profile_id=profile_id,
        media_type=media_type,
        document=document,
    )


def _parse_contract_schema(
    value: Any,
    *,
    capability_name: str,
    role: CapabilityContractSchemaRole,
) -> CapabilityContractSchema:
    field_name = f"capabilities.contracts.{role.value}_schema"
    mapping = _require_mapping(field_name, value)
    _require_exact_fields(field_name, mapping, CONTRACT_SCHEMA_FIELDS)
    schema_id = _validate_versioned_identifier(f"{field_name}.schema_id", mapping["schema_id"])
    _require_identifier_prefix(
        f"{field_name}.schema_id",
        schema_id,
        f"{capability_name}.{role.value}.",
    )
    schema_language = _require_exact_string(
        f"{field_name}.schema_language",
        mapping["schema_language"],
        CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
    )
    return CapabilityContractSchema(
        schema_id=schema_id,
        schema_language=schema_language,
        schema=mapping["schema"],
    )


def _parse_capability_contract_reference(
    value: Any,
    *,
    field_name: str,
) -> CapabilityContractReference:
    mapping = _require_mapping(f"{field_name} item", value)
    _require_exact_fields(f"{field_name} item", mapping, CONTRACT_REFERENCE_FIELDS)
    return CapabilityContractReference(
        steward_plugin_id=_validate_identifier(
            f"{field_name}.steward_plugin_id", mapping["steward_plugin_id"]
        ),
        contract_id=_validate_versioned_identifier(
            f"{field_name}.contract_id", mapping["contract_id"]
        ),
        contract_digest=_validate_digest(
            f"{field_name}.contract_digest", mapping["contract_digest"]
        ),
    )


def _parse_required_capability_contract_requirement(
    value: Any,
) -> RequiredCapabilityContractRequirement:
    field_name = "capabilities.contract_requirements item"
    mapping = _require_mapping(field_name, value)
    _require_exact_fields(field_name, mapping, CONTRACT_REQUIREMENT_FIELDS)
    return RequiredCapabilityContractRequirement(
        name=_validate_identifier("capabilities.contract_requirements.name", mapping["name"]),
        accepts=parse_capability_contract_references(
            mapping["accepts"],
            field_name="capabilities.contract_requirements.accepts",
            require_non_empty=True,
        ),
    )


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


def is_capability_contract_unpadded(value: str) -> bool:
    snapshot = value if type(value) is str else str.__str__(value)
    return snapshot == snapshot.strip(UNPADDED_WHITESPACE)


def _canonical_json_text(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if _is_integer(value):
        return _canonical_integer_text(value)
    if isinstance(value, str):
        return _canonical_json_string(value)
    if isinstance(value, Mapping):
        keys = tuple(value.keys())
        for key in keys:
            if not isinstance(key, str):
                raise CapabilityContractDeclarationValidationError(
                    "canonical JSON object keys must be strings."
                )
            _require_unicode_scalar_string("canonical JSON object key", key, allow_empty=True)
        return (
            "{"
            + ",".join(
                _canonical_json_string(key) + ":" + _canonical_json_text(value[key])
                for key in sorted(keys)
            )
            + "}"
        )
    if isinstance(value, list | FrozenJsonArray):
        return "[" + ",".join(_canonical_json_text(item) for item in value) + "]"
    raise CapabilityContractDeclarationValidationError(
        "canonical JSON values must contain only objects, arrays, strings, integers, "
        "booleans, and null."
    )


def _canonical_json_string(value: str) -> str:
    value = _require_unicode_scalar_string("canonical JSON string", value, allow_empty=True)
    output = ['"']
    for character in value:
        code_point = ord(character)
        if character == '"':
            output.append('\\"')
        elif character == "\\":
            output.append("\\\\")
        elif code_point <= 0x1F:
            output.append(f"\\u00{code_point:02x}")
        else:
            output.append(character)
    output.append('"')
    return "".join(output)


def _require_canonical_json_byte_limit(
    value: Any,
    *,
    maximum: int,
    field_name: str,
) -> None:
    state = _CanonicalByteLimitState(maximum=maximum, field_name=field_name)
    _count_canonical_json_bytes(value, state=state)


def _count_canonical_json_bytes(value: Any, *, state: _CanonicalByteLimitState) -> None:
    if value is None:
        state.consume(4)
        return
    if value is True:
        state.consume(4)
        return
    if value is False:
        state.consume(5)
        return
    if _is_integer(value):
        state.consume(len(_canonical_integer_text(value)))
        return
    if isinstance(value, str):
        state.consume(2)
        for character in value:
            code_point = ord(character)
            if character in {'"', "\\"}:
                state.consume(2)
            elif code_point <= 0x1F:
                state.consume(6)
            else:
                state.consume(_unicode_scalar_utf8_width(code_point))
        return
    if isinstance(value, Mapping):
        keys = tuple(sorted(value))
        state.consume(2)
        for index, key in enumerate(keys):
            if index:
                state.consume(1)
            _count_canonical_json_bytes(key, state=state)
            state.consume(1)
            _count_canonical_json_bytes(value[key], state=state)
        return
    if isinstance(value, list | FrozenJsonArray):
        state.consume(2)
        for index, item in enumerate(value):
            if index:
                state.consume(1)
            _count_canonical_json_bytes(item, state=state)
        return
    raise CapabilityContractDeclarationValidationError(
        "canonical JSON values must contain only objects, arrays, strings, integers, "
        "booleans, and null."
    )


def _sha256_digest(envelope: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _contract_schema_manifest_value(schema: CapabilityContractSchema) -> Mapping[str, Any]:
    return {
        "schema_id": schema.schema_id,
        "schema_language": schema.schema_language,
        "schema": to_json_compatible(schema.schema),
    }


def _require_mapping(field_name: str, value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CapabilityContractDeclarationValidationError(f"{field_name} must be an object.")
    return value


def _snapshot_bounded_mapping(
    field_name: str,
    value: Any,
    *,
    allowed: frozenset[str],
) -> dict[str, Any]:
    mapping = _require_mapping(field_name, value)
    snapshot: dict[str, Any] = {}
    for index, (key, nested_value) in enumerate(mapping.items(), start=1):
        if not isinstance(key, str):
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} contains unknown fields."
            )
        key = key if type(key) is str else str.__str__(key)
        if index > len(allowed) or key not in allowed:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} contains unknown fields."
            )
        if key in snapshot:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} contains duplicate fields."
            )
        snapshot[key] = nested_value
    return snapshot


def _require_sequence(field_name: str, value: Any) -> Sequence[Any]:
    if isinstance(value, str | bytes | bytearray) or not isinstance(value, Sequence):
        raise CapabilityContractDeclarationValidationError(f"{field_name} must be a list.")
    return value


def _snapshot_bounded_sequence(
    field_name: str,
    value: Any,
    *,
    maximum_items: int,
    limit_message: str,
) -> tuple[Any, ...]:
    sequence = _require_sequence(field_name, value)
    items: list[Any] = []
    for item in _iter_sequence(sequence):
        if len(items) >= maximum_items:
            raise CapabilityContractDeclarationValidationError(limit_message)
        items.append(item)
    return tuple(items)


def _require_string_sequence(
    field_name: str,
    value: Any,
    *,
    allow_empty_items: bool,
    maximum_items: int,
    maximum_item_utf8_bytes: int | None = None,
) -> tuple[str, ...]:
    sequence = _snapshot_bounded_sequence(
        field_name,
        value,
        maximum_items=maximum_items,
        limit_message=f"{field_name} exceeds the member limit.",
    )
    return tuple(
        _require_unicode_scalar_string(
            f"{field_name} item",
            item,
            allow_empty=allow_empty_items,
            maximum_utf8_bytes=maximum_item_utf8_bytes,
        )
        for item in sequence
    )


def _require_exact_fields(
    field_name: str,
    value: Mapping[str, Any],
    expected: frozenset[str],
) -> None:
    keys = _bounded_mapping_keys(field_name, value, allowed=expected)
    missing = expected - keys
    if missing:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} is missing fields: {_format_names(missing)}."
        )


def _bounded_mapping_keys(
    field_name: str,
    value: Mapping[str, Any],
    *,
    allowed: frozenset[str],
) -> set[str]:
    keys: set[str] = set()
    for index, key in enumerate(value, start=1):
        if not isinstance(key, str):
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} contains unknown fields."
            )
        key = key if type(key) is str else str.__str__(key)
        if index > len(allowed) or key not in allowed:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} contains unknown fields."
            )
        if key in keys:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} contains duplicate fields."
            )
        keys.add(key)
    return keys


def _require_required_and_allowed_fields(
    field_name: str,
    value: Mapping[str, Any],
    *,
    required: frozenset[str],
    allowed: frozenset[str],
) -> None:
    keys = _bounded_mapping_keys(field_name, value, allowed=allowed)
    missing = required - keys
    if missing:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} is missing fields: {_format_names(missing)}."
        )


def _validate_identifier(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise CapabilityContractDeclarationValidationError(f"{field_name} must be a string.")
    if str.__len__(value) == 0:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} exceeds the identifier byte limit or is empty."
        )
    try:
        identifier = _require_unicode_scalar_string(
            field_name,
            value,
            allow_empty=False,
            maximum_utf8_bytes=MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES,
        )
    except CapabilityContractDeclarationValidationError as exc:
        if "exceeds the byte limit" in str(exc):
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} exceeds the identifier byte limit or is empty."
            ) from exc
        raise
    if not IDENTIFIER_PATTERN.fullmatch(identifier):
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must be a lowercase dotted identifier."
        )
    return identifier


def _validate_versioned_identifier(field_name: str, value: Any) -> str:
    identifier = _validate_identifier(field_name, value)
    match = VERSIONED_IDENTIFIER_PATTERN.fullmatch(identifier)
    if match is None or int(match.group("version")) > MAX_VERSION_COMPONENT:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must end in a supported positive .vN version."
        )
    return identifier


def _require_identifier_prefix(field_name: str, value: str, prefix: str) -> None:
    if not value.startswith(prefix):
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} does not match its capability prefix."
        )


def _validate_digest(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must be a lowercase SHA-256 digest."
        )
    digest = _require_unicode_scalar_string(
        field_name,
        value,
        allow_empty=False,
        maximum_utf8_bytes=71,
    )
    if len(digest) != 71 or DIGEST_PATTERN.fullmatch(digest) is None:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must be a lowercase SHA-256 digest."
        )
    return digest


def _require_exact_string(field_name: str, value: Any, expected: str) -> str:
    if not isinstance(value, str):
        raise CapabilityContractDeclarationValidationError(f"{field_name} is not supported.")
    snapshot = _require_unicode_scalar_string(
        field_name,
        value,
        allow_empty=False,
        maximum_utf8_bytes=len(expected.encode("utf-8")),
    )
    if snapshot != expected:
        raise CapabilityContractDeclarationValidationError(f"{field_name} is not supported.")
    return snapshot


def _require_unicode_scalar_string(
    field_name: str,
    value: Any,
    *,
    allow_empty: bool,
    maximum_utf8_bytes: int | None = None,
) -> str:
    if not isinstance(value, str):
        raise CapabilityContractDeclarationValidationError(f"{field_name} must be a string.")
    if not allow_empty and str.__len__(value) == 0:
        raise CapabilityContractDeclarationValidationError(f"{field_name} must not be empty.")
    utf8_bytes = 0
    for character in str.__iter__(value):
        code_point = ord(character)
        if 0xD800 <= code_point <= 0xDFFF:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} must contain only Unicode scalar values."
            )
        if maximum_utf8_bytes is not None:
            utf8_bytes += _unicode_scalar_utf8_width(code_point)
            if utf8_bytes > maximum_utf8_bytes:
                raise CapabilityContractDeclarationValidationError(
                    f"{field_name} exceeds the byte limit."
                )
    return value if type(value) is str else str.__str__(value)


def _optional_bounded_integer(
    value: Mapping[str, Any],
    key: str,
    *,
    field_name: str,
    minimum: int,
    maximum: int,
) -> int | None:
    if key not in value:
        return None
    return _require_bounded_integer(
        f"{field_name}.{key}", value[key], minimum=minimum, maximum=maximum
    )


def _require_bounded_integer(
    field_name: str,
    value: Any,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if not _is_integer(value) or value < minimum or value > maximum:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must be an integer from {minimum} through {maximum}."
        )
    return value


def _require_ordered_bounds(
    field_name: str,
    minimum: int | None,
    maximum: int | None,
) -> None:
    if minimum is not None and maximum is not None and minimum > maximum:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} minimum must not exceed maximum."
        )


def _reject_duplicate_values(field_name: str, values: Sequence[str]) -> None:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    if duplicates:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must not contain duplicates."
        )


def _validate_schema_role(
    value: CapabilityContractSchemaRole | str,
) -> CapabilityContractSchemaRole:
    if isinstance(value, CapabilityContractSchemaRole):
        return value
    if isinstance(value, str):
        value = value if type(value) is str else str.__str__(value)
        try:
            return CapabilityContractSchemaRole(value)
        except ValueError as exc:
            raise CapabilityContractDeclarationValidationError(
                "schema_role is not supported."
            ) from exc
    raise CapabilityContractDeclarationValidationError("schema_role must be a string.")


def _is_integer(value: Any) -> bool:
    return type(value) is int


def _canonical_integer_text(value: int) -> str:
    if value < SIGNED_64_MIN or value > SIGNED_64_MAX:
        raise CapabilityContractDeclarationValidationError(
            "canonical JSON integers must be signed 64-bit values."
        )
    return str(value)


def _iter_sequence(value: Sequence[Any]) -> Iterator[Any]:
    if isinstance(value, list):
        return list.__iter__(value)
    if isinstance(value, FrozenJsonArray):
        return FrozenJsonArray.__iter__(value)
    return iter(value)


def _iter_json_array(value: list[Any] | FrozenJsonArray) -> Iterator[Any]:
    if isinstance(value, list):
        return list.__iter__(value)
    return FrozenJsonArray.__iter__(value)


def _unicode_scalar_utf8_width(code_point: int) -> int:
    if code_point <= 0x7F:
        return 1
    if code_point <= 0x7FF:
        return 2
    if code_point <= 0xFFFF:
        return 3
    return 4


def _format_names(values: set[str] | frozenset[str]) -> str:
    return ", ".join(sorted(values))
