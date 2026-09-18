from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.substrate.json_values import (
    freeze_json_like,
    to_json_compatible,
)


@dataclass(frozen=True)
class DeclaredPluginMetadataFacetSchema:
    plugin_id: str
    name: str
    schema_id: str
    subject_type: str
    schema: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "plugin_id", require_non_empty("plugin_id", self.plugin_id))
        object.__setattr__(self, "name", require_non_empty("name", self.name))
        object.__setattr__(self, "schema_id", require_non_empty("schema_id", self.schema_id))
        object.__setattr__(
            self,
            "subject_type",
            require_non_empty("subject_type", self.subject_type),
        )
        compatible_schema = to_json_compatible(self.schema)
        if not isinstance(compatible_schema, Mapping):
            raise DeclaredPluginMetadataFacetSchemaCatalogError(
                "metadata facet schema must be a JSON object."
            )
        object.__setattr__(self, "schema", freeze_json_like(compatible_schema))


class DeclaredPluginMetadataFacetSchemaCatalogError(ValueError):
    """Raised when declared metadata facet schema catalog data is invalid."""


class DeclaredPluginMetadataFacetSchemaCatalog:
    def __init__(
        self,
        schemas: Iterable[DeclaredPluginMetadataFacetSchema] = (),
    ) -> None:
        self._schemas = tuple(
            sorted(
                schemas,
                key=lambda schema: (
                    schema.subject_type,
                    schema.name,
                    schema.schema_id,
                    schema.plugin_id,
                ),
            )
        )

    @classmethod
    def from_manifests(
        cls,
        manifests: Iterable[PluginManifest],
    ) -> DeclaredPluginMetadataFacetSchemaCatalog:
        return cls(
            DeclaredPluginMetadataFacetSchema(
                plugin_id=manifest.id,
                name=schema.name,
                schema_id=schema.schema_id,
                subject_type=schema.subject_type,
                schema=schema.schema,
            )
            for manifest in manifests
            for schema in manifest.metadata_facet_schemas
        )

    def schemas(self) -> tuple[DeclaredPluginMetadataFacetSchema, ...]:
        return self._schemas

    def count(self) -> int:
        return len(self._schemas)


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise DeclaredPluginMetadataFacetSchemaCatalogError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise DeclaredPluginMetadataFacetSchemaCatalogError(
            f"{field_name} must not be empty or padded."
        )
    return value
