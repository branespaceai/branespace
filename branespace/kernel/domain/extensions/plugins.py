from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractPackage,
    CapabilityContractReference,
    RequiredCapabilityContractRequirement,
    capability_contract_reference_count,
    parse_capability_contract_packages,
    parse_capability_contract_references,
    parse_required_capability_contract_requirements,
)
from branespace.kernel.domain.capabilities.contract_encoding import (
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES,
    MAX_CAPABILITY_CONTRACT_REFERENCES,
    CapabilityContractDeclarationValidationError,
)
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
    CONSTRUCTION_TRANSFORM_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityValidationError,
    parse_domain_record_authority_declaration,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordPresentationDeclaration,
    DomainRecordTypeDeclaration,
    DomainRecordValidationError,
    parse_domain_record_presentations,
    parse_domain_record_type_declarations,
)
from branespace.kernel.domain.extensions.plugin_views import (
    PluginViewTypeDeclaration,
    ViewTypeValidationError,
    parse_view_type_declarations,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    MAX_RUNTIME_ARTIFACT_PATHS,
    RuntimeArtifactValidationError,
    validate_runtime_artifact_paths,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    JsonValueValidationError,
    freeze_json_like,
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
        "domain_record_types",
        "domain_record_presentations",
        "domain_record_authority",
        "view_types",
        "runtime_artifacts",
        "provider_runtime_artifacts",
        "settings_actions",
    }
)
MANIFEST_FIELDS = REQUIRED_MANIFEST_FIELDS | OPTIONAL_MANIFEST_FIELDS
CAPABILITY_FIELDS = frozenset({"contracts", "provides", "requires", "contract_requirements"})
PROVIDED_CAPABILITY_REQUIRED_FIELDS = frozenset({"name", "risk_class"})
PROVIDED_CAPABILITY_FIELDS = PROVIDED_CAPABILITY_REQUIRED_FIELDS | frozenset(
    {"contract_references"}
)
METADATA_FACET_SCHEMA_FIELDS = frozenset({"name", "schema_id", "subject_type", "schema"})
CONNECTION_TYPE_FIELDS = frozenset(
    {
        "id",
        "display_name",
        "aliases",
        "settings_schema",
        "secret_requirements",
        "advertised_roles",
        "default_recommended",
    }
)
CONNECTION_SECRET_REQUIREMENT_FIELDS = frozenset({"kind", "required", "display_name"})
PLUGIN_SETTINGS_ACTION_FIELDS = frozenset(
    {"id", "label", "description", "placement", "operation_contract_reference"}
)
PROVIDER_RUNTIME_ARTIFACT_FIELDS = frozenset({"provider_id", "capability_name", "artifact_paths"})
SUPPORTED_PROVIDER_RUNTIME_ARTIFACT_CAPABILITIES = frozenset({"model.embed"})
SUPPORTED_METADATA_FACET_SUBJECT_TYPES = frozenset({"provider"})
PLUGIN_SETTINGS_ACTION_PLACEMENT = "plugin.settings"
MAX_PLUGIN_SETTINGS_ACTIONS = 32
MAX_PLUGIN_SETTINGS_ACTION_LABEL_BYTES = 128
MAX_PLUGIN_SETTINGS_ACTION_DESCRIPTION_BYTES = 1_024
IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
VERSION_PATTERN = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
PLUGIN_EVENT_SOURCE = "kernel.plugins"
PLUGIN_INSTALLED_EVENT_TYPE = "kernel.plugin.installed"
PLUGIN_RELEASE_REPLACED_EVENT_TYPE = "kernel.plugin.release.replaced"
PLUGIN_ENABLED_EVENT_TYPE = "kernel.plugin.enabled"
PLUGIN_DISABLED_EVENT_TYPE = "kernel.plugin.disabled"
PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE = "kernel.plugin.activation.succeeded"
PLUGIN_ACTIVATION_FAILED_EVENT_TYPE = "kernel.plugin.activation.failed"
PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE = "kernel.plugin.migration.succeeded"
PLUGIN_MIGRATION_FAILED_EVENT_TYPE = "kernel.plugin.migration.failed"


class ManifestValidationPhase(StrEnum):
    SOURCE = "source"
    ACTIVATION = "activation"


class PluginLifecycleState(StrEnum):
    SOURCE_DISCOVERED = "source_discovered"
    INSTALLED = "installed"
    ENABLED = "enabled"
    ACTIVATED = "activated"
    RUNTIME_LOADED = "runtime_loaded"
    DISABLED = "disabled"
    FAILED = "failed"


