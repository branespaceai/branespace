from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)


class PluginConnectionTypesManifestTests(unittest.TestCase):
    def test_source_manifest_accepts_closed_connection_type_declaration(self) -> None:
        manifest = PluginManifest.from_source_mapping(
            manifest_data(connection_types=[valid_connection_type()])
        )

        self.assertEqual(len(manifest.connection_types), 1)
        connection_type = manifest.connection_types[0]
        self.assertEqual(
            connection_type.id,
            "ai.branespace.provider.openai.connection.account",
        )
        self.assertEqual(connection_type.display_name, "OpenAI")
        self.assertEqual(connection_type.aliases, ("openai",))
        self.assertEqual(
            connection_type.settings_schema,
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"organization_id": {"type": "string"}},
                "required": [],
            },
        )
        self.assertEqual(tuple(connection_type.secret_requirements), ("api_key",))
        self.assertEqual(connection_type.secret_requirements["api_key"].kind, "api_key")
        self.assertTrue(connection_type.secret_requirements["api_key"].required)
        self.assertEqual(
            connection_type.secret_requirements["api_key"].display_name,
            "API key",
        )
        self.assertEqual(connection_type.advertised_roles, ("model.infer",))
        self.assertTrue(connection_type.default_recommended)

    def test_manifest_rejects_unknown_connection_type_fields(self) -> None:
        data = valid_connection_type()
        data["runtime_entrypoint"] = "provider.openai:create"

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "connection_types item contains unknown fields",
        ):
            PluginManifest.from_source_mapping(manifest_data(connection_types=[data]))

    def test_manifest_rejects_connection_settings_schema_that_is_not_closed_object(
        self,
    ) -> None:
        data = valid_connection_type()
        data["settings_schema"] = {"type": "object"}

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "connection_types.settings_schema must be a closed JSON object schema",
        ):
            PluginManifest.from_source_mapping(manifest_data(connection_types=[data]))

    def test_manifest_rejects_connection_settings_schema_secret_like_api_key_property(
        self,
    ) -> None:
        data = valid_connection_type()
        data["settings_schema"] = {
            "type": "object",
            "additionalProperties": False,
            "properties": {"api_key": {"type": "string"}},
            "required": [],
        }

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "connection_types.settings_schema must not declare secret-like property names",
        ):
            PluginManifest.from_source_mapping(manifest_data(connection_types=[data]))

    def test_manifest_rejects_connection_settings_schema_secret_like_token_property(
        self,
    ) -> None:
        data = valid_connection_type()
        data["settings_schema"] = {
            "type": "object",
            "additionalProperties": False,
            "properties": {"token": {"type": "string"}},
            "required": [],
        }

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "connection_types.settings_schema must not declare secret-like property names",
        ):
            PluginManifest.from_source_mapping(manifest_data(connection_types=[data]))

    def test_manifest_rejects_connection_settings_schema_nested_secret_like_property(
        self,
    ) -> None:
        data = valid_connection_type()
        data["settings_schema"] = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "auth": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"password": {"type": "string"}},
                    "required": [],
                }
            },
            "required": [],
        }

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "connection_types.settings_schema must not declare secret-like property names",
        ):
            PluginManifest.from_source_mapping(manifest_data(connection_types=[data]))

    def test_manifest_rejects_unknown_secret_requirement_fields(self) -> None:
        data = valid_connection_type()
        data["secret_requirements"]["api_key"]["secret_ref"] = "os:openai"

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "connection_types.secret_requirements item contains unknown fields",
        ):
            PluginManifest.from_source_mapping(manifest_data(connection_types=[data]))

    def test_manifest_rejects_duplicate_connection_type_ids(self) -> None:
        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "connection_types must not contain duplicate ids",
        ):
            PluginManifest.from_source_mapping(
                manifest_data(
                    connection_types=[
                        valid_connection_type(),
                        valid_connection_type(),
                    ]
                )
            )

    def test_activation_manifest_allows_empty_entrypoints_for_connection_type_contract(
        self,
    ) -> None:
        manifest = PluginManifest.from_mapping(
            manifest_data(connection_types=[valid_connection_type()])
        )

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(len(manifest.connection_types), 1)

    def test_activation_manifest_rejects_empty_entrypoints_for_mixed_contracts(
        self,
    ) -> None:
        data = manifest_data(connection_types=[valid_connection_type()])
        data["brane_types"] = ["fixture.brane"]

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "entrypoints must not be empty",
        ):
            PluginManifest.from_mapping(data)

    def test_activation_manifest_rejects_empty_entrypoints_for_connection_types_with_settings_schema(
        self,
    ) -> None:
        data = manifest_data(connection_types=[valid_connection_type()])
        data["settings_schema"] = {
            "type": "object",
            "additionalProperties": False,
            "properties": {"region": {"type": "string"}},
            "required": [],
        }

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "entrypoints must not be empty",
        ):
            PluginManifest.from_mapping(data)

    def test_activation_manifest_still_rejects_empty_entrypoints_without_connection_types(
        self,
    ) -> None:
        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "entrypoints must not be empty",
        ):
            PluginManifest.from_mapping(manifest_data())


def manifest_data(
    *,
    connection_types: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    data: dict[str, object] = {
        "id": "ai.branespace.provider.openai",
        "name": "OpenAI Provider",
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
    }
    if connection_types is not None:
        data["connection_types"] = connection_types
    return data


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
