from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.metadata_facet_schema_catalog import (
    DeclaredPluginMetadataFacetSchemaCatalog,
)
from tests.support.extensions.plugin_activation import feature_manifest_data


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


def plugin_manifest(
    plugin_id: str,
    *,
    metadata_facet_schemas: tuple[dict[str, object], ...] = (),
) -> PluginManifest:
    data = feature_manifest_data(plugin_id)
    data["metadata_facet_schemas"] = list(metadata_facet_schemas)
    return PluginManifest.from_source_mapping(data)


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
