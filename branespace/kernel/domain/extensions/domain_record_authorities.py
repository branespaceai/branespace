from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.domain_records.plugin_local_authority import (
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_DIGEST,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_ID,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_DATA_EGRESS_CLASS,
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.extensions._domain_record_validation import (
    DomainRecordValidationError,
    _json_pointer_tokens,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordTypeDeclaration,
    domain_record_declaration_digest,
)

MAX_DOMAIN_RECORD_AUTHORITY_MODES = 8

_DECLARATION_FIELDS = frozenset({"selector_setting", "default_mode", "modes"})
_MODE_BASE_FIELDS = frozenset({"id", "kind"})
_PLUGIN_LOCAL_MODE_FIELDS = _MODE_BASE_FIELDS | frozenset({"provider_id"})
_EXTERNAL_MODE_FIELDS = _MODE_BASE_FIELDS | frozenset({"provider_id", "connection_type_id"})


class DomainRecordAuthorityValidationError(ValueError):
    """Raised when a domain-record authority declaration is not closed and exact."""


class DomainRecordAuthorityKind(StrEnum):
    CORE_LOCAL = "core_local"
    PLUGIN_LOCAL_PROVIDER = "plugin_local_provider"
    EXTERNAL_PROVIDER = "external_provider"


@dataclass(frozen=True, slots=True)
class DomainRecordAuthorityModeDeclaration:
    id: str
    kind: DomainRecordAuthorityKind
    provider_id: str | None = None
    connection_type_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _identifier("domain_record_authority.modes.id", self.id))
        object.__setattr__(self, "kind", _authority_kind(self.kind))
        if self.kind is DomainRecordAuthorityKind.CORE_LOCAL:
            if self.provider_id is not None or self.connection_type_id is not None:
                raise DomainRecordAuthorityValidationError(
                    "core_local authority modes cannot declare provider or connection fields."
                )
            return
        if self.kind is DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER:
            if self.provider_id is None or self.connection_type_id is not None:
                raise DomainRecordAuthorityValidationError(
                    "plugin_local_provider authority modes require provider_id and forbid "
                    "connection_type_id."
                )
            object.__setattr__(
                self,
                "provider_id",
                _identifier("domain_record_authority.modes.provider_id", self.provider_id),
            )
            return
        if self.provider_id is None or self.connection_type_id is None:
            raise DomainRecordAuthorityValidationError(
                "external_provider authority modes require provider_id and connection_type_id."
            )
        object.__setattr__(
            self,
            "provider_id",
            _identifier("domain_record_authority.modes.provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "connection_type_id",
            _identifier(
                "domain_record_authority.modes.connection_type_id",
                self.connection_type_id,
            ),
        )


@dataclass(frozen=True, slots=True)
class DomainRecordAuthorityDeclaration:
    selector_setting: str
    default_mode: str
    modes: tuple[DomainRecordAuthorityModeDeclaration, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "selector_setting",
            _selector_pointer(self.selector_setting),
        )
        object.__setattr__(
            self,
            "default_mode",
            _identifier("domain_record_authority.default_mode", self.default_mode),
        )
        if not isinstance(self.modes, tuple) or not 1 <= len(self.modes) <= (
            MAX_DOMAIN_RECORD_AUTHORITY_MODES
        ):
            raise DomainRecordAuthorityValidationError(
                "domain_record_authority.modes must be a non-empty bounded tuple."
            )
        if not all(type(mode) is DomainRecordAuthorityModeDeclaration for mode in self.modes):
            raise DomainRecordAuthorityValidationError(
                "domain_record_authority.modes must contain authority mode declarations."
            )
        mode_ids = tuple(mode.id for mode in self.modes)
        if len(set(mode_ids)) != len(mode_ids):
            raise DomainRecordAuthorityValidationError(
                "domain_record_authority.modes ids must be unique."
            )
        local_modes = tuple(
            mode
            for mode in self.modes
            if mode.kind
            in {
                DomainRecordAuthorityKind.CORE_LOCAL,
                DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER,
            }
        )
        if len(local_modes) != 1:
            raise DomainRecordAuthorityValidationError(
                "domain_record_authority requires exactly one local authority mode."
            )
        if self.default_mode != local_modes[0].id:
            raise DomainRecordAuthorityValidationError(
                "domain_record_authority.default_mode must identify the local authority mode."
            )
        provider_ids = tuple(
            mode.provider_id
            for mode in self.modes
            if mode.kind
            in {
                DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER,
                DomainRecordAuthorityKind.EXTERNAL_PROVIDER,
            }
        )
        if len(set(provider_ids)) != len(provider_ids):
            raise DomainRecordAuthorityValidationError(
                "provider-backed domain-record authority provider ids must be unique."
            )

    @property
    def external_modes(self) -> tuple[DomainRecordAuthorityModeDeclaration, ...]:
        return tuple(
            mode for mode in self.modes if mode.kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER
        )

    @property
    def plugin_local_modes(self) -> tuple[DomainRecordAuthorityModeDeclaration, ...]:
        return tuple(
            mode
            for mode in self.modes
            if mode.kind is DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER
        )

    def mode(self, mode_id: str) -> DomainRecordAuthorityModeDeclaration | None:
        return next((mode for mode in self.modes if mode.id == mode_id), None)


def parse_domain_record_authority_declaration(
    value: Any,
    *,
    plugin_id: str,
    settings_schema: Mapping[str, Any],
    connection_types: Sequence[Any],
    domain_record_types: tuple[DomainRecordTypeDeclaration, ...],
    capabilities: Any,
    entrypoints: Mapping[str, str],
    runtime_artifacts: tuple[str, ...],
) -> DomainRecordAuthorityDeclaration | None:
    if value is None:
        return None
    mapping = _closed_mapping("domain_record_authority", value, _DECLARATION_FIELDS)
    raw_modes = mapping["modes"]
    if isinstance(raw_modes, str | bytes | bytearray) or not isinstance(raw_modes, Sequence):
        raise DomainRecordAuthorityValidationError("domain_record_authority.modes must be a list.")
    if not 1 <= len(raw_modes) <= MAX_DOMAIN_RECORD_AUTHORITY_MODES:
        raise DomainRecordAuthorityValidationError(
            f"domain_record_authority.modes must contain 1 to {MAX_DOMAIN_RECORD_AUTHORITY_MODES} items."
        )
    modes = tuple(_parse_mode(item) for item in raw_modes)
    declaration = DomainRecordAuthorityDeclaration(
        selector_setting=mapping["selector_setting"],
        default_mode=mapping["default_mode"],
        modes=modes,
    )
    if not domain_record_types:
        raise DomainRecordAuthorityValidationError(
            "domain_record_authority requires same-manifest domain_record_types."
        )
    if (declaration.external_modes or declaration.plugin_local_modes) and (
        not isinstance(entrypoints.get("python"), str) or not runtime_artifacts
    ):
        raise DomainRecordAuthorityValidationError(
            "provider-backed domain-record authority requires a Python entrypoint and runtime "
            "artifacts."
        )
    _validate_selector_schema(
        settings_schema,
        selector=declaration.selector_setting,
        mode_ids=frozenset(mode.id for mode in declaration.modes),
    )
    _validate_plugin_local_contract(
        plugin_id=plugin_id,
        declaration=declaration,
        capabilities=capabilities,
    )
    _validate_external_contract(
        plugin_id=plugin_id,
        declaration=declaration,
        connection_types=connection_types,
        capabilities=capabilities,
    )
    return declaration


def domain_record_authority_manifest_value(
    declaration: DomainRecordAuthorityDeclaration,
) -> dict[str, Any]:
    if type(declaration) is not DomainRecordAuthorityDeclaration:
        raise DomainRecordAuthorityValidationError(
            "declaration must be a DomainRecordAuthorityDeclaration."
        )
    modes: list[dict[str, Any]] = []
    for mode in declaration.modes:
        value: dict[str, Any] = {"id": mode.id, "kind": mode.kind.value}
        if mode.kind in {
            DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER,
            DomainRecordAuthorityKind.EXTERNAL_PROVIDER,
        }:
            value["provider_id"] = mode.provider_id
        if mode.kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER:
            value["connection_type_id"] = mode.connection_type_id
        modes.append(value)
    return {
        "selector_setting": declaration.selector_setting,
        "default_mode": declaration.default_mode,
        "modes": modes,
    }


def domain_record_authority_declaration_digest(
    plugin_id: str,
    declaration: DomainRecordAuthorityDeclaration,
    domain_record_types: tuple[DomainRecordTypeDeclaration, ...],
) -> str:
    plugin_id = _identifier("plugin_id", plugin_id)
    payload = {
        "protocol": "branespace.domain_record_authority_declaration_digest.v1",
        "plugin_id": plugin_id,
        "declaration": domain_record_authority_manifest_value(declaration),
        "record_declaration_set_digest": domain_record_declaration_set_digest(
            plugin_id,
            domain_record_types,
        ),
    }
    try:
        encoded = canonical_json_bytes(payload)
    except Exception as exc:
        raise DomainRecordAuthorityValidationError(
            "domain-record authority declaration digest could not be encoded."
        ) from exc
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def domain_record_declaration_set_digest(
    plugin_id: str,
    domain_record_types: tuple[DomainRecordTypeDeclaration, ...],
) -> str:
    """Digest the complete ordered same-manifest record declaration set."""

    plugin_id = _identifier("plugin_id", plugin_id)
    if not isinstance(domain_record_types, tuple) or not domain_record_types:
        raise DomainRecordAuthorityValidationError("domain_record_types must be a non-empty tuple.")
    if not all(type(item) is DomainRecordTypeDeclaration for item in domain_record_types):
        raise DomainRecordAuthorityValidationError(
            "domain_record_types must contain domain-record declarations."
        )
    declarations = tuple(sorted(domain_record_types, key=lambda item: item.record_type_id))
    payload = {
        "protocol": "branespace.domain_record_declaration_set_digest.v1",
        "plugin_id": plugin_id,
        "declarations": [
            {
                "record_type_id": item.record_type_id,
                "declaration_digest": domain_record_declaration_digest(plugin_id, item),
            }
            for item in declarations
        ],
    }
    try:
        encoded = canonical_json_bytes(payload)
    except Exception as exc:
        raise DomainRecordAuthorityValidationError(
            "domain-record declaration set digest could not be encoded."
        ) from exc
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def selected_domain_record_authority_mode_id(
    declaration: DomainRecordAuthorityDeclaration,
    settings: Mapping[str, Any] | None,
) -> str:
    if settings is None:
        return declaration.default_mode
    value: Any = settings
    try:
        for token in _json_pointer_tokens(
            declaration.selector_setting,
            field_name="domain_record_authority.selector_setting",
        ):
            if not isinstance(value, Mapping):
                raise KeyError(token)
            value = value[token]
    except (KeyError, TypeError) as exc:
        raise DomainRecordAuthorityValidationError(
            "domain-record authority selector setting is unavailable."
        ) from exc
    if type(value) is not str or declaration.mode(value) is None:
        raise DomainRecordAuthorityValidationError(
            "domain-record authority selector setting is invalid."
        )
    return value


def _parse_mode(value: Any) -> DomainRecordAuthorityModeDeclaration:
    if not isinstance(value, Mapping):
        raise DomainRecordAuthorityValidationError(
            "domain_record_authority.modes items must be objects."
        )
    raw_kind = value.get("kind")
    kind = _authority_kind(raw_kind)
    if kind is DomainRecordAuthorityKind.CORE_LOCAL:
        expected = _MODE_BASE_FIELDS
    elif kind is DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER:
        expected = _PLUGIN_LOCAL_MODE_FIELDS
    else:
        expected = _EXTERNAL_MODE_FIELDS
    mapping = _closed_mapping("domain_record_authority.modes item", value, expected)
    return DomainRecordAuthorityModeDeclaration(
        id=mapping["id"],
        kind=kind,
        provider_id=mapping.get("provider_id"),
        connection_type_id=mapping.get("connection_type_id"),
    )


def _validate_selector_schema(
    schema: Mapping[str, Any],
    *,
    selector: str,
    mode_ids: frozenset[str],
) -> None:
    node: Any = schema
    for token in _json_pointer_tokens(
        selector,
        field_name="domain_record_authority.selector_setting",
    ):
        if not isinstance(node, Mapping) or node.get("type") != "object":
            raise DomainRecordAuthorityValidationError(
                "domain_record_authority.selector_setting must resolve through object settings."
            )
        properties = node.get("properties")
        required = node.get("required")
        if (
            node.get("additionalProperties") is not False
            or not isinstance(properties, Mapping)
            or not isinstance(required, Sequence)
            or isinstance(required, str | bytes | bytearray)
            or token not in properties
            or token not in required
        ):
            raise DomainRecordAuthorityValidationError(
                "domain_record_authority.selector_setting must identify a required "
                "property in a closed settings schema."
            )
        node = properties[token]
    if (
        not isinstance(node, Mapping)
        or node.get("type") != "string"
        or "default" in node
        or not isinstance(node.get("enum"), Sequence)
        or isinstance(node.get("enum"), str | bytes | bytearray)
        or frozenset(node["enum"]) != mode_ids
        or len(tuple(node["enum"])) != len(mode_ids)
        or not all(type(item) is str for item in node["enum"])
    ):
        raise DomainRecordAuthorityValidationError(
            "domain_record_authority selector schema must be a required string enum "
            "exactly matching the declared modes and must not use a schema default."
        )


def _validate_external_contract(
    *,
    plugin_id: str,
    declaration: DomainRecordAuthorityDeclaration,
    connection_types: Sequence[Any],
    capabilities: Any,
) -> None:
    external_modes = declaration.external_modes
    if not external_modes:
        return
    connections_by_id = {
        getattr(connection_type, "id", None): connection_type
        for connection_type in connection_types
    }
    for mode in external_modes:
        connection_type = connections_by_id.get(mode.connection_type_id)
        if connection_type is None:
            raise DomainRecordAuthorityValidationError(
                "external authority connection_type_id must name a same-manifest connection type."
            )
        advertised_roles = tuple(getattr(connection_type, "advertised_roles", ()))
        if DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME not in advertised_roles:
            raise DomainRecordAuthorityValidationError(
                "external authority connection type must advertise domain.records.external_authority."
            )
        if mode.provider_id == plugin_id:
            raise DomainRecordAuthorityValidationError(
                "external authority provider_id must not collide with the plugin id."
            )
    provided = tuple(
        item
        for item in getattr(capabilities, "provides", ())
        if getattr(item, "name", None) == DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME
    )
    if len(provided) != 1:
        raise DomainRecordAuthorityValidationError(
            "external authority requires exactly one provided domain.records.external_authority capability."
        )
    capability = provided[0]
    if getattr(capability, "risk_class", None) is not (
        DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS
    ):
        raise DomainRecordAuthorityValidationError(
            "domain.records.external_authority must be provided at high risk."
        )
    references = tuple(getattr(capability, "contract_references", ()))
    matching = tuple(
        reference
        for reference in references
        if (
            getattr(reference, "steward_plugin_id", None),
            getattr(reference, "contract_id", None),
            getattr(reference, "contract_digest", None),
        )
        == (
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
        )
    )
    if len(references) != 1 or len(matching) != 1:
        raise DomainRecordAuthorityValidationError(
            "domain.records.external_authority must reference exactly the Core v1 contract."
        )
    if DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME in tuple(
        getattr(capabilities, "requires", ())
    ):
        raise DomainRecordAuthorityValidationError(
            "an external authority plugin must not require its own provider capability."
        )


def _validate_plugin_local_contract(
    *,
    plugin_id: str,
    declaration: DomainRecordAuthorityDeclaration,
    capabilities: Any,
) -> None:
    modes = declaration.plugin_local_modes
    if not modes:
        return
    if modes[0].provider_id == plugin_id:
        raise DomainRecordAuthorityValidationError(
            "plugin-local authority provider_id must not collide with the plugin id."
        )
    provided = tuple(
        item
        for item in getattr(capabilities, "provides", ())
        if getattr(item, "name", None) == DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME
    )
    if len(provided) != 1:
        raise DomainRecordAuthorityValidationError(
            "plugin-local authority requires exactly one provided "
            "domain.records.plugin_local_authority capability."
        )
    capability = provided[0]
    if getattr(capability, "risk_class", None) is not (
        DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUIRED_RISK_CLASS
    ):
        raise DomainRecordAuthorityValidationError(
            "domain.records.plugin_local_authority must be provided at high risk."
        )
    references = tuple(getattr(capability, "contract_references", ()))
    matching = tuple(
        reference
        for reference in references
        if (
            getattr(reference, "steward_plugin_id", None),
            getattr(reference, "contract_id", None),
            getattr(reference, "contract_digest", None),
        )
        == (
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_ID,
            DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_DIGEST,
        )
    )
    if len(references) != 1 or len(matching) != 1:
        raise DomainRecordAuthorityValidationError(
            "domain.records.plugin_local_authority must reference exactly the Core v1 contract."
        )
    if DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME in tuple(
        getattr(capabilities, "requires", ())
    ):
        raise DomainRecordAuthorityValidationError(
            "a plugin-local authority plugin must not require its own provider capability."
        )


def _authority_kind(value: Any) -> DomainRecordAuthorityKind:
    if isinstance(value, DomainRecordAuthorityKind):
        return value
    if type(value) is str:
        try:
            return DomainRecordAuthorityKind(value)
        except ValueError as exc:
            raise DomainRecordAuthorityValidationError(
                "domain_record_authority.modes.kind is unsupported."
            ) from exc
    raise DomainRecordAuthorityValidationError(
        "domain_record_authority.modes.kind must be a string."
    )


def _selector_pointer(value: Any) -> str:
    if type(value) is not str:
        raise DomainRecordAuthorityValidationError(
            "domain_record_authority.selector_setting must be an RFC 6901 pointer."
        )
    try:
        _json_pointer_tokens(value, field_name="domain_record_authority.selector_setting")
    except DomainRecordValidationError as exc:
        raise DomainRecordAuthorityValidationError(str(exc)) from exc
    if len(value.encode("utf-8")) > 512:
        raise DomainRecordAuthorityValidationError(
            "domain_record_authority.selector_setting exceeds the byte limit."
        )
    return value


def _identifier(field_name: str, value: Any) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise DomainRecordAuthorityValidationError(
            f"{field_name} must be a lowercase dotted identifier."
        )
    import re

    if re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*", value) is None:
        raise DomainRecordAuthorityValidationError(
            f"{field_name} must be a lowercase dotted identifier."
        )
    if len(value.encode("utf-8")) > 255:
        raise DomainRecordAuthorityValidationError(f"{field_name} exceeds the byte limit.")
    return value


def _closed_mapping(
    field_name: str,
    value: Any,
    expected: frozenset[str],
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or frozenset(value) != expected:
        raise DomainRecordAuthorityValidationError(f"{field_name} fields are invalid.")
    return value


__all__ = (
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_DIGEST",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_ID",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_DATA_EGRESS_CLASS",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUIRED_RISK_CLASS",
    "DomainRecordAuthorityDeclaration",
    "DomainRecordAuthorityKind",
    "DomainRecordAuthorityModeDeclaration",
    "DomainRecordAuthorityValidationError",
    "domain_record_authority_declaration_digest",
    "domain_record_declaration_set_digest",
    "domain_record_authority_manifest_value",
    "parse_domain_record_authority_declaration",
    "selected_domain_record_authority_mode_id",
)
