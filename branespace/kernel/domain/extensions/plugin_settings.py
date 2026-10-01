from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_encoding import (
    canonical_json_bytes,
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    MAX_CAPABILITY_CONTRACT_PROPERTY_NAME_BYTES,
    MAX_CAPABILITY_CONTRACT_SCHEMA_BYTES,
    MAX_CAPABILITY_CONTRACT_SCHEMA_DEPTH,
    MAX_CAPABILITY_CONTRACT_SCHEMA_NODES,
    CapabilityContractDeclarationValidationError,
    CapabilityContractInstanceBudgetExceeded,
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginManifestValidationError,
    validate_identifier,
    validate_version,
)
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretValueValidationError,
    validate_no_raw_secret_values,
)

PLUGIN_SETTINGS_SCOPE_TYPE = "plugin"
PLUGIN_SETTINGS_DOCUMENT_KEY = "kernel.plugin_settings.document.v1"
PLUGIN_SETTINGS_REPLACE_COMMAND_NAME = "kernel.plugin_settings.replace"
PLUGIN_SETTINGS_EVENT_SOURCE = "kernel.plugin_settings"
PLUGIN_SETTINGS_REPLACED_EVENT_TYPE = "kernel.plugin_settings.replaced"

PLUGIN_SETTINGS_OPTIONS_ANNOTATION = "x-branespace-options"
PLUGIN_SETTINGS_UI_ANNOTATION = "x-branespace-ui"
PLUGIN_SETTINGS_CAPABILITY_MODEL_OPTIONS_CONTRACT_ID = "plugin.settings.capability_model_options.v1"
PLUGIN_SETTINGS_CAPABILITY_MODEL_SELECTOR_KIND = "capability-model-selector"
PLUGIN_SETTINGS_CAPABILITY_MODEL_SELECTOR_CARDINALITY = "one"
PLUGIN_SETTINGS_MODEL_SELECTOR_CAPABILITIES = frozenset({"model.infer", "model.embed"})

MAX_PLUGIN_SETTINGS_MODEL_SELECTOR_ID_BYTES = 255
MAX_PLUGIN_SETTINGS_REVISION_BYTES = 255
MAX_PLUGIN_SETTINGS_TIMESTAMP_BYTES = 255

PLUGIN_SETTINGS_INSTANCE_VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=20_000,
    max_depth=MAX_CAPABILITY_CONTRACT_SCHEMA_DEPTH,
    max_string_utf8_bytes=1_048_576,
    max_array_items=10_000,
    max_integer_bits=64,
)

_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_ANNOTATION_FIELDS = frozenset({"kind", "capability", "cardinality"})
_MODEL_SELECTOR_FIELDS = frozenset({"provider_id", "model_id"})


class PluginSettingsValidationError(ValueError):
    """Raised when a plugin settings artifact, document, or snapshot is invalid."""


@dataclass(frozen=True, slots=True)
class PluginSettingsSchemaArtifact:
    plugin_id: str
    plugin_version: str
    manifest_digest: str
    schema: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "plugin_id",
            validate_plugin_settings_plugin_id(self.plugin_id),
        )
        object.__setattr__(
            self,
            "plugin_version",
            validate_plugin_settings_plugin_version(self.plugin_version),
        )
        object.__setattr__(
            self,
            "manifest_digest",
            _validate_manifest_digest(self.manifest_digest),
        )
        object.__setattr__(self, "schema", _freeze_json_object("schema", self.schema))


