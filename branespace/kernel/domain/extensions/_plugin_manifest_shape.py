from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import Any

from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactValidationError,
    validate_runtime_artifact_paths,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
    validate_json_object,
)
from branespace.kernel.domain.substrate.secrets import is_secret_key

REQUIRED_MANIFEST_FIELDS = frozenset(
    {
        "id",
        "name",
        "version",
        "type",
        "entrypoints",
        "capabilities",
        "brane_types",
        "relation_types",
        "event_types",
        "projections",
        "streams",
        "migrations",
        "settings_schema",
    }
)
OPTIONAL_MANIFEST_FIELDS = frozenset(
    {
        "metadata_facet_schemas",
        "connection_types",
        "connection_authorization_declarations",
        "domain_record_types",
        "domain_record_presentations",
        "domain_record_authority",
        "semantic_facets",
        "relevance_routes",
        "view_types",
        "runtime_artifacts",
        "provider_runtime_artifacts",
        "settings_actions",
        "skills",
    }
)
MANIFEST_FIELDS = REQUIRED_MANIFEST_FIELDS | OPTIONAL_MANIFEST_FIELDS
_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_VERSION_PATTERN = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")


class PluginManifestValidationError(ValueError):
    """Raised when a plugin manifest does not match the kernel contract."""


def freeze_connection_authorization_declarations(value: Any) -> tuple[Mapping[str, Any], ...]:
    """Bound inert metadata; protocol validation belongs to application admission."""
    try:
        if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
            raise ValueError
        if len(value) > 64:
            raise ValueError
        result, total = [], 0
        for item in value:
            validate_json_object(item)
            size = len(
                json.dumps(
                    to_json_compatible(item),
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                    allow_nan=False,
                ).encode("utf-8")
            )
            total += size
            if size > 16384 or total > 262144:
                raise ValueError
            result.append(freeze_json_like(item))
        return tuple(result)
    except ValueError, TypeError, RecursionError:
        raise PluginManifestValidationError(
            "connection_authorization_declarations must be bounded inert JSON objects."
        ) from None


def validate_manifest_fields(value: Mapping[str, Any]) -> None:
    keys = set(value.keys())
    missing_fields = REQUIRED_MANIFEST_FIELDS - keys
    if missing_fields:
        raise PluginManifestValidationError(
            f"plugin manifest is missing fields: {_format_field_names(missing_fields)}."
        )

    unknown_fields = keys - MANIFEST_FIELDS
    if unknown_fields:
        raise PluginManifestValidationError(
            f"plugin manifest contains unknown fields: {_format_field_names(unknown_fields)}."
        )


def allows_empty_entrypoints(value: Mapping[str, Any], *, is_source: bool) -> bool:
    return (
        is_source
        or is_connection_type_only_manifest(value)
        or is_capability_requirement_only_manifest(value)
        or is_domain_record_contract_only_manifest(value)
        or is_semantic_contract_only_manifest(value)
        or is_sandboxed_view_application_manifest(value)
        or is_skill_only_manifest(value)
    )


def is_skill_only_manifest(value: Mapping[str, Any]) -> bool:
    capabilities = value.get("capabilities")
    return (
        isinstance(capabilities, Mapping)
        and not any(capabilities.values())
        and bool(value.get("skills"))
        and bool(value.get("runtime_artifacts"))
        and not any(
            value.get(field)
            for field in MANIFEST_FIELDS
            - {
                "id",
                "name",
                "version",
                "type",
                "entrypoints",
                "capabilities",
                "skills",
                "runtime_artifacts",
            }
        )
    )


def is_connection_type_only_manifest(value: Mapping[str, Any]) -> bool:
    capabilities = value.get("capabilities")
    if not isinstance(capabilities, Mapping):
        return False

    return (
        bool(value.get("connection_types"))
        and not capabilities.get("contracts", ())
        and not capabilities.get("provides", ())
        and not capabilities.get("requires", ())
        and not capabilities.get("contract_requirements", ())
        and not value.get("brane_types")
        and not value.get("relation_types")
        and not value.get("event_types")
        and not value.get("projections")
        and not value.get("streams")
        and not value.get("migrations")
        and not value.get("runtime_artifacts", ())
        and not value.get("provider_runtime_artifacts", ())
        and not value.get("settings_schema")
        and not value.get("metadata_facet_schemas", ())
        and not value.get("domain_record_types", ())
        and not value.get("domain_record_presentations", ())
    )


