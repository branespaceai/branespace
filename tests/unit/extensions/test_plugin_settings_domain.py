from __future__ import annotations

import copy
import unittest

from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_CAPABILITY_MODEL_OPTIONS_CONTRACT_ID,
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_OPTIONS_ANNOTATION,
    PLUGIN_SETTINGS_REPLACE_COMMAND_NAME,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
    PLUGIN_SETTINGS_SCOPE_TYPE,
    PluginSettingsSnapshot,
    PluginSettingsValidationError,
    is_plugin_settings_document_coordinate,
    validate_plugin_settings_document,
)

DIGEST = "sha256:" + "a" * 64


class PluginSettingsIdentityTests(unittest.TestCase):
    def test_reserved_identities_are_exact(self) -> None:
        self.assertEqual(PLUGIN_SETTINGS_SCOPE_TYPE, "plugin")
        self.assertEqual(
            PLUGIN_SETTINGS_DOCUMENT_KEY,
            "kernel.plugin_settings.document.v1",
        )
        self.assertEqual(PLUGIN_SETTINGS_REPLACE_COMMAND_NAME, "kernel.plugin_settings.replace")
        self.assertEqual(PLUGIN_SETTINGS_EVENT_SOURCE, "kernel.plugin_settings")
        self.assertEqual(
            PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
            "kernel.plugin_settings.replaced",
        )
        self.assertEqual(
            PLUGIN_SETTINGS_CAPABILITY_MODEL_OPTIONS_CONTRACT_ID,
            "plugin.settings.capability_model_options.v1",
        )

    def test_reserved_coordinate_requires_exact_scope_and_key(self) -> None:
        self.assertTrue(
            is_plugin_settings_document_coordinate(
                scope_type="plugin",
                key="kernel.plugin_settings.document.v1",
            )
        )
        self.assertFalse(
            is_plugin_settings_document_coordinate(
                scope_type="global",
                key="kernel.plugin_settings.document.v1",
            )
        )
        self.assertFalse(
            is_plugin_settings_document_coordinate(
                scope_type="plugin",
                key="kernel.plugin_settings.document.v2",
            )
        )


class PluginSettingsDocumentValidationTests(unittest.TestCase):
    def test_presentation_metadata_and_defaults_are_validated(self) -> None:
        for field in (
            {"type": "string", "title": False},
            {"type": "string", "description": None},
            {"type": "string", "description": "\ud800"},
            {"type": "string", "description": "x" * 65_536},
            {"type": "string", "default": 1},
            {"type": "string", "minLength": 2, "default": "x"},
            {"type": "string", "default": "\ud800"},
            {"type": "string", "x-branespace-ui": None},
            {"type": "string", "x-branespace-ui": {"control": "multiline"}},
            {"type": "string", "x-branespace-ui": "textarea"},
            {"type": "integer", "x-branespace-ui": "multiline"},
            {"type": "string", "enum": ["a"], "x-branespace-ui": "multiline"},
            {"type": "array", "items": {"type": "string", "x-branespace-ui": "multiline"}},
        ):
            schema = {
                "type": "object",
                "properties": {"value": field},
                "required": [],
                "additionalProperties": False,
            }
            with self.subTest(field=field), self.assertRaises(PluginSettingsValidationError):
                validate_plugin_settings_document({}, schema)
        with self.assertRaises(PluginSettingsValidationError):
            validate_plugin_settings_document(
                {},
                {
                    "type": "object",
                    "properties": {},
                    "required": [],
                    "additionalProperties": False,
                    "x-branespace-ui": "multiline",
                },
            )

    def test_annotation_contract_and_target_shape_fail_closed(self) -> None:
        mutations = (
            lambda annotation, _target: annotation.update(extra=True),
            lambda annotation, _target: annotation.update(kind="model-selector"),
            lambda annotation, _target: annotation.update(capability="model.unknown"),
            lambda annotation, _target: annotation.update(capability=["model.embed"]),
            lambda annotation, _target: annotation.update(cardinality="many"),
            lambda _annotation, target: target["properties"].update(extra={"type": "string"}),
            lambda _annotation, target: target.update(required=["provider_id"]),
            lambda _annotation, target: target["properties"].update(
                provider_id={"type": "integer"}
            ),
        )

        for mutate in mutations:
            schema = memory_settings_schema()
            target = schema["properties"]["embedding_target"]
            annotation = target[PLUGIN_SETTINGS_OPTIONS_ANNOTATION]
            mutate(annotation, target)
            with (
                self.subTest(schema=schema),
                self.assertRaises(PluginSettingsValidationError),
            ):
                validate_plugin_settings_document(memory_settings(), schema)

    def test_present_selector_ids_are_exact_bounded_unpadded_scalars(self) -> None:
        schema = memory_settings_schema(constrain_selector_ids=False)
        invalid_ids = ("", " padded", "x" * 256, "\ud800")

        for invalid_id in invalid_ids:
            settings = memory_settings()
            settings["embedding_target"]["model_id"] = invalid_id
            with (
                self.subTest(model_id=invalid_id),
                self.assertRaises(PluginSettingsValidationError),
            ):
                validate_plugin_settings_document(settings, schema)


