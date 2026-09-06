from __future__ import annotations

from collections.abc import (
    Mapping,
    Sequence,
)
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import (
    _is_integer,
    _require_unicode_scalar_string,
    canonical_json_bytes,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CAPABILITY_CONTRACT_PACKAGE_FIELDS,
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
    CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
    CONTRACT_REFERENCE_FIELDS,
    CONTRACT_REQUIREMENT_FIELDS,
    CONTRACT_SCHEMA_FIELDS,
    MAX_CAPABILITY_CONTRACT_AGGREGATE_BYTES,
    MAX_CAPABILITY_CONTRACT_PACKAGES,
    MAX_CAPABILITY_CONTRACT_REFERENCES,
    MAX_CAPABILITY_CONTRACT_REFERENCES_PER_DECLARATION,
    MAX_CAPABILITY_CONTRACT_REQUIREMENTS,
    MAX_CAPABILITY_CONTRACT_SEMANTIC_PROFILE_BYTES,
    SEMANTIC_PROFILE_FIELDS,
    CapabilityContractDeclarationValidationError,
    CapabilityContractSchemaRole,
)
from branespace.kernel.domain.capabilities.contract_schema import (
    _validate_contract_schema_document,
    normalize_capability_contract_schema,
)
from branespace.kernel.domain.capabilities.contract_validation import (
    _reject_duplicate_values,
    _require_contract_schema_id,
    _require_exact_fields,
    _require_exact_string,
    _require_identifier_prefix,
    _require_mapping,
    _snapshot_bounded_sequence,
    _validate_digest,
    _validate_identifier,
    _validate_versioned_identifier,
)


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
        if capability_name == "agent.run.tool_use":
            raise CapabilityContractDeclarationValidationError(
                "agent.run.tool_use is a providerless host gate."
            )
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
        _require_contract_schema_id(
            "request schema id",
            self.request_schema.schema_id,
            capability_name=capability_name,
            schema_role=CapabilityContractSchemaRole.REQUEST,
        )
        _require_contract_schema_id(
            "response schema id",
            self.response_schema.schema_id,
            capability_name=capability_name,
            schema_role=CapabilityContractSchemaRole.RESPONSE,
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
    _require_contract_schema_id(
        f"{field_name}.schema_id",
        schema_id,
        capability_name=capability_name,
        schema_role=role,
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