def is_capability_requirement_only_manifest(value: Mapping[str, Any]) -> bool:
    capabilities = value.get("capabilities")
    if not isinstance(capabilities, Mapping):
        return False

    return (
        not capabilities.get("provides", ())
        and bool(capabilities.get("requires", ()))
        and not capabilities.get("contracts", ())
        and not value.get("brane_types")
        and not value.get("relation_types")
        and not value.get("event_types")
        and not value.get("projections")
        and not value.get("streams")
        and not value.get("migrations")
        and not value.get("runtime_artifacts", ())
        and not value.get("provider_runtime_artifacts", ())
        and not value.get("settings_schema")
        and not value.get("metadata_facet_schemas", ())
        and not value.get("connection_types", ())
        and not value.get("domain_record_types", ())
        and not value.get("domain_record_presentations", ())
    )


def is_domain_record_contract_only_manifest(value: Mapping[str, Any]) -> bool:
    capabilities = value.get("capabilities")
    if not isinstance(capabilities, Mapping):
        return False

    return (
        bool(value.get("domain_record_types", ()))
        and not capabilities.get("contracts", ())
        and not capabilities.get("provides", ())
        and not capabilities.get("requires", ())
        and not capabilities.get("contract_requirements", ())
        and not value.get("projections")
        and not value.get("streams")
        and not value.get("migrations")
        and not value.get("runtime_artifacts", ())
        and not value.get("provider_runtime_artifacts", ())
        and not value.get("settings_schema")
        and not value.get("settings_actions", ())
        and not value.get("metadata_facet_schemas", ())
        and not value.get("connection_types", ())
    )


def is_semantic_contract_only_manifest(value: Mapping[str, Any]) -> bool:
    capabilities = value.get("capabilities")
    if not isinstance(capabilities, Mapping):
        return False

    return (
        bool(value.get("semantic_facets", ()))
        and bool(value.get("relevance_routes", ()))
        and not capabilities.get("provides", ())
        and not capabilities.get("requires", ())
        and not capabilities.get("contract_requirements", ())
        and not value.get("streams")
        and not value.get("migrations")
        and not value.get("runtime_artifacts", ())
        and not value.get("provider_runtime_artifacts", ())
        and not value.get("settings_schema")
        and not value.get("settings_actions", ())
        and not value.get("metadata_facet_schemas", ())
        and not value.get("connection_types", ())
        and not value.get("domain_record_types", ())
        and not value.get("domain_record_presentations", ())
        and value.get("domain_record_authority") is None
        and not value.get("view_types", ())
    )


def is_sandboxed_view_application_manifest(value: Mapping[str, Any]) -> bool:
    capabilities = value.get("capabilities")
    if not isinstance(capabilities, Mapping):
        return False

    view_types = value.get("view_types", ())
    runtime_artifacts = value.get("runtime_artifacts", ())
    if (
        not isinstance(view_types, Sequence)
        or isinstance(view_types, str | bytes | bytearray)
        or not isinstance(runtime_artifacts, Sequence)
        or isinstance(runtime_artifacts, str | bytes | bytearray)
    ):
        return False
    selected_view_assets: set[str] = set()
    agent_contracts: set[str] = set()
    for declaration in view_types:
        if not isinstance(declaration, Mapping):
            return False
        if declaration.get("bridge_version") == 6:
            access = declaration.get("agent_access")
            if not isinstance(access, Mapping) or set(access) != {"describe", "propose"}:
                return False
            if not all(isinstance(contract, str) for contract in access.values()):
                return False
            agent_contracts.update(access.values())
        script_path = declaration.get("script_path")
        style_path = declaration.get("style_path")
        if type(script_path) is not str:
            return False
        selected_view_assets.add(script_path)
        if style_path is not None:
            if type(style_path) is not str:
                return False
            selected_view_assets.add(style_path)
        resources = declaration.get("resources", ())
        if not isinstance(resources, Sequence) or isinstance(resources, str | bytes | bytearray):
            return False
        for resource in resources:
            if not isinstance(resource, Mapping) or type(resource.get("path")) is not str:
                return False
            selected_view_assets.add(resource["path"])

    packages = capabilities.get("contracts", ())
    if (
        not isinstance(packages, Sequence)
        or isinstance(packages, str | bytes | bytearray)
        or not all(
            isinstance(item, Mapping) and isinstance(item.get("contract_id"), str)
            for item in packages
        )
    ):
        return False
    return (
        bool(view_types)
        and bool(runtime_artifacts)
        and selected_view_assets == set(runtime_artifacts)
        and {item["contract_id"] for item in packages} == agent_contracts
        and not capabilities.get("provides", ())
        and not capabilities.get("requires", ())
        and not capabilities.get("contract_requirements", ())
        and not value.get("projections")
        and not value.get("streams")
        and not value.get("migrations")
        and not value.get("settings_schema")
        and not value.get("settings_actions", ())
        and not value.get("provider_runtime_artifacts", ())
        and not value.get("metadata_facet_schemas", ())
        and not value.get("connection_types", ())
    )


