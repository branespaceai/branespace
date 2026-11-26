from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleValidationError,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionValidationError,
    validate_connection_type_id,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    to_json_compatible,
    validate_json_object,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretValueValidationError,
    is_secret_key,
    validate_no_raw_secret_values,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.transactions import TransactionError
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.activation import activation_statuses_from_events
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    DeclaredPluginConnectionTypeCatalog,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
    SourcePluginDiscovery,
    SourcePluginRecord,
)


class ConnectionContractResolutionError(ValueError):
    """Raised when an activated connection type contract cannot be used."""


class ConnectionContractResolutionUnavailable(ConnectionContractResolutionError):
    """Raised when activated connection contracts cannot be read safely."""


SCHEMA_ANNOTATIONS = frozenset({"title", "description", "default"})
OBJECT_SCHEMA_KEYWORDS = (
    frozenset({"type", "additionalProperties", "properties", "required"}) | SCHEMA_ANNOTATIONS
)
PRIMITIVE_SCHEMA_KEYWORDS = frozenset({"type"}) | SCHEMA_ANNOTATIONS
NUMBER_SCHEMA_KEYWORDS = PRIMITIVE_SCHEMA_KEYWORDS | {"minimum", "maximum"}
STRING_SCHEMA_KEYWORDS = PRIMITIVE_SCHEMA_KEYWORDS | {"minLength", "maxLength", "enum"}
SUPPORTED_SCHEMA_TYPES = frozenset({"string", "integer", "number", "boolean", "object"})


@dataclass(frozen=True)
class ResolvedConnectionType:
    plugin_id: str
    connection_type_id: str
    digest: str
    settings_schema: Mapping[str, Any]
    required_secret_names: frozenset[str]
    allowed_secret_names: frozenset[str]
    display_name: str | None = None


def resolve_activated_connection_type(
    app_home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    *,
    storage_provider: ConversationStorageProvider,
    _source_discovery: SourcePluginDiscovery | None = None,
    _activation_candidates: tuple[ActivationManifestCandidate, ...] | None = None,
) -> ResolvedConnectionType:
    """Resolve one activated declaration through the supplied Core provider."""
    from .storage import connection_storage

    try:
        normalized = validate_connection_type_id(connection_type_id)
    except ConnectionValidationError as exc:
        raise ConnectionContractResolutionError(str(exc)) from exc
    try:
        provider = connection_storage(storage_provider)
        with provider.session(readonly=True) as session, session.read_snapshot():
            return resolve_activated_connection_type_in_session(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                connection_type_id=normalized,
                storage_session=session,
                _source_discovery=_source_discovery,
                _activation_candidates=_activation_candidates,
            )
    except CoreStorageUnavailable, ConversationStorageError, TransactionError:
        raise ConnectionContractResolutionUnavailable(
            "activated connection type contracts are unavailable."
        ) from None