DURABLE_PLUGIN_LIFECYCLE_STATES = frozenset(
    {
        PluginLifecycleState.INSTALLED,
        PluginLifecycleState.ENABLED,
        PluginLifecycleState.DISABLED,
    }
)


class PluginManifestValidationError(ValueError):
    """Raised when a plugin manifest does not match the kernel contract."""


class PluginLifecycleValidationError(ValueError):
    """Raised when durable plugin lifecycle data violates kernel invariants."""


@dataclass(frozen=True)
class PluginLifecycleRecord:
    plugin_id: str
    name: str
    version: str
    state: PluginLifecycleState
    source_root: str
    manifest_path: str
    installed_at: str
    updated_at: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "plugin_id", validate_lifecycle_identifier("plugin_id", self.plugin_id)
        )
        object.__setattr__(self, "name", validate_lifecycle_string("name", self.name))
        object.__setattr__(self, "version", validate_lifecycle_version(self.version))
        object.__setattr__(self, "state", validate_durable_plugin_lifecycle_state(self.state))
        object.__setattr__(
            self,
            "source_root",
            validate_lifecycle_string("source_root", self.source_root),
        )
        object.__setattr__(
            self,
            "manifest_path",
            validate_lifecycle_string("manifest_path", self.manifest_path),
        )
        object.__setattr__(
            self,
            "installed_at",
            validate_lifecycle_string("installed_at", self.installed_at),
        )
        object.__setattr__(
            self,
            "updated_at",
            validate_lifecycle_string("updated_at", self.updated_at),
        )


@dataclass(frozen=True)
class PluginCapabilities:
    contracts: tuple[CapabilityContractPackage, ...]
    provides: tuple[ProvidedCapability, ...]
    requires: tuple[str, ...]
    contract_requirements: tuple[RequiredCapabilityContractRequirement, ...]

    @classmethod
    def from_value(cls, value: Any) -> PluginCapabilities:
        if not isinstance(value, Mapping):
            raise PluginManifestValidationError("capabilities must be an object.")

        keys = set(value.keys())
        unknown_fields = keys - CAPABILITY_FIELDS
        if unknown_fields:
            raise PluginManifestValidationError(
                f"capabilities contains unknown fields: {format_field_names(unknown_fields)}."
            )

        requires = validate_identifier_sequence(
            field_name="capabilities.requires",
            value=value.get("requires", ()),
        )
        try:
            contracts = parse_capability_contract_packages(value.get("contracts", ()))
            provides = validate_provided_capabilities(
                value.get("provides", ()),
                maximum_contract_references=MAX_CAPABILITY_CONTRACT_REFERENCES,
            )
            provided_reference_count = sum(
                len(provided.contract_references) for provided in provides
            )
            contract_requirements = parse_required_capability_contract_requirements(
                value.get("contract_requirements", ()),
                required_capability_names=requires,
                maximum_total_references=(
                    MAX_CAPABILITY_CONTRACT_REFERENCES - provided_reference_count
                ),
            )
            capability_contract_reference_count(
                provided_references=tuple(provided.contract_references for provided in provides),
                requirements=contract_requirements,
            )
        except CapabilityContractDeclarationValidationError as exc:
            raise PluginManifestValidationError(str(exc)) from exc
        validate_construction_transform_declaration(provides)

        return cls(
            contracts=contracts,
            provides=provides,
            requires=requires,
            contract_requirements=contract_requirements,
        )


@dataclass(frozen=True)
class ProvidedCapability:
    name: str
    risk_class: RiskClass
    contract_references: tuple[CapabilityContractReference, ...]

    @classmethod
    def from_value(cls, value: Any) -> ProvidedCapability:
        if not isinstance(value, Mapping):
            raise PluginManifestValidationError("capabilities.provides items must be objects.")

        keys = set(value.keys())
        missing_fields = PROVIDED_CAPABILITY_REQUIRED_FIELDS - keys
        if missing_fields:
            raise PluginManifestValidationError(
                "capabilities.provides item is missing fields: "
                f"{format_field_names(missing_fields)}."
            )

        unknown_fields = keys - PROVIDED_CAPABILITY_FIELDS
        if unknown_fields:
            raise PluginManifestValidationError(
                "capabilities.provides item contains unknown fields: "
                f"{format_field_names(unknown_fields)}."
            )

        try:
            contract_references = parse_capability_contract_references(
                value.get("contract_references", ()),
                field_name="capabilities.provides.contract_references",
            )
        except CapabilityContractDeclarationValidationError as exc:
            raise PluginManifestValidationError(str(exc)) from exc

        return cls(
            name=validate_identifier("capabilities.provides.name", value["name"]),
            risk_class=validate_capability_risk_class(value["risk_class"]),
            contract_references=contract_references,
        )


