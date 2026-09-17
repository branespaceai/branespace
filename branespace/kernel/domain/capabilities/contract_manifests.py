from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractPackage,
    CapabilityContractReference,
    CapabilityContractSchema,
    CapabilityContractSemanticProfile,
    RequiredCapabilityContractRequirement,
)
from branespace.kernel.domain.capabilities.contract_encoding import (
    _sha256_digest,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CANONICAL_JSON_PROTOCOL,
    CAPABILITY_CONTRACT_DIGEST_PROTOCOL,
    CONTRACT_SCHEMA_DIGEST_PROTOCOL,
    SEMANTIC_PROFILE_DIGEST_PROTOCOL,
    CapabilityContractDeclarationValidationError,
    CapabilityContractSchemaRole,
)
from branespace.kernel.domain.capabilities.contract_schema import (
    normalize_capability_contract_schema,
)
from branespace.kernel.domain.capabilities.contract_validation import (
    _require_contract_schema_id,
    _require_identifier_prefix,
    _validate_identifier,
    _validate_schema_role,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible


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
    _require_contract_schema_id(
        "schema id",
        schema.schema_id,
        capability_name=capability_name,
        schema_role=role,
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
    return _capability_contract_digests(steward_plugin_id=steward_plugin_id, package=package)[3]


def _capability_contract_digests(
    *,
    steward_plugin_id: str,
    package: CapabilityContractPackage,
) -> tuple[str, str, str, str]:
    """Derive all component and aggregate digests in one validated calculation."""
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
    contract_digest = _sha256_digest(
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
    return semantic_digest, request_digest, response_digest, contract_digest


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


def _contract_schema_manifest_value(schema: CapabilityContractSchema) -> Mapping[str, Any]:
    return {
        "schema_id": schema.schema_id,
        "schema_language": schema.schema_language,
        "schema": to_json_compatible(schema.schema),
    }