class PluginSettingsImmutableValueTests(unittest.TestCase):
    def test_snapshot_rejects_absent_revision_raw_secrets_and_bad_metadata(self) -> None:
        defaults = {
            "plugin_id": "ai.branespace.memory.local",
            "plugin_version": "0.1.0",
            "manifest_digest": DIGEST,
            "revision": "event:42",
            "settings": {},
            "created_at": "2026-07-18T00:00:00Z",
            "updated_at": "2026-07-18T00:01:00Z",
        }
        invalid_kwargs = (
            {"revision": None},
            {"plugin_version": "1.0"},
            {"settings": {"token": "raw-value"}},
            {"created_at": ""},
            {"updated_at": " padded"},
        )

        for changes in invalid_kwargs:
            with (
                self.subTest(changes=changes),
                self.assertRaises(PluginSettingsValidationError),
            ):
                PluginSettingsSnapshot(**{**defaults, **changes})


def memory_settings() -> dict[str, object]:
    return {
        "retention_target": {
            "provider_id": "ai.branespace.provider.openai",
            "model_id": "gpt-4.1-mini",
        },
        "embedding_target": {
            "provider_id": "ai.branespace.provider.ollama.embedding",
            "model_id": "qwen3-embedding:0.6b",
        },
    }


def memory_settings_schema(*, constrain_selector_ids: bool = True) -> dict[str, object]:
    return {
        "type": "object",
        "properties": {
            "retention_target": model_selector_schema(
                "model.infer",
                constrain_ids=constrain_selector_ids,
            ),
            "embedding_target": model_selector_schema(
                "model.embed",
                constrain_ids=constrain_selector_ids,
            ),
        },
        "required": ["retention_target", "embedding_target"],
        "additionalProperties": False,
    }


def model_selector_schema(
    capability_name: str,
    *,
    constrain_ids: bool = True,
) -> dict[str, object]:
    identifier_schema: dict[str, object] = {"type": "string"}
    if constrain_ids:
        identifier_schema.update(minLength=1, maxLength=255, unpadded=True)
    return {
        "type": "object",
        "properties": {
            "provider_id": copy.deepcopy(identifier_schema),
            "model_id": copy.deepcopy(identifier_schema),
        },
        "required": ["provider_id", "model_id"],
        "additionalProperties": False,
        PLUGIN_SETTINGS_OPTIONS_ANNOTATION: model_selector_annotation(capability_name),
    }


def model_selector_annotation(capability_name: str) -> dict[str, str]:
    return {
        "kind": "capability-model-selector",
        "capability": capability_name,
        "cardinality": "one",
    }


if __name__ == "__main__":
    unittest.main()