@dataclass(frozen=True)
class PluginMetadataFacetSchema:
    name: str
    schema_id: str
    subject_type: str
    schema: Mapping[str, Any]

    @classmethod
    def from_value(cls, value: Any) -> PluginMetadataFacetSchema:
        if not isinstance(value, Mapping):
            raise PluginManifestValidationError("metadata_facet_schemas items must be objects.")

        keys = set(value.keys())
        missing_fields = METADATA_FACET_SCHEMA_FIELDS - keys
        if missing_fields:
            raise PluginManifestValidationError(
                "metadata_facet_schemas item is missing fields: "
                f"{format_field_names(missing_fields)}."
            )

        unknown_fields = keys - METADATA_FACET_SCHEMA_FIELDS
        if unknown_fields:
            raise PluginManifestValidationError(
                "metadata_facet_schemas item contains unknown fields: "
                f"{format_field_names(unknown_fields)}."
            )

        return cls(
            name=validate_identifier("metadata_facet_schemas.name", value["name"]),
            schema_id=validate_identifier("metadata_facet_schemas.schema_id", value["schema_id"]),
            subject_type=validate_metadata_facet_subject_type(value["subject_type"]),
            schema=validate_metadata_facet_schema(value["schema"]),
        )


@dataclass(frozen=True)
class PluginConnectionSecretRequirement:
    kind: str
    required: bool
    display_name: str

    @classmethod
    def from_value(cls, value: Any) -> PluginConnectionSecretRequirement:
        if not isinstance(value, Mapping):
            raise PluginManifestValidationError(
                "connection_types.secret_requirements items must be objects."
            )

        keys = set(value.keys())
        missing_fields = CONNECTION_SECRET_REQUIREMENT_FIELDS - keys
        if missing_fields:
            raise PluginManifestValidationError(
                "connection_types.secret_requirements item is missing fields: "
                f"{format_field_names(missing_fields)}."
            )

        unknown_fields = keys - CONNECTION_SECRET_REQUIREMENT_FIELDS
        if unknown_fields:
            raise PluginManifestValidationError(
                "connection_types.secret_requirements item contains unknown fields: "
                f"{format_field_names(unknown_fields)}."
            )

        required = value["required"]
        if not isinstance(required, bool):
            raise PluginManifestValidationError(
                "connection_types.secret_requirements.required must be a boolean."
            )

        return cls(
            kind=validate_identifier("connection_types.secret_requirements.kind", value["kind"]),
            required=required,
            display_name=validate_non_empty_string(
                "connection_types.secret_requirements.display_name",
                value["display_name"],
            ),
        )


@dataclass(frozen=True)
class PluginConnectionType:
    id: str
    display_name: str
    aliases: tuple[str, ...]
    settings_schema: Mapping[str, Any]
    secret_requirements: Mapping[str, PluginConnectionSecretRequirement]
    advertised_roles: tuple[str, ...]
    default_recommended: bool

    @classmethod
    def from_value(cls, value: Any) -> PluginConnectionType:
        if not isinstance(value, Mapping):
            raise PluginManifestValidationError("connection_types items must be objects.")

        keys = set(value.keys())
        missing_fields = CONNECTION_TYPE_FIELDS - keys
        if missing_fields:
            raise PluginManifestValidationError(
                f"connection_types item is missing fields: {format_field_names(missing_fields)}."
            )

        unknown_fields = keys - CONNECTION_TYPE_FIELDS
        if unknown_fields:
            raise PluginManifestValidationError(
                "connection_types item contains unknown fields: "
                f"{format_field_names(unknown_fields)}."
            )

        default_recommended = value["default_recommended"]
        if not isinstance(default_recommended, bool):
            raise PluginManifestValidationError(
                "connection_types.default_recommended must be a boolean."
            )

        return cls(
            id=validate_identifier("connection_types.id", value["id"]),
            display_name=validate_non_empty_string(
                "connection_types.display_name",
                value["display_name"],
            ),
            aliases=validate_identifier_sequence("connection_types.aliases", value["aliases"]),
            settings_schema=validate_connection_settings_schema(value["settings_schema"]),
            secret_requirements=validate_connection_secret_requirements(
                value["secret_requirements"]
            ),
            advertised_roles=validate_identifier_sequence(
                "connection_types.advertised_roles",
                value["advertised_roles"],
            ),
            default_recommended=default_recommended,
        )


