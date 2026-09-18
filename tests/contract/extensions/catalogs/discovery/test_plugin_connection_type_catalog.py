from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    DeclaredPluginConnectionTypeCatalog,
    connection_type_digest,
)


class DeclaredPluginConnectionTypeCatalogTests(unittest.TestCase):
    def test_catalog_lists_declared_connection_types_without_activation(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.provider.openai",
            connection_types=(valid_connection_type(),),
        )

        catalog = DeclaredPluginConnectionTypeCatalog.from_manifests([manifest])

        self.assertEqual(catalog.count(), 1)
        connection_type = catalog.connection_types()[0]
        self.assertEqual(connection_type.plugin_id, "ai.branespace.provider.openai")
        self.assertEqual(
            connection_type.connection_type_id,
            "ai.branespace.provider.openai.connection.account",
        )
        self.assertEqual(connection_type.display_name, "OpenAI")
        self.assertEqual(connection_type.aliases, ("openai",))
        self.assertEqual(connection_type.secret_requirements["api_key"]["kind"], "api_key")
        self.assertEqual(connection_type.advertised_roles, ("model.infer",))
        self.assertTrue(connection_type.default_recommended)
        self.assertTrue(connection_type.digest.startswith("sha256:"))

    def test_catalog_ignores_manifests_without_connection_types(self) -> None:
        catalog = DeclaredPluginConnectionTypeCatalog.from_manifests(
            [plugin_manifest("ai.branespace.fixture.empty")]
        )

        self.assertEqual(catalog.count(), 0)
        self.assertEqual(catalog.connection_types(), ())

    def test_catalog_sorts_connection_types_deterministically(self) -> None:
        first = plugin_manifest(
            "ai.branespace.provider.openai",
            connection_types=(valid_connection_type(),),
        )
        second = plugin_manifest(
            "ai.branespace.provider.anthropic",
            connection_types=(
                {
                    **valid_connection_type(),
                    "id": "ai.branespace.provider.anthropic.connection.account",
                    "display_name": "Anthropic",
                    "aliases": ["anthropic"],
                },
            ),
        )

        catalog = DeclaredPluginConnectionTypeCatalog.from_manifests([first, second])

        self.assertEqual(
            [(item.connection_type_id, item.plugin_id) for item in catalog.connection_types()],
            [
                (
                    "ai.branespace.provider.anthropic.connection.account",
                    "ai.branespace.provider.anthropic",
                ),
                (
                    "ai.branespace.provider.openai.connection.account",
                    "ai.branespace.provider.openai",
                ),
            ],
        )

    def test_connection_type_digest_changes_when_declaration_changes(self) -> None:
        original = PluginManifest.from_source_mapping(
            manifest_data(
                "ai.branespace.provider.openai",
                connection_types=[valid_connection_type()],
            )
        ).connection_types[0]
        equivalent = PluginManifest.from_source_mapping(
            manifest_data(
                "ai.branespace.provider.openai",
                connection_types=[
                    {
                        "default_recommended": True,
                        "advertised_roles": ["model.infer"],
                        "secret_requirements": {
                            "api_key": {
                                "display_name": "API key",
                                "required": True,
                                "kind": "api_key",
                            }
                        },
                        "settings_schema": {
                            "required": [],
                            "properties": {"organization_id": {"type": "string"}},
                            "additionalProperties": False,
                            "type": "object",
                        },
                        "aliases": ["openai"],
                        "display_name": "OpenAI",
                        "id": "ai.branespace.provider.openai.connection.account",
                    }
                ],
            )
        ).connection_types[0]
        changed = PluginManifest.from_source_mapping(
            manifest_data(
                "ai.branespace.provider.openai",
                connection_types=[
                    {
                        **valid_connection_type(),
                        "advertised_roles": ["model.infer", "model.embed"],
                    }
                ],
            )
        ).connection_types[0]

        self.assertEqual(connection_type_digest(original), connection_type_digest(equivalent))
        self.assertNotEqual(connection_type_digest(original), connection_type_digest(changed))


def plugin_manifest(
    plugin_id: str,
    *,
    connection_types: tuple[dict[str, object], ...] = (),
) -> PluginManifest:
    return PluginManifest.from_source_mapping(
        manifest_data(plugin_id, connection_types=list(connection_types))
    )


def manifest_data(
    plugin_id: str,
    *,
    connection_types: list[dict[str, object]],
) -> dict[str, object]:
    return {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "connection_types": connection_types,
    }


def valid_connection_type() -> dict[str, object]:
    return {
        "id": "ai.branespace.provider.openai.connection.account",
        "display_name": "OpenAI",
        "aliases": ["openai"],
        "settings_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"organization_id": {"type": "string"}},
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
