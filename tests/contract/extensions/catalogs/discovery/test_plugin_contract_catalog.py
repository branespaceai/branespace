from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.extensions.plugins.contract_catalog import (
    DeclaredPluginContractCatalog,
    PluginContractKind,
)


class DeclaredPluginContractCatalogTests(unittest.TestCase):
    def test_catalog_lists_declared_plugin_contracts_without_activation(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture.contracts",
            brane_types=("core.conversation",),
            relation_types=("core.references",),
            event_types=("core.message.created",),
            projections=("core.conversation.list",),
            streams=("core.tokens",),
        )

        catalog = DeclaredPluginContractCatalog.from_manifests([manifest])

        self.assertEqual(
            [
                (declaration.kind, declaration.contract_name, declaration.plugin_id)
                for declaration in catalog.declarations()
            ],
            [
                (
                    PluginContractKind.BRANE_TYPE,
                    "core.conversation",
                    "ai.branespace.fixture.contracts",
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    "core.references",
                    "ai.branespace.fixture.contracts",
                ),
                (
                    PluginContractKind.EVENT_TYPE,
                    "core.message.created",
                    "ai.branespace.fixture.contracts",
                ),
                (
                    PluginContractKind.PROJECTION,
                    "core.conversation.list",
                    "ai.branespace.fixture.contracts",
                ),
                (
                    PluginContractKind.STREAM,
                    "core.tokens",
                    "ai.branespace.fixture.contracts",
                ),
            ],
        )
        self.assertEqual(catalog.count_for_kind(PluginContractKind.BRANE_TYPE), 1)
        self.assertEqual(catalog.count_for_kind(PluginContractKind.RELATION_TYPE), 1)
        self.assertEqual(catalog.count_for_kind(PluginContractKind.EVENT_TYPE), 1)
        self.assertEqual(catalog.count_for_kind(PluginContractKind.PROJECTION), 1)
        self.assertEqual(catalog.count_for_kind(PluginContractKind.STREAM), 1)

    def test_catalog_keeps_settings_schemas_out_of_named_contracts(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture.settings",
            settings_schema={
                "type": "object",
                "properties": {
                    "theme": {"type": "string"},
                },
            },
        )

        catalog = DeclaredPluginContractCatalog.from_manifests([manifest])

        self.assertEqual(catalog.declarations(), ())
        for kind in PluginContractKind:
            with self.subTest(kind=kind):
                self.assertEqual(catalog.count_for_kind(kind), 0)

    def test_catalog_keeps_metadata_facet_schemas_out_of_named_contracts(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture.metadata",
            metadata_facet_schemas=(
                {
                    "name": "model.infer.provider_metadata",
                    "schema_id": "model.infer.provider_metadata.v1",
                    "subject_type": "provider",
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                    },
                },
            ),
        )

        catalog = DeclaredPluginContractCatalog.from_manifests([manifest])

        self.assertEqual(catalog.declarations(), ())
        for kind in PluginContractKind:
            with self.subTest(kind=kind):
                self.assertEqual(catalog.count_for_kind(kind), 0)

    def test_catalog_keeps_connection_types_out_of_named_contracts(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.provider.openai",
            connection_types=(valid_connection_type(),),
        )

        catalog = DeclaredPluginContractCatalog.from_manifests([manifest])

        self.assertEqual(catalog.declarations(), ())
        for kind in PluginContractKind:
            with self.subTest(kind=kind):
                self.assertEqual(catalog.count_for_kind(kind), 0)

    def test_catalog_allows_multiple_plugins_to_declare_same_contract_name(self) -> None:
        first = plugin_manifest(
            "ai.branespace.fixture.first",
            event_types=("core.message.created",),
        )
        second = plugin_manifest(
            "ai.branespace.fixture.second",
            event_types=("core.message.created",),
        )

        catalog = DeclaredPluginContractCatalog.from_manifests([second, first])

        self.assertEqual(
            [
                (declaration.contract_name, declaration.plugin_id)
                for declaration in catalog.declarations_for_kind(PluginContractKind.EVENT_TYPE)
            ],
            [
                ("core.message.created", "ai.branespace.fixture.first"),
                ("core.message.created", "ai.branespace.fixture.second"),
            ],
        )


def plugin_manifest(
    plugin_id: str,
    *,
    brane_types: tuple[str, ...] = (),
    relation_types: tuple[str, ...] = (),
    event_types: tuple[str, ...] = (),
    projections: tuple[str, ...] = (),
    streams: tuple[str, ...] = (),
    settings_schema: dict[str, object] | None = None,
    metadata_facet_schemas: tuple[dict[str, object], ...] = (),
    connection_types: tuple[dict[str, object], ...] = (),
) -> PluginManifest:
    return PluginManifest.from_source_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {},
            "capabilities": {
                "provides": [
                    {
                        "name": "fixture.noop",
                        "risk_class": RiskClass.LOW.value,
                    }
                ],
                "requires": [],
            },
            "brane_types": list(brane_types),
            "relation_types": list(relation_types),
            "event_types": list(event_types),
            "projections": list(projections),
            "streams": list(streams),
            "migrations": [],
            "settings_schema": settings_schema if settings_schema is not None else {},
            "metadata_facet_schemas": list(metadata_facet_schemas),
            "connection_types": list(connection_types),
        }
    )


def valid_connection_type() -> dict[str, object]:
    return {
        "id": "ai.branespace.provider.openai.connection.account",
        "display_name": "OpenAI",
        "aliases": ["openai"],
        "settings_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {},
            "required": [],
        },
        "secret_requirements": {
            "api_key": {
                "kind": "api_key",
                "required": True,
                "display_name": "API key",
            }
        },
        "advertised_roles": ["model.infer"],
        "default_recommended": True,
    }


if __name__ == "__main__":
    unittest.main()