@dataclass(frozen=True)
class PluginSettingsAction:
    id: str
    label: str
    description: str
    placement: str
    operation_contract_reference: CapabilityContractReference

    @classmethod
    def from_value(cls, value: Any) -> PluginSettingsAction:
        if not isinstance(value, Mapping):
            raise PluginManifestValidationError("settings_actions items must be objects.")

        keys = set(value.keys())
        missing_fields = PLUGIN_SETTINGS_ACTION_FIELDS - keys
        if missing_fields:
            raise PluginManifestValidationError(
                f"settings_actions item is missing fields: {format_field_names(missing_fields)}."
            )

        unknown_fields = keys - PLUGIN_SETTINGS_ACTION_FIELDS
        if unknown_fields:
            raise PluginManifestValidationError(
                "settings_actions item contains unknown fields: "
                f"{format_field_names(unknown_fields)}."
            )

        placement = value["placement"]
        if not isinstance(placement, str) or str.__str__(placement) != (
            PLUGIN_SETTINGS_ACTION_PLACEMENT
        ):
            raise PluginManifestValidationError(
                "settings_actions.placement must be plugin.settings."
            )

        try:
            operation_contract_reference = parse_capability_contract_references(
                (value["operation_contract_reference"],),
                field_name="settings_actions.operation_contract_reference",
                require_non_empty=True,
            )[0]
        except CapabilityContractDeclarationValidationError as exc:
            raise PluginManifestValidationError(str(exc)) from exc

        return cls(
            id=validate_plugin_settings_action_id(value["id"]),
            label=validate_plugin_settings_action_text(
                "settings_actions.label",
                value["label"],
                maximum_utf8_bytes=MAX_PLUGIN_SETTINGS_ACTION_LABEL_BYTES,
            ),
            description=validate_plugin_settings_action_text(
                "settings_actions.description",
                value["description"],
                maximum_utf8_bytes=MAX_PLUGIN_SETTINGS_ACTION_DESCRIPTION_BYTES,
            ),
            placement=PLUGIN_SETTINGS_ACTION_PLACEMENT,
            operation_contract_reference=operation_contract_reference,
        )


@dataclass(frozen=True, slots=True)
class ProviderRuntimeArtifactDeclaration:
    provider_id: str
    capability_name: str
    artifact_paths: tuple[str, ...]

    @classmethod
    def from_value(cls, value: Any) -> ProviderRuntimeArtifactDeclaration:
        if not isinstance(value, Mapping):
            raise PluginManifestValidationError("provider_runtime_artifacts items must be objects.")
        keys = set(value.keys())
        missing_fields = PROVIDER_RUNTIME_ARTIFACT_FIELDS - keys
        if missing_fields:
            raise PluginManifestValidationError(
                "provider_runtime_artifacts item is missing fields: "
                f"{format_field_names(missing_fields)}."
            )
        unknown_fields = keys - PROVIDER_RUNTIME_ARTIFACT_FIELDS
        if unknown_fields:
            raise PluginManifestValidationError(
                "provider_runtime_artifacts item contains unknown fields: "
                f"{format_field_names(unknown_fields)}."
            )
        capability_name = validate_identifier(
            "provider_runtime_artifacts.capability_name",
            value["capability_name"],
        )
        if capability_name not in SUPPORTED_PROVIDER_RUNTIME_ARTIFACT_CAPABILITIES:
            raise PluginManifestValidationError(
                "provider_runtime_artifacts.capability_name is not supported."
            )
        artifact_paths = validate_manifest_runtime_artifacts(value["artifact_paths"])
        if not artifact_paths:
            raise PluginManifestValidationError(
                "provider_runtime_artifacts.artifact_paths must not be empty."
            )
        return cls(
            provider_id=validate_identifier(
                "provider_runtime_artifacts.provider_id",
                value["provider_id"],
            ),
            capability_name=capability_name,
            artifact_paths=artifact_paths,
        )


