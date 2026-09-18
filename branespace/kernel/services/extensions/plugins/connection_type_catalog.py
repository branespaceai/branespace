from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.extensions.plugins import (
    PluginConnectionType,
    PluginManifest,
)
from branespace.kernel.domain.substrate.json_values import (
    freeze_json_like,
    to_json_compatible,
)


@dataclass(frozen=True)
class DeclaredPluginConnectionType:
    plugin_id: str
    connection_type_id: str
    display_name: str
    aliases: tuple[str, ...]
    settings_schema: Mapping[str, Any]
    secret_requirements: Mapping[str, Mapping[str, Any]]
    advertised_roles: tuple[str, ...]
    default_recommended: bool
    digest: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "plugin_id", require_non_empty("plugin_id", self.plugin_id))
        object.__setattr__(
            self,
            "connection_type_id",
            require_non_empty("connection_type_id", self.connection_type_id),
        )
        object.__setattr__(
            self,
            "display_name",
            require_non_empty("display_name", self.display_name),
        )
        object.__setattr__(self, "aliases", tuple(self.aliases))
        object.__setattr__(
            self,
            "settings_schema",
            freeze_json_object(self.settings_schema),
        )
        object.__setattr__(
            self,
            "secret_requirements",
            freeze_json_object(self.secret_requirements),
        )
        object.__setattr__(self, "advertised_roles", tuple(self.advertised_roles))
        object.__setattr__(self, "digest", require_non_empty("digest", self.digest))


class DeclaredPluginConnectionTypeCatalogError(ValueError):
    """Raised when declared connection type catalog data is invalid."""


class DeclaredPluginConnectionTypeCatalog:
    def __init__(
        self,
        connection_types: Iterable[DeclaredPluginConnectionType] = (),
    ) -> None:
        self._connection_types = tuple(
            sorted(
                connection_types,
                key=lambda connection_type: (
                    connection_type.connection_type_id,
                    connection_type.plugin_id,
                ),
            )
        )

    @classmethod
    def from_manifests(
        cls,
        manifests: Iterable[PluginManifest],
    ) -> DeclaredPluginConnectionTypeCatalog:
        return cls(
            declared_connection_type_from_manifest(manifest, connection_type)
            for manifest in manifests
            for connection_type in manifest.connection_types
        )

    def connection_types(self) -> tuple[DeclaredPluginConnectionType, ...]:
        return self._connection_types

    def count(self) -> int:
        return len(self._connection_types)


def declared_connection_type_from_manifest(
    manifest: PluginManifest,
    connection_type: PluginConnectionType,
) -> DeclaredPluginConnectionType:
    payload = connection_type_contract_payload(connection_type)
    return DeclaredPluginConnectionType(
        plugin_id=manifest.id,
        connection_type_id=connection_type.id,
        display_name=connection_type.display_name,
        aliases=connection_type.aliases,
        settings_schema=payload["settings_schema"],
        secret_requirements=payload["secret_requirements"],
        advertised_roles=connection_type.advertised_roles,
        default_recommended=connection_type.default_recommended,
        digest=connection_type_digest(connection_type),
    )


def connection_type_digest(connection_type: PluginConnectionType) -> str:
    payload = json.dumps(
        connection_type_contract_payload(connection_type),
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def connection_type_contract_payload(connection_type: PluginConnectionType) -> Mapping[str, Any]:
    return {
        "id": connection_type.id,
        "display_name": connection_type.display_name,
        "aliases": list(connection_type.aliases),
        "settings_schema": to_json_compatible(connection_type.settings_schema),
        "secret_requirements": {
            name: {
                "kind": requirement.kind,
                "required": requirement.required,
                "display_name": requirement.display_name,
            }
            for name, requirement in connection_type.secret_requirements.items()
        },
        "advertised_roles": list(connection_type.advertised_roles),
        "default_recommended": connection_type.default_recommended,
    }


def freeze_json_object(value: Mapping[str, Any]) -> Mapping[str, Any]:
    compatible_value = to_json_compatible(value)
    if not isinstance(compatible_value, Mapping):
        raise DeclaredPluginConnectionTypeCatalogError("value must be a JSON object.")
    return freeze_json_like(compatible_value)


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise DeclaredPluginConnectionTypeCatalogError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise DeclaredPluginConnectionTypeCatalogError(f"{field_name} must not be empty or padded.")
    return value