def resolve_activated_connection_type_in_session(
    app_home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    *,
    storage_session: ConversationStorageSession,
    _source_discovery: SourcePluginDiscovery | None = None,
    _activation_candidates: tuple[ActivationManifestCandidate, ...] | None = None,
) -> ResolvedConnectionType:
    """Use the caller's existing snapshot or writer; no session is opened here.

    Detached source observations never carry activation authority. Canonical
    eligibility is read through the required session in the caller's scope.
    """
    if storage_session is None:
        raise TypeError("connection contract reads require a storage session.")
    try:
        normalized_connection_type_id = validate_connection_type_id(connection_type_id)
    except ConnectionValidationError as exc:
        raise ConnectionContractResolutionError(str(exc)) from exc
    if _source_discovery is None:
        if _activation_candidates is not None:
            raise ConnectionContractResolutionUnavailable(
                "activated connection type contracts are unavailable."
            )
        discovery = discover_source_plugins(plugin_source_roots)
    else:
        if type(_source_discovery) is not SourcePluginDiscovery or any(
            type(values) is not tuple or any(type(value) is not expected for value in values)
            for values, expected in (
                (_source_discovery.records, SourcePluginRecord),
                (_source_discovery.errors, SourceManifestError),
                (_source_discovery.conflicts, SourceManifestConflict),
            )
        ):
            raise ConnectionContractResolutionUnavailable(
                "activated connection type contracts are unavailable."
            )
        discovery = _source_discovery
    if _activation_candidates is None:
        activation_candidates = discover_activation_manifest_candidates(discovery)
    else:
        if (
            type(_activation_candidates) is not tuple
            or any(type(item) is not ActivationManifestCandidate for item in _activation_candidates)
            or tuple((item.plugin_id, item.manifest_path) for item in _activation_candidates)
            != tuple((item.manifest.id, item.manifest_path) for item in discovery.records)
        ):
            raise ConnectionContractResolutionUnavailable(
                "activated connection type contracts are unavailable."
            )
        activation_candidates = _activation_candidates
    # Only declarations of this exact type can affect its eligibility. Keep
    # every declarer so the contract owner still rejects ambiguous ownership,
    # without decoding unrelated plugins' activation histories on each check.
    activation_candidates = tuple(
        candidate
        for candidate in activation_candidates
        if candidate.manifest is not None
        and any(
            declaration.id == normalized_connection_type_id
            for declaration in candidate.manifest.connection_types
        )
    )
    try:
        facts = storage_session.lifecycle.current_activation_facts(
            plugin_ids=tuple(sorted({candidate.plugin_id for candidate in activation_candidates})),
        )
        lifecycle_records = tuple(item.lifecycle for item in facts)
        activation_statuses = activation_statuses_from_events(
            item.activation_event for item in facts if item.activation_event is not None
        )
    except (
        EventValidationError,
        PluginLifecycleValidationError,
        ConversationStorageError,
        TransactionError,
        KeyError,
        TypeError,
    ):
        raise ConnectionContractResolutionUnavailable(
            "activated connection type contracts are unavailable."
        ) from None

    activated = currently_activated_plugin_manifests(
        lifecycle_records=lifecycle_records,
        activation_candidates=activation_candidates,
        activation_statuses=activation_statuses,
    )
    return _resolve_connection_type_from_activated(activated, normalized_connection_type_id)


def _resolve_connection_type_from_activated(
    activated: Iterable[ActivatedPluginManifest],
    connection_type_id: str,
) -> ResolvedConnectionType:
    """Project one exact type from a caller's current activated observation.

    This helper performs no discovery and retains nothing. The app caller owns
    fresh source/lifecycle evidence for its single callback-free input join.
    """
    try:
        normalized_connection_type_id = validate_connection_type_id(connection_type_id)
    except ConnectionValidationError as exc:
        raise ConnectionContractResolutionError(str(exc)) from exc
    catalog = DeclaredPluginConnectionTypeCatalog.from_manifests(
        record.manifest for record in activated
    )
    matches = tuple(
        connection_type
        for connection_type in catalog.connection_types()
        if connection_type.connection_type_id == normalized_connection_type_id
    )
    if not matches:
        raise ConnectionContractResolutionError(
            f"connection type is not activated: {normalized_connection_type_id}."
        )
    if len(matches) > 1:
        raise ConnectionContractResolutionError(
            f"connection type is declared by multiple activated plugins: "
            f"{normalized_connection_type_id}."
        )

    match = matches[0]
    allowed_secret_names = frozenset(match.secret_requirements)
    required_secret_names = frozenset(
        name
        for name, requirement in match.secret_requirements.items()
        if bool(requirement.get("required"))
    )
    return ResolvedConnectionType(
        plugin_id=match.plugin_id,
        connection_type_id=match.connection_type_id,
        digest=match.digest,
        settings_schema=match.settings_schema,
        required_secret_names=required_secret_names,
        allowed_secret_names=allowed_secret_names,
        display_name=match.display_name,
    )