@dataclass(frozen=True)
class PluginManifest:
    id: str
    name: str
    version: str
    type: str
    entrypoints: Mapping[str, str]
    capabilities: PluginCapabilities
    brane_types: tuple[str, ...]
    relation_types: tuple[str, ...]
    event_types: tuple[str, ...]
    projections: tuple[str, ...]
    streams: tuple[str, ...]
    migrations: tuple[str, ...]
    settings_schema: Mapping[str, Any]
    settings_actions: tuple[PluginSettingsAction, ...]
    runtime_artifacts: tuple[str, ...]
    provider_runtime_artifacts: tuple[ProviderRuntimeArtifactDeclaration, ...]
    metadata_facet_schemas: tuple[PluginMetadataFacetSchema, ...]
    connection_types: tuple[PluginConnectionType, ...]
    domain_record_types: tuple[DomainRecordTypeDeclaration, ...] = ()
    domain_record_presentations: tuple[DomainRecordPresentationDeclaration, ...] = ()
    domain_record_authority: DomainRecordAuthorityDeclaration | None = None
    view_types: tuple[PluginViewTypeDeclaration, ...] = ()

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> PluginManifest:
        return cls.from_mapping_for_phase(value, phase=ManifestValidationPhase.ACTIVATION)

    @classmethod
    def from_source_mapping(cls, value: Mapping[str, Any]) -> PluginManifest:
        return cls.from_mapping_for_phase(value, phase=ManifestValidationPhase.SOURCE)

    @classmethod
    def from_mapping_for_phase(
        cls,
        value: Mapping[str, Any],
        *,
        phase: ManifestValidationPhase,
    ) -> PluginManifest:
        if not isinstance(value, Mapping):
            raise PluginManifestValidationError("plugin manifest must be an object.")

        validate_manifest_fields(value)
        plugin_id = validate_identifier("id", value["id"])
        plugin_name = validate_non_empty_string("name", value["name"])
        plugin_version = validate_version(value["version"])
        plugin_type = validate_identifier("type", value["type"])
        capabilities = PluginCapabilities.from_value(value["capabilities"])
        brane_types = validate_identifier_sequence("brane_types", value["brane_types"])
        relation_types = validate_identifier_sequence(
            "relation_types",
            value["relation_types"],
        )
        event_types = validate_identifier_sequence("event_types", value["event_types"])
        runtime_artifacts = validate_manifest_runtime_artifacts(value.get("runtime_artifacts", ()))
        provider_runtime_artifacts = validate_provider_runtime_artifacts(
            value.get("provider_runtime_artifacts", ()),
            capabilities=capabilities,
            runtime_artifacts=runtime_artifacts,
        )
        entrypoints = validate_entrypoints(
            value["entrypoints"],
            allow_empty=allow_empty_entrypoints_for_phase(value, phase=phase),
        )
        settings_schema = validate_settings_schema(value["settings_schema"])
        connection_types = validate_connection_types(value.get("connection_types", ()))
        try:
            domain_record_types = parse_domain_record_type_declarations(
                value.get("domain_record_types", ()),
                brane_types=brane_types,
                relation_types=relation_types,
                event_types=event_types,
            )
            domain_record_presentations = parse_domain_record_presentations(
                value.get("domain_record_presentations", ()),
                domain_record_types=domain_record_types,
            )
            view_types = parse_view_type_declarations(
                value.get("view_types", ()),
                domain_record_types=domain_record_types,
                domain_record_presentations=domain_record_presentations,
                runtime_artifacts=runtime_artifacts,
            )
            domain_record_authority = parse_domain_record_authority_declaration(
                value.get("domain_record_authority"),
                plugin_id=plugin_id,
                settings_schema=settings_schema,
                connection_types=connection_types,
                domain_record_types=domain_record_types,
                capabilities=capabilities,
                entrypoints=entrypoints,
                runtime_artifacts=runtime_artifacts,
            )
        except DomainRecordValidationError as exc:
            raise PluginManifestValidationError(str(exc)) from exc
        except DomainRecordAuthorityValidationError as exc:
            raise PluginManifestValidationError(str(exc)) from exc
        except ViewTypeValidationError as exc:
            raise PluginManifestValidationError(str(exc)) from exc
        if (capabilities.contracts or domain_record_types or view_types) and len(
            plugin_id.encode("utf-8")
        ) > MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES:
            raise PluginManifestValidationError("id exceeds the declared identity byte limit.")

        return cls(
            id=plugin_id,
            name=plugin_name,
            version=plugin_version,
            type=plugin_type,
            entrypoints=entrypoints,
            capabilities=capabilities,
            brane_types=brane_types,
            relation_types=relation_types,
            event_types=event_types,
            projections=validate_identifier_sequence("projections", value["projections"]),
            streams=validate_identifier_sequence("streams", value["streams"]),
            migrations=validate_migrations(value["migrations"]),
            settings_schema=settings_schema,
            settings_actions=validate_plugin_settings_actions(value.get("settings_actions", ())),
            runtime_artifacts=runtime_artifacts,
            provider_runtime_artifacts=provider_runtime_artifacts,
            metadata_facet_schemas=validate_metadata_facet_schemas(
                value.get("metadata_facet_schemas", ())
            ),
            connection_types=connection_types,
            domain_record_types=domain_record_types,
            domain_record_presentations=domain_record_presentations,
            domain_record_authority=domain_record_authority,
            view_types=view_types,
        )