def validate_entrypoints(value: Any, *, allow_empty: bool = False) -> Mapping[str, str]:
    if not isinstance(value, Mapping):
        raise PluginManifestValidationError("entrypoints must be an object.")
    if not value and not allow_empty:
        raise PluginManifestValidationError("entrypoints must not be empty.")

    entrypoints: dict[str, str] = {}
    for key, target in value.items():
        entrypoint_name = validate_identifier("entrypoints key", key)
        entrypoints[entrypoint_name] = validate_non_empty_string(
            f"entrypoints.{entrypoint_name}",
            target,
        )
    return MappingProxyType(entrypoints)


def validate_identifier_sequence(field_name: str, value: Any) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise PluginManifestValidationError(f"{field_name} must be a list.")
    identifiers = tuple(validate_identifier(field_name, item) for item in value)
    duplicates = duplicate_values(identifiers)
    if duplicates:
        raise PluginManifestValidationError(
            f"{field_name} must not contain duplicate identifiers: "
            f"{format_field_names(duplicates)}."
        )
    return identifiers


def validate_migrations(value: Any) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise PluginManifestValidationError("migrations must be a list.")
    return tuple(validate_migration_path(item) for item in value)


def validate_manifest_runtime_artifacts(value: Any) -> tuple[str, ...]:
    try:
        return validate_runtime_artifact_paths(value)
    except RuntimeArtifactValidationError as exc:
        raise PluginManifestValidationError(str(exc)) from exc


def validate_migration_path(value: Any) -> str:
    migration_path = validate_non_empty_string("migrations item", value)
    path = PurePosixPath(migration_path)
    if path.is_absolute() or ".." in path.parts:
        raise PluginManifestValidationError("migration paths must be relative and contained.")
    if path.suffix != ".sql":
        raise PluginManifestValidationError("migration paths must point to .sql files.")
    return migration_path


def validate_settings_schema(value: Any) -> Mapping[str, Any]:
    try:
        validate_json_object(value)
    except JsonValueValidationError as exc:
        raise PluginManifestValidationError("settings_schema must be a JSON object.") from exc
    return freeze_json_like(value)


def validate_connection_settings_schema(value: Any) -> Mapping[str, Any]:
    try:
        validate_json_object(value)
    except JsonValueValidationError as exc:
        raise PluginManifestValidationError(
            "connection_types.settings_schema must be a JSON object."
        ) from exc

    if value.get("type") != "object" or value.get("additionalProperties") is not False:
        raise PluginManifestValidationError(
            "connection_types.settings_schema must be a closed JSON object schema."
        )
    if schema_contains_secret_like_property_names(value):
        raise PluginManifestValidationError(
            "connection_types.settings_schema must not declare secret-like property names."
        )
    return freeze_json_like(value)


def schema_contains_secret_like_property_names(schema: Mapping[str, Any]) -> bool:
    required = schema.get("required")
    if (
        isinstance(required, Sequence)
        and not isinstance(required, str | bytes | bytearray)
        and any(isinstance(name, str) and is_secret_key(name) for name in required)
    ):
        return True

    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        return False

    for property_name, property_schema in properties.items():
        if isinstance(property_name, str) and is_secret_key(property_name):
            return True
        if isinstance(property_schema, Mapping) and schema_contains_secret_like_property_names(
            property_schema
        ):
            return True
    return False


def validate_version(value: Any) -> str:
    version = validate_non_empty_string("version", value)
    if not _VERSION_PATTERN.fullmatch(version):
        raise PluginManifestValidationError("version must use numeric x.y.z format.")
    return version


def validate_identifier(field_name: str, value: Any) -> str:
    identifier = validate_non_empty_string(field_name, value)
    if not _IDENTIFIER_PATTERN.fullmatch(identifier):
        raise PluginManifestValidationError(f"{field_name} must be a lowercase dotted identifier.")
    return identifier


def validate_non_empty_string(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise PluginManifestValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise PluginManifestValidationError(f"{field_name} must not be empty or padded.")
    return value


def format_field_names(field_names: set[str]) -> str:
    return ", ".join(sorted(field_names))


def duplicate_values(values: Sequence[str]) -> set[str]:
    seen = set()
    duplicates = set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    return duplicates


def _format_field_names(field_names: set[str]) -> str:
    return format_field_names(field_names)


def validate_capability_risk_class(value: Any) -> RiskClass:
    risk_class = validate_non_empty_string("capabilities.provides.risk_class", value)
    try:
        return RiskClass(risk_class)
    except ValueError as exc:
        raise PluginManifestValidationError(
            "capabilities.provides.risk_class is not supported."
        ) from exc