@dataclass(frozen=True, slots=True)
class PluginSettingsModelSelector:
    field_path: tuple[str, ...]
    capability_name: str
    provider_id: str
    model_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.field_path, tuple) or not self.field_path:
            raise PluginSettingsValidationError("field_path must be a non-empty tuple.")
        normalized_path = tuple(
            _validate_bounded_text(
                "field_path item",
                item,
                maximum_utf8_bytes=MAX_CAPABILITY_CONTRACT_PROPERTY_NAME_BYTES,
            )
            for item in self.field_path
        )
        object.__setattr__(self, "field_path", normalized_path)
        if (
            not isinstance(self.capability_name, str)
            or self.capability_name not in PLUGIN_SETTINGS_MODEL_SELECTOR_CAPABILITIES
        ):
            raise PluginSettingsValidationError("capability_name is unsupported.")
        object.__setattr__(
            self,
            "capability_name",
            self.capability_name
            if type(self.capability_name) is str
            else str.__str__(self.capability_name),
        )
        object.__setattr__(
            self,
            "provider_id",
            _validate_model_selector_id("provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "model_id",
            _validate_model_selector_id("model_id", self.model_id),
        )


@dataclass(frozen=True, slots=True)
class ValidatedPluginSettingsDocument:
    settings: Mapping[str, Any]
    model_selectors: tuple[PluginSettingsModelSelector, ...]

    def __post_init__(self) -> None:
        settings = _freeze_safe_settings(self.settings)
        if not isinstance(self.model_selectors, tuple) or not all(
            isinstance(selector, PluginSettingsModelSelector) for selector in self.model_selectors
        ):
            raise PluginSettingsValidationError(
                "model_selectors must be a tuple of PluginSettingsModelSelector values."
            )
        object.__setattr__(self, "settings", settings)


@dataclass(frozen=True, slots=True)
class PluginSettingsSnapshot:
    plugin_id: str
    plugin_version: str
    manifest_digest: str
    revision: str
    settings: Mapping[str, Any]
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "plugin_id",
            validate_plugin_settings_plugin_id(self.plugin_id),
        )
        object.__setattr__(
            self,
            "plugin_version",
            validate_plugin_settings_plugin_version(self.plugin_version),
        )
        object.__setattr__(
            self,
            "manifest_digest",
            _validate_manifest_digest(self.manifest_digest),
        )
        revision = validate_plugin_settings_revision(self.revision)
        if revision is None:
            raise PluginSettingsValidationError("revision must not be absent on a snapshot.")
        object.__setattr__(self, "revision", revision)
        object.__setattr__(self, "settings", _freeze_safe_settings(self.settings))
        object.__setattr__(
            self,
            "created_at",
            _validate_bounded_text(
                "created_at",
                self.created_at,
                maximum_utf8_bytes=MAX_PLUGIN_SETTINGS_TIMESTAMP_BYTES,
            ),
        )
        object.__setattr__(
            self,
            "updated_at",
            _validate_bounded_text(
                "updated_at",
                self.updated_at,
                maximum_utf8_bytes=MAX_PLUGIN_SETTINGS_TIMESTAMP_BYTES,
            ),
        )


@dataclass(slots=True)
class _SchemaTraversalState:
    nodes: int = 0


def validate_plugin_settings_document(
    settings: Any,
    schema: Mapping[str, Any],
) -> ValidatedPluginSettingsDocument:
    """Validate and freeze one complete plugin-scoped settings document."""

    settings_snapshot = _snapshot_json_object("settings", settings)
    try:
        validate_no_raw_secret_values(settings_snapshot)
    except SecretValueValidationError as exc:
        raise PluginSettingsValidationError(
            "plugin settings must not contain raw secret-like values."
        ) from exc

    schema_snapshot = _snapshot_json_object("schema", schema)
    try:
        if len(canonical_json_bytes(schema_snapshot)) > MAX_CAPABILITY_CONTRACT_SCHEMA_BYTES:
            raise PluginSettingsValidationError("plugin settings schema exceeds the byte limit.")
    except CapabilityContractDeclarationValidationError as exc:
        raise PluginSettingsValidationError("plugin settings schema must be valid JSON.") from exc
    cleaned_schema = _clean_settings_schema(
        schema_snapshot,
        field_path=(),
        is_object_field=False,
        state=_SchemaTraversalState(),
        depth=1,
    )
    try:
        validate_capability_contract_instance(
            cleaned_schema,
            settings_snapshot,
            budget=PLUGIN_SETTINGS_INSTANCE_VALIDATION_BUDGET,
        )
    except (
        CapabilityContractDeclarationValidationError,
        CapabilityContractInstanceValidationError,
        CapabilityContractInstanceBudgetExceeded,
    ) as exc:
        raise PluginSettingsValidationError(
            "plugin settings do not satisfy the supported closed schema."
        ) from exc

    selectors = tuple(
        _extract_present_model_selectors(
            schema_snapshot,
            settings_snapshot,
            cleaned_schema=cleaned_schema,
            field_path=(),
            is_object_field=False,
        )
    )
    return ValidatedPluginSettingsDocument(
        settings=settings_snapshot,
        model_selectors=selectors,
    )