def validate_connection_settings_against_schema(
    settings: Mapping[str, Any],
    schema: Mapping[str, Any],
) -> Mapping[str, Any]:
    try:
        validate_json_object(settings)
        compatible_settings = to_json_compatible(settings)
        compatible_schema = to_json_compatible(schema)
    except JsonValueValidationError as exc:
        raise ConnectionContractResolutionError("settings must be a JSON object.") from exc
    if not isinstance(compatible_settings, Mapping) or not isinstance(compatible_schema, Mapping):
        raise ConnectionContractResolutionError("settings schema must be a JSON object.")

    normalized = _validate_closed_object(
        value=compatible_settings,
        schema=compatible_schema,
        field_path="settings",
    )
    _validate_settings_contain_no_raw_secrets(normalized)
    return MappingProxyType(normalized)


def validate_connection_settings_non_secret_metadata(
    settings: Mapping[str, Any],
) -> Mapping[str, Any]:
    try:
        validate_json_object(settings)
        compatible_settings = to_json_compatible(settings)
    except JsonValueValidationError as exc:
        raise ConnectionContractResolutionError("settings must be a JSON object.") from exc
    if not isinstance(compatible_settings, Mapping):
        raise ConnectionContractResolutionError("settings must be a JSON object.")
    _validate_settings_contain_no_raw_secrets(compatible_settings)
    return compatible_settings


def _validate_closed_object(
    *,
    value: Mapping[str, Any],
    schema: Mapping[str, Any],
    field_path: str,
    _schema_validated: bool = False,
) -> dict[str, Any]:
    if not _schema_validated:
        _validate_property_schema(schema=schema, field_path=field_path)
    _reject_unsupported_schema_keywords(
        schema,
        allowed_keywords=OBJECT_SCHEMA_KEYWORDS,
        field_path=field_path,
    )
    if schema.get("type") != "object":
        raise ConnectionContractResolutionError(f"{field_path} schema must have type object.")
    if schema.get("additionalProperties") is not False:
        raise ConnectionContractResolutionError(
            f"{field_path} schema must set additionalProperties false."
        )

    properties = schema.get("properties", {})
    if properties is None:
        properties = {}
    if not isinstance(properties, Mapping):
        raise ConnectionContractResolutionError(f"{field_path} schema properties must be object.")

    required = _required_fields(schema, field_path=field_path)
    _validate_required_fields_are_declared(
        required=required,
        properties=properties,
        field_path=field_path,
    )
    unknown_fields = frozenset(value) - frozenset(properties)
    if unknown_fields:
        raise ConnectionContractResolutionError(
            f"unknown setting: {_format_field_names(unknown_fields)}"
        )
    missing_fields = required - frozenset(value)
    if missing_fields:
        raise ConnectionContractResolutionError(
            f"missing required setting: {_format_field_names(missing_fields)}"
        )

    normalized: dict[str, Any] = {}
    for name, nested_value in value.items():
        property_schema = properties[name]
        if not isinstance(property_schema, Mapping):
            raise ConnectionContractResolutionError(
                f"{field_path}.{name} schema must be an object."
            )
        normalized[name] = _validate_property_value(
            value=nested_value,
            schema=property_schema,
            field_path=f"{field_path}.{name}",
        )
    return normalized


def _validate_declared_property_schemas(
    *,
    properties: Mapping[str, Any],
    field_path: str,
) -> None:
    for name, property_schema in properties.items():
        if not isinstance(property_schema, Mapping):
            raise ConnectionContractResolutionError(
                f"{field_path}.{name} schema must be an object."
            )
        _validate_property_schema(schema=property_schema, field_path=f"{field_path}.{name}")


