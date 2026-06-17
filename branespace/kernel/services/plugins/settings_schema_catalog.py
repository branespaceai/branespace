from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.domain.plugins import PluginManifest


@dataclass(frozen=True)
class DeclaredPluginSettingsSchema:
    plugin_id: str
    schema: Mapping[str, Any]

    def __post_init__(self) -> None:
        if (
            not isinstance(self.plugin_id, str)
            or self.plugin_id != self.plugin_id.strip()
            or not self.plugin_id
        ):
            raise DeclaredPluginSettingsSchemaCatalogError("plugin_id must not be empty or padded.")
        compatible_schema = to_json_compatible(self.schema)
        if not isinstance(compatible_schema, Mapping):
            raise DeclaredPluginSettingsSchemaCatalogError("settings schema must be a JSON object.")
        object.__setattr__(self, "schema", freeze_json_like(compatible_schema))


class DeclaredPluginSettingsSchemaCatalogError(ValueError):
    """Raised when declared plugin settings schema catalog data is invalid."""


class DeclaredPluginSettingsSchemaCatalog:
    def __init__(
        self,
        schemas: Iterable[DeclaredPluginSettingsSchema] = (),
    ) -> None:
        self._schemas = tuple(sorted(schemas, key=lambda schema: schema.plugin_id))

    @classmethod
    def from_manifests(
        cls,
        manifests: Iterable[PluginManifest],
    ) -> DeclaredPluginSettingsSchemaCatalog:
        return cls(
            DeclaredPluginSettingsSchema(
                plugin_id=manifest.id,
                schema=manifest.settings_schema,
            )
            for manifest in manifests
            if manifest.settings_schema
        )

    def schemas(self) -> tuple[DeclaredPluginSettingsSchema, ...]:
        return self._schemas

    def count(self) -> int:
        return len(self._schemas)