def validate_plugin_settings_plugin_id(value: Any) -> str:
    try:
        plugin_id = validate_identifier("plugin_id", value)
    except PluginManifestValidationError as exc:
        raise PluginSettingsValidationError(str(exc)) from exc
    return plugin_id if type(plugin_id) is str else str.__str__(plugin_id)


def validate_plugin_settings_plugin_version(value: Any) -> str:
    try:
        plugin_version = validate_version(value)
    except PluginManifestValidationError as exc:
        raise PluginSettingsValidationError(str(exc)) from exc
    return plugin_version if type(plugin_version) is str else str.__str__(plugin_version)


def validate_plugin_settings_revision(value: Any) -> str | None:
    if value is None:
        return None
    return _validate_bounded_text(
        "revision",
        value,
        maximum_utf8_bytes=MAX_PLUGIN_SETTINGS_REVISION_BYTES,
    )


def is_plugin_settings_document_coordinate(*, scope_type: Any, key: Any) -> bool:
    return scope_type == PLUGIN_SETTINGS_SCOPE_TYPE and key == PLUGIN_SETTINGS_DOCUMENT_KEY


def _clean_settings_schema(
    schema: Any,
    *,
    field_path: tuple[str, ...],
    is_object_field: bool,
    state: _SchemaTraversalState,
    depth: int,
) -> Any:
    if depth > MAX_CAPABILITY_CONTRACT_SCHEMA_DEPTH:
        raise PluginSettingsValidationError("plugin settings schema exceeds the depth limit.")
    state.nodes += 1
    if state.nodes > MAX_CAPABILITY_CONTRACT_SCHEMA_NODES:
        raise PluginSettingsValidationError("plugin settings schema exceeds the node limit.")
    if not isinstance(schema, Mapping):
        return schema

    cleaned = dict(schema)
    _remove_presentation_annotations(cleaned, is_object_field=is_object_field)
    cleaned.pop("default", None)
    cleaned.pop(PLUGIN_SETTINGS_OPTIONS_ANNOTATION, None)

    properties = cleaned.get("properties")
    if isinstance(properties, Mapping):
        cleaned["properties"] = {
            property_name: _clean_settings_schema(
                property_schema,
                field_path=field_path + (property_name,),
                is_object_field=True,
                state=state,
                depth=depth + 1,
            )
            for property_name, property_schema in properties.items()
        }
    if "items" in cleaned:
        cleaned["items"] = _clean_settings_schema(
            cleaned["items"],
            field_path=field_path,
            is_object_field=False,
            state=state,
            depth=depth + 1,
        )
    if PLUGIN_SETTINGS_OPTIONS_ANNOTATION in schema:
        _validate_model_selector_annotation(
            schema[PLUGIN_SETTINGS_OPTIONS_ANNOTATION],
            cleaned_schema=cleaned,
            field_path=field_path,
            is_object_field=is_object_field,
        )
    if "default" in schema:
        try:
            validate_no_raw_secret_values({"default": schema["default"]})
            validate_capability_contract_instance(
                cleaned, schema["default"], budget=PLUGIN_SETTINGS_INSTANCE_VALIDATION_BUDGET
            )
        except (
            SecretValueValidationError,
            CapabilityContractDeclarationValidationError,
            CapabilityContractInstanceValidationError,
            CapabilityContractInstanceBudgetExceeded,
        ) as exc:
            raise PluginSettingsValidationError(
                "plugin settings default must satisfy its declared schema."
            ) from exc
    return cleaned