def validate_manifest_fields(value: Mapping[str, Any]) -> None:
    keys = set(value.keys())
    missing_fields = REQUIRED_MANIFEST_FIELDS - keys
    if missing_fields:
        raise PluginManifestValidationError(
            f"plugin manifest is missing fields: {format_field_names(missing_fields)}."
        )

    unknown_fields = keys - MANIFEST_FIELDS
    if unknown_fields:
        raise PluginManifestValidationError(
            f"plugin manifest contains unknown fields: {format_field_names(unknown_fields)}."
        )


def allow_empty_entrypoints_for_phase(
    value: Mapping[str, Any],
    *,
    phase: ManifestValidationPhase,
) -> bool:
    return (
        phase is ManifestValidationPhase.SOURCE
        or is_connection_type_only_manifest(value)
        or is_capability_requirement_only_manifest(value)
        or is_domain_record_contract_only_manifest(value)
        or is_sandboxed_view_application_manifest(value)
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
    for declaration in view_types:
        if not isinstance(declaration, Mapping):
            return False
        script_path = declaration.get("script_path")
        style_path = declaration.get("style_path")
        if type(script_path) is not str:
            return False
        selected_view_assets.add(script_path)
        if style_path is not None:
            if type(style_path) is not str:
                return False
            selected_view_assets.add(style_path)

    return (
        bool(view_types)
        and bool(runtime_artifacts)
        and selected_view_assets == set(runtime_artifacts)
        and not capabilities.get("contracts", ())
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
            f"{field_name} must not contain duplicate identifiers: {format_field_names(duplicates)}."
        )
    return identifiers


def validate_provided_capabilities(
    value: Any,
    *,
    maximum_contract_references: int | None = None,
) -> tuple[ProvidedCapability, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise PluginManifestValidationError("capabilities.provides must be a list.")
    parsed_capabilities: list[ProvidedCapability] = []
    reference_count = 0
    for item in value:
        capability = ProvidedCapability.from_value(item)
        reference_count += len(capability.contract_references)
        if (
            maximum_contract_references is not None
            and reference_count > maximum_contract_references
        ):
            raise PluginManifestValidationError(
                "capabilities compatibility references exceed the per-manifest limit."
            )
        parsed_capabilities.append(capability)
    capabilities = tuple(parsed_capabilities)
    duplicates = duplicate_values([capability.name for capability in capabilities])
    if duplicates:
        raise PluginManifestValidationError(
            "capabilities.provides must not contain duplicate identifiers: "
            f"{format_field_names(duplicates)}."
        )
    return capabilities


def validate_construction_transform_declaration(
    capabilities: tuple[ProvidedCapability, ...],
) -> None:
    matches = tuple(
        capability
        for capability in capabilities
        if capability.name == CONSTRUCTION_TRANSFORM_CAPABILITY_NAME
    )
    if not matches:
        return
    capability = matches[0]
    if capability.risk_class is not CONSTRUCTION_TRANSFORM_REQUIRED_RISK_CLASS:
        raise PluginManifestValidationError("construction.transform must be declared at high risk.")
    if not capability.contract_references:
        raise PluginManifestValidationError(
            "construction.transform must declare at least one exact contract reference."
        )


def validate_capability_risk_class(value: Any) -> RiskClass:
    risk_class = validate_non_empty_string("capabilities.provides.risk_class", value)
    try:
        return RiskClass(risk_class)
    except ValueError as exc:
        raise PluginManifestValidationError(
            "capabilities.provides.risk_class is not supported."
        ) from exc


def validate_migrations(value: Any) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise PluginManifestValidationError("migrations must be a list.")
    return tuple(validate_migration_path(item) for item in value)


def validate_manifest_runtime_artifacts(value: Any) -> tuple[str, ...]:
    try:
        return validate_runtime_artifact_paths(value)
    except RuntimeArtifactValidationError as exc:
        raise PluginManifestValidationError(str(exc)) from exc


def validate_provider_runtime_artifacts(
    value: Any,
    *,
    capabilities: PluginCapabilities,
    runtime_artifacts: tuple[str, ...],
) -> tuple[ProviderRuntimeArtifactDeclaration, ...]:
    if type(value) not in {list, tuple, FrozenJsonArray}:
        raise PluginManifestValidationError("provider_runtime_artifacts must be a list.")

    declarations: list[ProviderRuntimeArtifactDeclaration] = []
    for item in value:
        if len(declarations) >= MAX_RUNTIME_ARTIFACT_PATHS:
            raise PluginManifestValidationError(
                "provider_runtime_artifacts must not contain more than "
                f"{MAX_RUNTIME_ARTIFACT_PATHS} items."
            )
        declarations.append(ProviderRuntimeArtifactDeclaration.from_value(item))

    identities = tuple(
        (declaration.provider_id, declaration.capability_name) for declaration in declarations
    )
    if len(set(identities)) != len(identities):
        raise PluginManifestValidationError(
            "provider_runtime_artifacts must not contain duplicate provider and "
            "capability identities."
        )

    provided_capability_names = {capability.name for capability in capabilities.provides}
    declared_runtime_paths = set(runtime_artifacts)
    for declaration in declarations:
        if declaration.capability_name not in provided_capability_names:
            raise PluginManifestValidationError(
                "provider_runtime_artifacts.capability_name must reference a capability "
                "provided by the same manifest."
            )
        if not set(declaration.artifact_paths).issubset(declared_runtime_paths):
            raise PluginManifestValidationError(
                "provider_runtime_artifacts.artifact_paths must be a subset of runtime_artifacts."
            )

    return tuple(
        sorted(
            declarations,
            key=lambda declaration: (
                declaration.provider_id,
                declaration.capability_name,
            ),
        )
    )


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


def validate_plugin_settings_actions(value: Any) -> tuple[PluginSettingsAction, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise PluginManifestValidationError("settings_actions must be a list.")
    if len(value) > MAX_PLUGIN_SETTINGS_ACTIONS:
        raise PluginManifestValidationError(
            f"settings_actions must not contain more than {MAX_PLUGIN_SETTINGS_ACTIONS} items."
        )

    actions = tuple(PluginSettingsAction.from_value(item) for item in value)
    duplicate_ids = duplicate_values([action.id for action in actions])
    if duplicate_ids:
        raise PluginManifestValidationError(
            f"settings_actions must not contain duplicate ids: {format_field_names(duplicate_ids)}."
        )
    return actions


def validate_plugin_settings_action_id(value: Any) -> str:
    action_id = validate_identifier("settings_actions.id", value)
    snapshot = action_id if type(action_id) is str else str.__str__(action_id)
    if len(snapshot.encode("utf-8")) > MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES:
        raise PluginManifestValidationError(
            "settings_actions.id must not exceed "
            f"{MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES} UTF-8 bytes."
        )
    return snapshot


def validate_plugin_settings_action_text(
    field_name: str,
    value: Any,
    *,
    maximum_utf8_bytes: int,
) -> str:
    if not isinstance(value, str):
        raise PluginManifestValidationError(f"{field_name} must be a string.")
    snapshot = value if type(value) is str else str.__str__(value)
    if not snapshot or not is_capability_contract_unpadded(snapshot):
        raise PluginManifestValidationError(f"{field_name} must not be empty or padded.")
    try:
        encoded = snapshot.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise PluginManifestValidationError(
            f"{field_name} must contain only Unicode scalar values."
        ) from exc
    if len(encoded) > maximum_utf8_bytes:
        raise PluginManifestValidationError(
            f"{field_name} must not exceed {maximum_utf8_bytes} UTF-8 bytes."
        )
    return snapshot


def validate_metadata_facet_schemas(value: Any) -> tuple[PluginMetadataFacetSchema, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise PluginManifestValidationError("metadata_facet_schemas must be a list.")

    schemas = tuple(PluginMetadataFacetSchema.from_value(item) for item in value)
    duplicate_names = duplicate_values([schema.name for schema in schemas])
    if duplicate_names:
        raise PluginManifestValidationError(
            "metadata_facet_schemas must not contain duplicate names: "
            f"{format_field_names(duplicate_names)}."
        )

    duplicate_schema_ids = duplicate_values([schema.schema_id for schema in schemas])
    if duplicate_schema_ids:
        raise PluginManifestValidationError(
            "metadata_facet_schemas must not contain duplicate schema ids: "
            f"{format_field_names(duplicate_schema_ids)}."
        )

    return schemas


def validate_metadata_facet_subject_type(value: Any) -> str:
    subject_type = validate_non_empty_string("metadata_facet_schemas.subject_type", value)
    if subject_type not in SUPPORTED_METADATA_FACET_SUBJECT_TYPES:
        raise PluginManifestValidationError("metadata_facet_schemas.subject_type is not supported.")
    return subject_type


def validate_metadata_facet_schema(value: Any) -> Mapping[str, Any]:
    try:
        validate_json_object(value)
    except JsonValueValidationError as exc:
        raise PluginManifestValidationError(
            "metadata_facet_schemas.schema must be a JSON object."
        ) from exc
    return freeze_json_like(value)


def validate_connection_types(value: Any) -> tuple[PluginConnectionType, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise PluginManifestValidationError("connection_types must be a list.")

    connection_types = tuple(PluginConnectionType.from_value(item) for item in value)
    duplicate_ids = duplicate_values([connection_type.id for connection_type in connection_types])
    if duplicate_ids:
        raise PluginManifestValidationError(
            f"connection_types must not contain duplicate ids: {format_field_names(duplicate_ids)}."
        )
    return connection_types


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


def validate_connection_secret_requirements(
    value: Any,
) -> Mapping[str, PluginConnectionSecretRequirement]:
    if not isinstance(value, Mapping):
        raise PluginManifestValidationError(
            "connection_types.secret_requirements must be an object."
        )

    requirements: dict[str, PluginConnectionSecretRequirement] = {}
    for key, requirement in value.items():
        requirement_name = validate_identifier("connection_types.secret_requirements key", key)
        requirements[requirement_name] = PluginConnectionSecretRequirement.from_value(requirement)
    return MappingProxyType(requirements)


def validate_version(value: Any) -> str:
    version = validate_non_empty_string("version", value)
    if not VERSION_PATTERN.fullmatch(version):
        raise PluginManifestValidationError("version must use numeric x.y.z format.")
    return version


def validate_identifier(field_name: str, value: Any) -> str:
    identifier = validate_non_empty_string(field_name, value)
    if not IDENTIFIER_PATTERN.fullmatch(identifier):
        raise PluginManifestValidationError(f"{field_name} must be a lowercase dotted identifier.")
    return identifier


def validate_non_empty_string(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise PluginManifestValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise PluginManifestValidationError(f"{field_name} must not be empty or padded.")
    return value


def validate_lifecycle_string(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise PluginLifecycleValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise PluginLifecycleValidationError(f"{field_name} must not be empty or padded.")
    return value


def validate_lifecycle_identifier(field_name: str, value: Any) -> str:
    identifier = validate_lifecycle_string(field_name, value)
    if not IDENTIFIER_PATTERN.fullmatch(identifier):
        raise PluginLifecycleValidationError(f"{field_name} must be a lowercase dotted identifier.")
    return identifier


def validate_lifecycle_version(value: Any) -> str:
    version = validate_lifecycle_string("version", value)
    if not VERSION_PATTERN.fullmatch(version):
        raise PluginLifecycleValidationError("version must use numeric x.y.z format.")
    return version


def validate_plugin_lifecycle_state(value: PluginLifecycleState | str) -> PluginLifecycleState:
    if isinstance(value, PluginLifecycleState):
        return value
    if isinstance(value, str):
        try:
            return PluginLifecycleState(value)
        except ValueError as exc:
            raise PluginLifecycleValidationError(
                "plugin lifecycle state is not supported."
            ) from exc
    raise PluginLifecycleValidationError("plugin lifecycle state must be a string.")


def validate_durable_plugin_lifecycle_state(
    value: PluginLifecycleState | str,
) -> PluginLifecycleState:
    state = validate_plugin_lifecycle_state(value)
    if state not in DURABLE_PLUGIN_LIFECYCLE_STATES:
        raise PluginLifecycleValidationError(
            f"plugin lifecycle state is not durable: {state.value}."
        )
    return state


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
