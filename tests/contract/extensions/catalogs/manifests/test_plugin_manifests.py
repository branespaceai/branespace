from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.plugins.manifest_io import load_plugin_manifest
from branespace.kernel.domain.extensions.plugins import (
    ManifestValidationPhase,
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.services.extensions.plugins.manifest_loader import validate_plugin_manifest


class PluginManifestTests(unittest.TestCase):
    def test_valid_manifest_mapping_is_normalized(self) -> None:
        manifest = PluginManifest.from_mapping(valid_manifest_data())

        self.assertEqual(manifest.id, "core.chat")
        self.assertEqual(manifest.name, "Core Chat")
        self.assertEqual(manifest.version, "0.1.0")
        self.assertEqual(manifest.type, "feature")
        self.assertEqual(manifest.entrypoints, {"python": "core_chat.plugin:Plugin"})
        self.assertEqual(manifest.capabilities.provides[0].name, "conversation.create")
        self.assertEqual(manifest.capabilities.provides[0].risk_class.value, "low")
        self.assertEqual(manifest.capabilities.requires, ("model.infer", "memory.retrieve"))
        self.assertEqual(manifest.brane_types, ("core.conversation", "core.message"))
        self.assertEqual(manifest.relation_types, ("branches_from", "derived_from"))
        self.assertEqual(manifest.event_types, ("conversation.message.created",))
        self.assertEqual(manifest.projections, ("conversation.list",))
        self.assertEqual(manifest.streams, ("conversation.tokens",))
        self.assertEqual(manifest.migrations, ("migrations/0001_core_chat.sql",))
        self.assertEqual(manifest.settings_schema, {"type": "object"})

    def test_source_manifest_validation_allows_empty_entrypoints(self) -> None:
        data = valid_manifest_data()
        data["id"] = "ai.branespace.core.settings"
        data["entrypoints"] = {}
        data["capabilities"] = {"provides": [], "requires": []}

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(manifest.id, "ai.branespace.core.settings")
        self.assertEqual(manifest.entrypoints, {})

    def test_kernel_validator_applies_phase_to_already_loaded_mapping(self) -> None:
        data = valid_manifest_data()
        data["id"] = "ai.branespace.core.settings"
        data["entrypoints"] = {}
        data["capabilities"] = {"provides": [], "requires": []}

        manifest = validate_plugin_manifest(
            data,
            phase=ManifestValidationPhase.SOURCE,
        )

        self.assertEqual(manifest.id, "ai.branespace.core.settings")
        self.assertEqual(manifest.entrypoints, {})
        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "entrypoints must not be empty",
        ):
            validate_plugin_manifest(
                data,
                phase=ManifestValidationPhase.ACTIVATION,
            )

    def test_manifest_accepts_metadata_facet_schema_declarations(self) -> None:
        data = valid_manifest_data()
        data["metadata_facet_schemas"] = [valid_metadata_facet_schema()]

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(len(manifest.metadata_facet_schemas), 1)
        schema = manifest.metadata_facet_schemas[0]
        self.assertEqual(schema.name, "model.infer.provider_metadata")
        self.assertEqual(schema.schema_id, "model.infer.provider_metadata.v1")
        self.assertEqual(schema.subject_type, "provider")
        self.assertEqual(
            schema.schema,
            {
                "type": "object",
                "additionalProperties": False,
                "description": "Fixture provider metadata facet schema.",
            },
        )
        with self.assertRaises(TypeError):
            schema.schema["type"] = "array"

    def test_manifest_accepts_metadata_facet_schema_sequence_declarations(self) -> None:
        data = valid_manifest_data()
        data["metadata_facet_schemas"] = (valid_metadata_facet_schema(),)

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(len(manifest.metadata_facet_schemas), 1)

    def test_manifest_allows_missing_metadata_facet_schemas(self) -> None:
        data = valid_manifest_data()

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(manifest.metadata_facet_schemas, ())

    def test_activation_manifest_validation_still_requires_entrypoints(self) -> None:
        data = valid_manifest_data()
        data["entrypoints"] = {}

        with self.assertRaises(PluginManifestValidationError):
            PluginManifest.from_mapping(data)

    def test_activation_manifest_allows_empty_entrypoints_for_capability_requirements_only(
        self,
    ) -> None:
        data = valid_manifest_data()
        data["id"] = "ai.branespace.fixture.requirement_only"
        data["entrypoints"] = {}
        data["capabilities"] = {"provides": [], "requires": ["model.infer"]}
        data["brane_types"] = []
        data["relation_types"] = []
        data["event_types"] = []
        data["projections"] = []
        data["streams"] = []
        data["migrations"] = []
        data["settings_schema"] = {}

        manifest = PluginManifest.from_mapping(data)

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ("model.infer",))

    def test_type_is_non_authoritative_metadata(self) -> None:
        data = valid_manifest_data()
        data["type"] = "feature"

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(manifest.type, "feature")
        self.assertEqual(manifest.capabilities.provides[0].name, "conversation.create")

    def test_manifest_mapping_fields_are_immutable(self) -> None:
        manifest = PluginManifest.from_mapping(valid_manifest_data())

        with self.assertRaises(TypeError):
            manifest.entrypoints["python"] = "changed.module:Plugin"
        with self.assertRaises(TypeError):
            manifest.settings_schema["type"] = "array"

    def test_manifest_requires_all_milestone_zero_fields(self) -> None:
        required_fields = (
            "id",
            "name",
            "version",
            "type",
            "entrypoints",
            "capabilities",
            "brane_types",
            "relation_types",
            "event_types",
            "projections",
            "streams",
            "migrations",
            "settings_schema",
        )

        for field_name in required_fields:
            data = valid_manifest_data()
            data.pop(field_name)

            with (
                self.subTest(field_name=field_name),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_mapping(data)

    def test_manifest_rejects_unknown_top_level_fields(self) -> None:
        data = valid_manifest_data()
        data["depends_on"] = ["core.memory"]

        with self.assertRaises(PluginManifestValidationError):
            PluginManifest.from_mapping(data)

    def test_source_manifest_rejects_extension_contracts_until_separately_designed(
        self,
    ) -> None:
        data = valid_manifest_data()
        data["extension_contracts"] = []

        with (
            self.assertRaisesRegex(
                PluginManifestValidationError,
                "plugin manifest contains unknown fields: extension_contracts.",
            ),
        ):
            PluginManifest.from_source_mapping(data)

    def test_manifest_rejects_top_level_permissions_field(self) -> None:
        data = valid_manifest_data()
        data["permissions"] = ["model.infer"]

        with self.assertRaises(PluginManifestValidationError):
            PluginManifest.from_mapping(data)

    def test_manifest_rejects_capabilities_that_are_not_contract_sections(self) -> None:
        data = valid_manifest_data()
        data["capabilities"] = ["conversation.create"]

        with self.assertRaises(PluginManifestValidationError):
            PluginManifest.from_mapping(data)

    def test_manifest_rejects_invalid_identifiers(self) -> None:
        invalid_values = {
            "id": "Core Chat",
            "version": "0.1",
            "type": "model provider",
            "brane_types": ["Core.Message"],
            "capabilities": {
                "provides": [{"name": "conversation create", "risk_class": "low"}],
                "requires": [],
            },
        }

        for field_name, value in invalid_values.items():
            data = valid_manifest_data()
            data[field_name] = value

            with (
                self.subTest(field_name=field_name),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_mapping(data)

    def test_manifest_rejects_duplicate_contract_identifiers(self) -> None:
        duplicate_fields = {
            "capabilities": {
                "provides": [
                    {"name": "conversation.create", "risk_class": "low"},
                    {"name": "conversation.create", "risk_class": "medium"},
                ]
            },
            "brane_types": ["core.message", "core.message"],
            "relation_types": ["derived_from", "derived_from"],
            "event_types": ["conversation.message.created", "conversation.message.created"],
            "projections": ["conversation.list", "conversation.list"],
            "streams": ["conversation.tokens", "conversation.tokens"],
        }

        for field_name, value in duplicate_fields.items():
            data = valid_manifest_data()
            if field_name == "capabilities":
                data["capabilities"] = {
                    **data["capabilities"],
                    **value,
                }
            else:
                data[field_name] = value

            with (
                self.subTest(field_name=field_name),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_mapping(data)

    def test_manifest_rejects_invalid_metadata_facet_schemas(self) -> None:
        invalid_values = (
            "model.infer.provider_metadata",
            [{"name": "model.infer.provider_metadata"}],
            [
                {
                    **valid_metadata_facet_schema(),
                    "name": "Model.Infer.ProviderMetadata",
                }
            ],
            [
                {
                    **valid_metadata_facet_schema(),
                    "schema_id": "model.infer.provider_metadata.v1 ",
                }
            ],
            [
                {
                    **valid_metadata_facet_schema(),
                    "subject_type": "brane",
                }
            ],
            [
                {
                    **valid_metadata_facet_schema(),
                    "schema": [],
                }
            ],
            [
                {
                    **valid_metadata_facet_schema(),
                    "extra": "not allowed",
                }
            ],
            [
                valid_metadata_facet_schema(),
                valid_metadata_facet_schema(schema_id="model.infer.provider_metadata.v2"),
            ],
            [
                valid_metadata_facet_schema(),
                valid_metadata_facet_schema(name="model.infer.provider_metadata.alt"),
            ],
        )

        for value in invalid_values:
            data = valid_manifest_data()
            data["metadata_facet_schemas"] = value

            with (
                self.subTest(value=value),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_source_mapping(data)

    def test_manifest_rejects_provided_capabilities_without_risk_class(self) -> None:
        data = valid_manifest_data()
        data["capabilities"] = {
            "provides": [{"name": "conversation.create"}],
            "requires": [],
        }

        with self.assertRaises(PluginManifestValidationError):
            PluginManifest.from_mapping(data)

    def test_manifest_rejects_unknown_capability_risk_class(self) -> None:
        data = valid_manifest_data()
        data["capabilities"] = {
            "provides": [{"name": "conversation.create", "risk_class": "financial"}],
            "requires": [],
        }

        with self.assertRaises(PluginManifestValidationError):
            PluginManifest.from_mapping(data)

    def test_manifest_rejects_unsafe_migration_paths(self) -> None:
        for migration_path in (
            "/tmp/plugin.sql",
            "../migrations/0001.sql",
            "migrations/../0001.sql",
            "migrations/0001_core_chat.txt",
        ):
            data = valid_manifest_data()
            data["migrations"] = [migration_path]

            with (
                self.subTest(migration_path=migration_path),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_mapping(data)

    def test_app_loader_reads_json_manifest_without_importing_entrypoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest_path = Path(tmpdir) / "plugin.json"
            manifest_path.write_text(json.dumps(valid_manifest_data()), encoding="utf-8")

            manifest = load_plugin_manifest(manifest_path)

        self.assertEqual(manifest.id, "core.chat")
        self.assertEqual(manifest.entrypoints["python"], "core_chat.plugin:Plugin")

    def test_app_loader_preserves_invalid_json_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest_path = Path(tmpdir) / "plugin.json"
            manifest_path.write_text("{", encoding="utf-8")

            with self.assertRaisesRegex(
                PluginManifestValidationError,
                r"^plugin manifest must be valid JSON\.$",
            ):
                load_plugin_manifest(manifest_path)

    def test_content_memoization_never_reuses_stale_bytes_phase_or_file_admission(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plugin.json"
            data = valid_manifest_data()
            path.write_text(json.dumps(data))
            first = load_plugin_manifest(path)
            self.assertEqual(load_plugin_manifest(path), first)
            stamp = path.stat()
            data["name"] = "Core Chit"  # Same size, with the old mtime restored.
            path.write_text(json.dumps(data))
            os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            self.assertEqual(load_plugin_manifest(path).name, "Core Chit")
            data.update(
                id="ai.branespace.core.settings",
                entrypoints={},
                capabilities={"provides": [], "requires": []},
            )
            path.write_text(json.dumps(data))
            load_plugin_manifest(path, phase=ManifestValidationPhase.SOURCE)
            with self.assertRaisesRegex(
                PluginManifestValidationError, "entrypoints must not be empty"
            ):
                load_plugin_manifest(path, phase=ManifestValidationPhase.ACTIVATION)
            target = path.with_name("source.json")
            path.rename(target)
            path.symlink_to(target)
            with self.assertRaisesRegex(PluginManifestValidationError, "regular file"):
                load_plugin_manifest(path, phase=ManifestValidationPhase.SOURCE)

    def test_app_loader_preserves_non_object_json_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest_path = Path(tmpdir) / "plugin.json"
            manifest_path.write_text("[]", encoding="utf-8")

            with self.assertRaisesRegex(
                PluginManifestValidationError,
                r"^plugin manifest must be a JSON object\.$",
            ):
                load_plugin_manifest(manifest_path)

    def test_app_loader_contains_oversized_integer_and_excessive_nesting(self) -> None:
        invalid_manifests = (
            '{"n":' + ("9" * 5_000) + "}",
            '{"nested":' * 200 + "null" + "}" * 200,
        )

        for manifest_json in invalid_manifests:
            with self.subTest(length=len(manifest_json)), tempfile.TemporaryDirectory() as tmpdir:
                manifest_path = Path(tmpdir) / "plugin.json"
                manifest_path.write_text(manifest_json, encoding="utf-8")

                with self.assertRaisesRegex(
                    PluginManifestValidationError,
                    r"^plugin manifest must be valid JSON\.$",
                ):
                    load_plugin_manifest(manifest_path)

    def test_app_loader_rejects_duplicate_manifest_members(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest_path = Path(tmpdir) / "plugin.json"
            manifest_json = json.dumps(valid_manifest_data()).replace(
                '"id": "core.chat"',
                '"id": "ai.branespace.shadow", "id": "core.chat"',
                1,
            )
            manifest_path.write_text(
                manifest_json,
                encoding="utf-8",
            )

            with self.assertRaisesRegex(
                PluginManifestValidationError,
                r"^plugin manifest must be valid JSON\.$",
            ):
                load_plugin_manifest(manifest_path)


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
            "description": "Fixture provider metadata facet schema.",
        },
    }


def valid_manifest_data() -> dict[str, object]:
    return {
        "id": "core.chat",
        "name": "Core Chat",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {"python": "core_chat.plugin:Plugin"},
        "capabilities": {
            "provides": [{"name": "conversation.create", "risk_class": "low"}],
            "requires": ["model.infer", "memory.retrieve"],
        },
        "brane_types": ["core.conversation", "core.message"],
        "relation_types": ["branches_from", "derived_from"],
        "event_types": ["conversation.message.created"],
        "projections": ["conversation.list"],
        "streams": ["conversation.tokens"],
        "migrations": ["migrations/0001_core_chat.sql"],
        "settings_schema": {"type": "object"},
    }


if __name__ == "__main__":
    unittest.main()