def _remove_presentation_annotations(schema: dict[str, Any], *, is_object_field: bool) -> None:
    for key in ("title", "description"):
        if key in schema and not isinstance(schema.pop(key), str):
            raise PluginSettingsValidationError(f"plugin settings {key} must be a string.")
    if PLUGIN_SETTINGS_UI_ANNOTATION in schema:
        annotation = schema.pop(PLUGIN_SETTINGS_UI_ANNOTATION)
        if (
            annotation != "multiline"
            or not is_object_field
            or schema.get("type") != "string"
            or "enum" in schema
        ):
            raise PluginSettingsValidationError(
                "x-branespace-ui supports multiline only on a string property without an enum."
            )


def _validate_model_selector_annotation(
    annotation: Any,
    *,
    cleaned_schema: Mapping[str, Any],
    field_path: tuple[str, ...],
    is_object_field: bool,
) -> str:
    if not is_object_field or not field_path:
        raise PluginSettingsValidationError(
            "x-branespace-options is supported only on a non-root object field."
        )
    if not isinstance(annotation, Mapping) or frozenset(annotation) != _ANNOTATION_FIELDS:
        raise PluginSettingsValidationError(
            "x-branespace-options must match "
            f"{PLUGIN_SETTINGS_CAPABILITY_MODEL_OPTIONS_CONTRACT_ID}."
        )
    if annotation["kind"] != PLUGIN_SETTINGS_CAPABILITY_MODEL_SELECTOR_KIND:
        raise PluginSettingsValidationError("x-branespace-options.kind is unsupported.")
    capability_name = annotation["capability"]
    if (
        not isinstance(capability_name, str)
        or capability_name not in PLUGIN_SETTINGS_MODEL_SELECTOR_CAPABILITIES
    ):
        raise PluginSettingsValidationError("x-branespace-options.capability is unsupported.")
    if annotation["cardinality"] != PLUGIN_SETTINGS_CAPABILITY_MODEL_SELECTOR_CARDINALITY:
        raise PluginSettingsValidationError("x-branespace-options.cardinality is unsupported.")
    _validate_model_selector_field_schema(cleaned_schema)
    return capability_name


def _validate_model_selector_field_schema(schema: Mapping[str, Any]) -> None:
    if (
        frozenset(schema) != {"type", "properties", "required", "additionalProperties"}
        or schema.get("type") != "object"
        or schema.get("additionalProperties") is not False
    ):
        raise PluginSettingsValidationError(
            "a model selector annotation requires one exact closed object field."
        )
    properties = schema.get("properties")
    if not isinstance(properties, Mapping) or frozenset(properties) != _MODEL_SELECTOR_FIELDS:
        raise PluginSettingsValidationError(
            "a model selector field must contain only provider_id and model_id."
        )
    required = schema.get("required")
    if (
        not isinstance(required, Sequence)
        or isinstance(required, str | bytes | bytearray)
        or len(required) != 2
        or frozenset(required) != _MODEL_SELECTOR_FIELDS
    ):
        raise PluginSettingsValidationError(
            "a model selector field must require provider_id and model_id exactly once."
        )
    for name in sorted(_MODEL_SELECTOR_FIELDS):
        property_schema = properties[name]
        if not isinstance(property_schema, Mapping) or property_schema.get("type") != "string":
            raise PluginSettingsValidationError(
                "model selector provider_id and model_id schemas must be strings."
            )


