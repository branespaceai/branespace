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


class PluginManifestTests(unittest.TestCase):
    def test_manifest_rejects_unknown_top_level_fields(self) -> None:
        for field, value in (("depends_on", ["core.memory"]), ("permissions", ["model.infer"])):
            with self.subTest(field=field):
                data = valid_manifest_data()
                data[field] = value
                with self.assertRaisesRegex(
                    PluginManifestValidationError,
                    rf"^plugin manifest contains unknown fields: {field}\.$",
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
