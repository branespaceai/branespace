from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.settings_schema_catalog import (
    DeclaredPluginSettingsSchemaCatalog,
)


class DeclaredPluginSettingsSchemaCatalogTests(unittest.TestCase):
    def test_catalog_lists_non_empty_settings_schemas_without_activation(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture.settings",
            settings_schema={
                "type": "object",
                "properties": {
                    "theme": {"type": "string"},
                },
            },
        )

        catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests([manifest])

        self.assertEqual(catalog.count(), 1)
        self.assertEqual(
            [(schema.plugin_id, schema.schema) for schema in catalog.schemas()],
            [
                (
                    "ai.branespace.fixture.settings",
                    {
                        "type": "object",
                        "properties": {
                            "theme": {"type": "string"},
                        },
                    },
                ),
            ],
        )

    def test_catalog_ignores_empty_settings_schemas(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture.empty.settings",
            settings_schema={},
        )

        catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests([manifest])

        self.assertEqual(catalog.count(), 0)
        self.assertEqual(catalog.schemas(), ())

    def test_catalog_sorts_schemas_by_plugin_id(self) -> None:
        first = plugin_manifest(
            "ai.branespace.fixture.alpha",
            settings_schema={"type": "object"},
        )
        second = plugin_manifest(
            "ai.branespace.fixture.beta",
            settings_schema={"type": "object"},
        )

        catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests([second, first])

        self.assertEqual(
            [schema.plugin_id for schema in catalog.schemas()],
            [
                "ai.branespace.fixture.alpha",
                "ai.branespace.fixture.beta",
            ],
        )


def plugin_manifest(
    plugin_id: str,
    *,
    settings_schema: dict[str, object],
) -> PluginManifest:
    return PluginManifest.from_source_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {},
            "capabilities": {
                "provides": [],
                "requires": [],
            },
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": settings_schema,
        }
    )


if __name__ == "__main__":
    unittest.main()