def _extract_present_model_selectors(
    schema: Any,
    value: Any,
    *,
    cleaned_schema: Mapping[str, Any],
    field_path: tuple[str, ...],
    is_object_field: bool,
) -> list[PluginSettingsModelSelector]:
    if not isinstance(schema, Mapping):
        return []
    if PLUGIN_SETTINGS_OPTIONS_ANNOTATION in schema:
        capability_name = _validate_model_selector_annotation(
            schema[PLUGIN_SETTINGS_OPTIONS_ANNOTATION],
            cleaned_schema=cleaned_schema,
            field_path=field_path,
            is_object_field=is_object_field,
        )
        if not isinstance(value, Mapping):
            raise PluginSettingsValidationError("a present model selector must be an object.")
        return [
            PluginSettingsModelSelector(
                field_path=field_path,
                capability_name=capability_name,
                provider_id=value["provider_id"],
                model_id=value["model_id"],
            )
        ]

    selectors: list[PluginSettingsModelSelector] = []
    if schema.get("type") == "object" and isinstance(value, Mapping):
        properties = schema.get("properties")
        if isinstance(properties, Mapping):
            for property_name, property_schema in properties.items():
                if property_name in value:
                    selectors.extend(
                        _extract_present_model_selectors(
                            property_schema,
                            value[property_name],
                            cleaned_schema=cleaned_schema["properties"][property_name],
                            field_path=field_path + (property_name,),
                            is_object_field=True,
                        )
                    )
    elif schema.get("type") == "array" and isinstance(value, list | FrozenJsonArray):
        item_schema = schema.get("items")
        for index, item in enumerate(value):
            selectors.extend(
                _extract_present_model_selectors(
                    item_schema,
                    item,
                    cleaned_schema=cleaned_schema["items"],
                    field_path=field_path + (f"[{index}]",),
                    is_object_field=False,
                )
            )
    return selectors


def _freeze_safe_settings(value: Any) -> Mapping[str, Any]:
    snapshot = _snapshot_json_object("settings", value)
    try:
        validate_no_raw_secret_values(snapshot)
    except SecretValueValidationError as exc:
        raise PluginSettingsValidationError(
            "plugin settings must not contain raw secret-like values."
        ) from exc
    return freeze_json_like(snapshot)


def _freeze_json_object(field_name: str, value: Any) -> Mapping[str, Any]:
    return freeze_json_like(_snapshot_json_object(field_name, value))


def _snapshot_json_object(field_name: str, value: Any) -> dict[str, Any]:
    try:
        snapshot = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise PluginSettingsValidationError(f"{field_name} must be JSON-compatible.") from exc
    if not isinstance(snapshot, dict):
        raise PluginSettingsValidationError(f"{field_name} must be a JSON object.")
    return snapshot


def _validate_manifest_digest(value: Any) -> str:
    if not isinstance(value, str) or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise PluginSettingsValidationError("manifest_digest must be a lowercase sha256 digest.")
    return value if type(value) is str else str.__str__(value)


def _validate_model_selector_id(field_name: str, value: Any) -> str:
    return _validate_bounded_text(
        field_name,
        value,
        maximum_utf8_bytes=MAX_PLUGIN_SETTINGS_MODEL_SELECTOR_ID_BYTES,
    )


def _validate_bounded_text(
    field_name: str,
    value: Any,
    *,
    maximum_utf8_bytes: int,
) -> str:
    if not isinstance(value, str):
        raise PluginSettingsValidationError(f"{field_name} must be a string.")
    snapshot = value if type(value) is str else str.__str__(value)
    if not snapshot or not is_capability_contract_unpadded(snapshot):
        raise PluginSettingsValidationError(f"{field_name} must not be empty or padded.")
    try:
        encoded = snapshot.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise PluginSettingsValidationError(
            f"{field_name} must contain only Unicode scalar values."
        ) from exc
    if len(encoded) > maximum_utf8_bytes:
        raise PluginSettingsValidationError(
            f"{field_name} must not exceed {maximum_utf8_bytes} UTF-8 bytes."
        )
    return snapshot