def _validate_property_schema(*, schema: Mapping[str, Any], field_path: str) -> None:
    property_type = schema.get("type")
    allowed_keywords = (
        OBJECT_SCHEMA_KEYWORDS
        if property_type == "object"
        else STRING_SCHEMA_KEYWORDS
        if property_type == "string"
        else NUMBER_SCHEMA_KEYWORDS
        if property_type in ("integer", "number")
        else PRIMITIVE_SCHEMA_KEYWORDS
    )
    _reject_unsupported_schema_keywords(
        schema,
        allowed_keywords=allowed_keywords,
        field_path=field_path,
    )
    if not isinstance(property_type, str) or property_type not in SUPPORTED_SCHEMA_TYPES:
        raise ConnectionContractResolutionError(f"{field_path} schema type is not supported.")
    for keyword in ("title", "description"):
        if keyword in schema:
            if type(schema[keyword]) is not str:
                raise ConnectionContractResolutionError(
                    f"{field_path} schema annotation must be text."
                )
            try:
                schema[keyword].encode("utf-8")
            except UnicodeEncodeError:
                raise ConnectionContractResolutionError(
                    f"{field_path} schema annotation is invalid."
                ) from None
    if property_type in ("integer", "number"):
        for keyword in ("minimum", "maximum"):
            if keyword in schema and (
                type(schema[keyword]) not in {int, float}
                or type(schema[keyword]) is float
                and not math.isfinite(schema[keyword])
            ):
                raise ConnectionContractResolutionError(
                    f"{field_path} schema numeric bound is invalid."
                )
        if "minimum" in schema and "maximum" in schema and schema["minimum"] > schema["maximum"]:
            raise ConnectionContractResolutionError(
                f"{field_path} schema numeric bounds are reversed."
            )
    if property_type == "string":
        for keyword in ("minLength", "maxLength"):
            if keyword in schema and (type(schema[keyword]) is not int or schema[keyword] < 0):
                raise ConnectionContractResolutionError(
                    f"{field_path} schema string length is invalid."
                )
        if "maxLength" in schema and schema.get("minLength", 0) > schema["maxLength"]:
            raise ConnectionContractResolutionError(
                f"{field_path} schema string length is invalid."
            )
        if "enum" in schema:
            choices = schema["enum"]
            if (
                not isinstance(choices, list)
                or not choices
                or not all(isinstance(choice, str) for choice in choices)
                or len(set(choices)) != len(choices)
            ):
                raise ConnectionContractResolutionError(
                    f"{field_path} schema enum must be a nonempty list of distinct strings."
                )
            string_schema = {key: value for key, value in schema.items() if key != "enum"}
            for choice in choices:
                _validate_property_value(value=choice, schema=string_schema, field_path=field_path)
            _validate_settings_contain_no_raw_secrets({"enum": choices})
    if property_type == "object":
        if schema.get("additionalProperties") is not False:
            raise ConnectionContractResolutionError(
                f"{field_path} schema must set additionalProperties false."
            )
        nested_properties = schema.get("properties", {})
        if nested_properties is None:
            nested_properties = {}
        if not isinstance(nested_properties, Mapping):
            raise ConnectionContractResolutionError(
                f"{field_path} schema properties must be object."
            )
        required = _required_fields(schema, field_path=field_path)
        _validate_required_fields_are_declared(
            required=required,
            properties=nested_properties,
            field_path=field_path,
        )
        _validate_declared_property_schemas(
            properties=nested_properties,
            field_path=field_path,
        )
    if "default" in schema:
        # Validate inert metadata against the same schema; never populate an omitted setting.
        default = _validate_property_value(
            value=schema["default"], schema=schema, field_path=field_path
        )
        _validate_settings_contain_no_raw_secrets({"default": default})


def _validate_required_fields_are_declared(
    *,
    required: frozenset[str],
    properties: Mapping[str, Any],
    field_path: str,
) -> None:
    undeclared_fields = required - frozenset(properties)
    if undeclared_fields:
        raise ConnectionContractResolutionError(
            f"{field_path} schema required setting is not declared: "
            f"{_format_field_names(undeclared_fields)}"
        )


def _required_fields(schema: Mapping[str, Any], *, field_path: str) -> frozenset[str]:
    required = schema.get("required", [])
    if required is None:
        return frozenset()
    if not isinstance(required, list):
        raise ConnectionContractResolutionError(f"{field_path} schema required must be a list.")
    names: set[str] = set()
    for name in required:
        if not isinstance(name, str) or not name:
            raise ConnectionContractResolutionError(
                f"{field_path} schema required entries must be strings."
            )
        names.add(name)
    return frozenset(names)


