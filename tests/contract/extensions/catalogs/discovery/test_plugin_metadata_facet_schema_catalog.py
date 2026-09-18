from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.metadata_facet_schema_catalog import (
    DeclaredPluginMetadataFacetSchemaCatalog,
)


class DeclaredPluginMetadataFacetSchemaCatalogTests(unittest.TestCase):
    def test_catalog_lists_declared_metadata_facet_schemas_without_activation(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture.models",
            metadata_facet_schemas=(valid_metadata_facet_schema(),),
        )

        catalog = DeclaredPluginMetadataFacetSchemaCatalog.from_manifests([manifest])

        self.assertEqual(catalog.count(), 1)
        self.assertEqual(
            [
                (
                    schema.plugin_id,
                    schema.name,
                    schema.schema_id,
                    schema.subject_type,
                    schema.schema,
                )
                for schema in catalog.schemas()
            ],
            [
                (
                    "ai.branespace.fixture.models",
                    "model.infer.provider_metadata",
                    "model.infer.provider_metadata.v1",
                    "provider",
                    {
                        "type": "object",
                        "additionalProperties": False,
                    },
                ),
            ],
        )

    def test_catalog_ignores_manifests_without_metadata_facet_schemas(self) -> None:
        manifest = plugin_manifest("ai.branespace.fixture.empty")

        catalog = DeclaredPluginMetadataFacetSchemaCatalog.from_manifests([manifest])

        self.assertEqual(catalog.count(), 0)
        self.assertEqual(catalog.schemas(), ())

    def test_catalog_sorts_schemas_deterministically(self) -> None:
        first = plugin_manifest(
            "ai.branespace.fixture.beta",
            metadata_facet_schemas=(
                valid_metadata_facet_schema(
                    name="fixture.beta.provider_metadata",
                    schema_id="fixture.beta.provider_metadata.v1",
                ),
            ),
        )
        second = plugin_manifest(
            "ai.branespace.fixture.alpha",
            metadata_facet_schemas=(
                valid_metadata_facet_schema(
                    name="fixture.alpha.provider_metadata",
                    schema_id="fixture.alpha.provider_metadata.v1",
                ),
            ),
        )

        catalog = DeclaredPluginMetadataFacetSchemaCatalog.from_manifests([first, second])

        self.assertEqual(
            [
                (schema.subject_type, schema.name, schema.schema_id, schema.plugin_id)
                for schema in catalog.schemas()
            ],
            [
                (
                    "provider",
                    "fixture.alpha.provider_metadata",
                    "fixture.alpha.provider_metadata.v1",
                    "ai.branespace.fixture.alpha",
                ),
                (
                    "provider",
                    "fixture.beta.provider_metadata",
                    "fixture.beta.provider_metadata.v1",
                    "ai.branespace.fixture.beta",
                ),
            ],
        )


def plugin_manifest(
    plugin_id: str,
    *,
    metadata_facet_schemas: tuple[dict[str, object], ...] = (),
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
            "settings_schema": {},
            "metadata_facet_schemas": list(metadata_facet_schemas),
        }
    )


def valid_metadata_facet_schema(
    *,
    name: str = "model.infer.provider_metadata",
    schema_id: str = "model.infer.provider_metadata.v1",
) -> dict[str, object]:
    return {
        "name": name,
        "schema_id": schema_id,
        "subject_type": "provider",
        "schema": {
            "type": "object",
            "additionalProperties": False,
        },
    }


if __name__ == "__main__":
    unittest.main()