def _validate_property_value(
    *,
    value: Any,
    schema: Mapping[str, Any],
    field_path: str,
) -> Any:
    property_type = schema.get("type")
    if property_type == "string":
        if not isinstance(value, str):
            raise ConnectionContractResolutionError(f"{field_path} must be a string.")
        if "enum" in schema and value not in schema["enum"]:
            raise ConnectionContractResolutionError(f"{field_path} must be a declared choice.")
        if len(value) < schema.get("minLength", 0) or len(value) > schema.get(
            "maxLength", len(value)
        ):
            raise ConnectionContractResolutionError(
                f"{field_path} string length is outside its declared bounds."
            )
        return value
    if property_type in ("integer", "number"):
        valid_types = {int} if property_type == "integer" else {int, float}
        if type(value) not in valid_types or type(value) is float and not math.isfinite(value):
            raise ConnectionContractResolutionError(
                f"{field_path} must be a finite {property_type}."
            )
        if (
            "minimum" in schema
            and value < schema["minimum"]
            or "maximum" in schema
            and value > schema["maximum"]
        ):
            raise ConnectionContractResolutionError(
                f"{field_path} number is outside its declared bounds."
            )
        return value
    if property_type == "boolean":
        if not isinstance(value, bool):
            raise ConnectionContractResolutionError(f"{field_path} must be a boolean.")
        return value
    if property_type == "object":
        if not isinstance(value, Mapping):
            raise ConnectionContractResolutionError(f"{field_path} must be an object.")
        return _validate_closed_object(
            value=value, schema=schema, field_path=field_path, _schema_validated=True
        )
    raise ConnectionContractResolutionError(f"{field_path} schema type is not supported.")


def _reject_unsupported_schema_keywords(
    schema: Mapping[str, Any],
    *,
    allowed_keywords: frozenset[str],
    field_path: str,
) -> None:
    unsupported_keywords = frozenset(str(keyword) for keyword in schema) - allowed_keywords
    if unsupported_keywords:
        raise ConnectionContractResolutionError(
            f"{field_path} schema has unsupported schema keyword: "
            f"{_format_field_names(unsupported_keywords)}"
        )


def _validate_settings_contain_no_raw_secrets(settings: Mapping[str, Any]) -> None:
    try:
        _validate_connection_settings_metadata_only(settings, field_path="settings")
        validate_no_raw_secret_values(settings)
        _validate_no_raw_secret_shaped_strings(settings)
    except SecretValueValidationError as exc:
        raise ConnectionContractResolutionError(
            f"settings must be a non-secret JSON object: {exc}"
        ) from exc


def _validate_connection_settings_metadata_only(value: Any, *, field_path: str) -> None:
    if isinstance(value, Mapping):
        if "secret_ref" in value:
            raise SecretValueValidationError(
                f"{field_path} must not contain secret_ref marker objects."
            )
        for key, nested_value in value.items():
            nested_path = f"{field_path}.{key}"
            if is_secret_key(str(key)):
                raise SecretValueValidationError(
                    f"secret-like setting field is not allowed: {nested_path}."
                )
            _validate_connection_settings_metadata_only(nested_value, field_path=nested_path)
        return
    if isinstance(value, list):
        for index, nested_value in enumerate(value):
            _validate_connection_settings_metadata_only(
                nested_value,
                field_path=f"{field_path}[{index}]",
            )


def _validate_no_raw_secret_shaped_strings(value: Any) -> None:
    if isinstance(value, Mapping):
        for nested_value in value.values():
            _validate_no_raw_secret_shaped_strings(nested_value)
        return
    if isinstance(value, list):
        for nested_value in value:
            _validate_no_raw_secret_shaped_strings(nested_value)
        return
    if isinstance(value, str) and _looks_like_raw_secret(value):
        raise SecretValueValidationError("settings contain a raw secret-shaped value.")


def _looks_like_raw_secret(value: str) -> bool:
    lowered = value.lower()
    return lowered.startswith(("sk-", "sk_", "xoxb-", "ghp_", "gho_", "ghu_", "ghs_", "ghr_"))


def _format_field_names(field_names: frozenset[str]) -> str:
    return ", ".join(sorted(field_names))
