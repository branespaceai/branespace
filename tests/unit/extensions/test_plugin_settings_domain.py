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
    PluginSettingsModelSelector,
    PluginSettingsSchemaArtifact,
    PluginSettingsSnapshot,
    PluginSettingsValidationError,
    is_plugin_settings_document_coordinate,
    validate_plugin_settings_document,
    validate_plugin_settings_plugin_id,
    validate_plugin_settings_revision,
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

    def test_plugin_id_and_opaque_revision_validation(self) -> None:
        long_canonical_plugin_id = "ai." + ("settings" * 40)
        self.assertEqual(
            validate_plugin_settings_plugin_id("ai.branespace.memory.local"),
            "ai.branespace.memory.local",
        )
        self.assertGreater(len(long_canonical_plugin_id.encode("utf-8")), 255)
        self.assertEqual(
            validate_plugin_settings_plugin_id(long_canonical_plugin_id),
            long_canonical_plugin_id,
        )
        self.assertIsNone(validate_plugin_settings_revision(None))
        self.assertEqual(validate_plugin_settings_revision("01/opaque"), "01/opaque")

        for invalid_plugin_id in (None, "", " padded", "Bad.Id", "plugin-id"):
            with (
                self.subTest(plugin_id=invalid_plugin_id),
                self.assertRaises(PluginSettingsValidationError),
            ):
                validate_plugin_settings_plugin_id(invalid_plugin_id)
        for invalid_revision in ("", " padded", "x" * 256, "\ud800"):
            with (
                self.subTest(revision=invalid_revision),
                self.assertRaises(PluginSettingsValidationError),
            ):
                validate_plugin_settings_revision(invalid_revision)


class PluginSettingsDocumentValidationTests(unittest.TestCase):
    def test_complete_memory_document_is_frozen_and_extracts_exact_selectors(self) -> None:
        schema = memory_settings_schema()
        settings = memory_settings()

        validated = validate_plugin_settings_document(settings, schema)
        settings["retention_target"]["model_id"] = "mutated"
        schema["required"] = []

        self.assertEqual(
            validated.settings["retention_target"]["model_id"],
            "gpt-4.1-mini",
        )
        self.assertEqual(
            validated.model_selectors,
            (
                PluginSettingsModelSelector(
                    field_path=("retention_target",),
                    capability_name="model.infer",
                    provider_id="ai.branespace.provider.openai",
                    model_id="gpt-4.1-mini",
                ),
                PluginSettingsModelSelector(
                    field_path=("embedding_target",),
                    capability_name="model.embed",
                    provider_id="ai.branespace.provider.ollama.embedding",
                    model_id="qwen3-embedding:0.6b",
                ),
            ),
        )
        with self.assertRaises(TypeError):
            validated.settings["retention_target"]["model_id"] = "forbidden"

    def test_optional_absent_annotated_field_emits_no_selector(self) -> None:
        schema = memory_settings_schema()
        schema["required"] = ["retention_target"]

        validated = validate_plugin_settings_document(
            {"retention_target": memory_settings()["retention_target"]},
            schema,
        )

        self.assertEqual(len(validated.model_selectors), 1)
        self.assertEqual(validated.model_selectors[0].field_path, ("retention_target",))

    def test_closed_schema_rejects_unknown_missing_and_wrong_typed_values(self) -> None:
        cases = (
            {**memory_settings(), "unknown": True},
            {"retention_target": memory_settings()["retention_target"]},
            {**memory_settings(), "embedding_target": "not-an-object"},
            {
                **memory_settings(),
                "embedding_target": {
                    "provider_id": "ai.branespace.provider.ollama.embedding",
                    "model_id": 123,
                },
            },
        )

        for settings in cases:
            with (
                self.subTest(settings=settings),
                self.assertRaises(PluginSettingsValidationError),
            ):
                validate_plugin_settings_document(settings, memory_settings_schema())

    def test_unknown_annotations_are_not_stripped_from_closed_schema(self) -> None:
        schema = memory_settings_schema()
        schema["format"] = "unsupported"
        with self.assertRaises(PluginSettingsValidationError):
            validate_plugin_settings_document(memory_settings(), schema)
        schema = memory_settings_schema()
        target = schema["properties"]["embedding_target"]
        target["x-branespace-option"] = target.pop(PLUGIN_SETTINGS_OPTIONS_ANNOTATION)
        with self.assertRaises(PluginSettingsValidationError):
            validate_plugin_settings_document(memory_settings(), schema)

    def test_presentation_annotations_preserve_constraints_and_absent_defaults(self) -> None:
        schema = {
            "type": "object",
            "title": "Example settings",
            "description": "Module settings",
            "properties": {
                "guidance": {
                    "type": "string",
                    "title": "Guidance",
                    "description": "Optional custom text",
                    "minLength": 1,
                    "maxLength": 40,
                    "default": "Declared\ndefault",
                    "x-branespace-ui": "multiline",
                }
            },
            "required": [],
            "additionalProperties": False,
        }
        original = copy.deepcopy(schema)
        self.assertEqual(validate_plugin_settings_document({}, schema).settings, {})
        self.assertEqual(
            validate_plugin_settings_document({"guidance": "Custom\ntext"}, schema).settings,
            {"guidance": "Custom\ntext"},
        )
        self.assertEqual(schema, original)
        for value in ("", "x" * 41, 1, None):
            with self.subTest(value=value), self.assertRaises(PluginSettingsValidationError):
                validate_plugin_settings_document({"guidance": value}, schema)
        with self.assertRaises(PluginSettingsValidationError):
            validate_plugin_settings_document({"unknown": "text"}, schema)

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

    def test_model_selector_presentation_keeps_exact_selector_validation(self) -> None:
        schema = memory_settings_schema()
        target = schema["properties"]["embedding_target"]
        target["title"] = "Embedding model"
        target["properties"]["model_id"]["description"] = "Exact selected model"
        target["default"] = memory_settings()["embedding_target"]
        result = validate_plugin_settings_document(memory_settings(), schema)
        self.assertEqual(len(result.model_selectors), 2)
        target["properties"]["extra"] = {"type": "string", "default": "hidden"}
        with self.assertRaises(PluginSettingsValidationError):
            validate_plugin_settings_document(memory_settings(), schema)

    def test_capability_schemas_do_not_admit_settings_presentation_annotations(self) -> None:
        from branespace.kernel.domain.capabilities.contract_instances import (
            validate_capability_contract_instance,
        )
        from branespace.kernel.domain.capabilities.contract_primitives import (
            CapabilityContractDeclarationValidationError,
        )
        from branespace.kernel.domain.extensions.plugin_settings import (
            PLUGIN_SETTINGS_INSTANCE_VALIDATION_BUDGET,
        )

        with self.assertRaises(CapabilityContractDeclarationValidationError):
            validate_capability_contract_instance(
                {"type": "string", "title": "Text", "x-branespace-ui": "multiline"},
                "value",
                budget=PLUGIN_SETTINGS_INSTANCE_VALIDATION_BUDGET,
            )

    def test_null_annotation_is_malformed_not_absent(self) -> None:
        schema = memory_settings_schema()
        schema["properties"]["embedding_target"][PLUGIN_SETTINGS_OPTIONS_ANNOTATION] = None

        with self.assertRaises(PluginSettingsValidationError):
            validate_plugin_settings_document(memory_settings(), schema)

    def test_annotation_is_rejected_at_root_or_on_a_non_object_field(self) -> None:
        root_schema = memory_settings_schema()
        root_schema[PLUGIN_SETTINGS_OPTIONS_ANNOTATION] = model_selector_annotation("model.embed")
        with self.assertRaises(PluginSettingsValidationError):
            validate_plugin_settings_document(memory_settings(), root_schema)

        scalar_schema = memory_settings_schema()
        scalar_schema["properties"]["name"] = {
            "type": "string",
            PLUGIN_SETTINGS_OPTIONS_ANNOTATION: model_selector_annotation("model.embed"),
        }
        scalar_schema["required"].append("name")
        with self.assertRaises(PluginSettingsValidationError):
            validate_plugin_settings_document({**memory_settings(), "name": "value"}, scalar_schema)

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

    def test_nested_array_selector_paths_identify_present_instances(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "profiles": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"target": model_selector_schema("model.embed")},
                        "required": ["target"],
                        "additionalProperties": False,
                    },
                    "maxItems": 2,
                }
            },
            "required": ["profiles"],
            "additionalProperties": False,
        }

        validated = validate_plugin_settings_document(
            {
                "profiles": [
                    {
                        "target": {
                            "provider_id": "ai.branespace.provider.ollama.embedding",
                            "model_id": "qwen3-embedding:0.6b",
                        }
                    }
                ]
            },
            schema,
        )

        self.assertEqual(validated.model_selectors[0].field_path, ("profiles", "[0]", "target"))

    def test_raw_secret_values_are_rejected_before_storage(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "note": {"type": "string"},
                "api_key": {"type": "string"},
            },
            "required": ["note", "api_key"],
            "additionalProperties": False,
        }
        cases = (
            {"note": "sk-rawsecret", "api_key": "ordinary"},
            {"note": "ordinary", "api_key": "raw-secret"},
        )

        for settings in cases:
            with (
                self.subTest(settings=settings),
                self.assertRaises(PluginSettingsValidationError),
            ):
                validate_plugin_settings_document(settings, schema)

    def test_instance_validation_work_is_explicitly_bounded(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {"type": "string"},
                }
            },
            "required": ["items"],
            "additionalProperties": False,
        }

        with self.assertRaises(PluginSettingsValidationError):
            validate_plugin_settings_document({"items": ["x"] * 10_001}, schema)


class PluginSettingsImmutableValueTests(unittest.TestCase):
    def test_schema_artifact_is_identity_validated_and_deeply_frozen(self) -> None:
        schema = memory_settings_schema()
        artifact = PluginSettingsSchemaArtifact(
            plugin_id="ai.branespace.memory.local",
            plugin_version="0.1.0",
            manifest_digest=DIGEST,
            schema=schema,
        )
        schema["properties"] = {}

        self.assertIn("retention_target", artifact.schema["properties"])
        with self.assertRaises(TypeError):
            artifact.schema["properties"]["new"] = {"type": "string"}

        invalid_kwargs = (
            {"plugin_id": "bad-id"},
            {"plugin_version": " padded"},
            {"plugin_version": "1.0"},
            {"manifest_digest": "SHA256:" + "a" * 64},
            {"schema": []},
        )
        defaults = {
            "plugin_id": "ai.branespace.memory.local",
            "plugin_version": "0.1.0",
            "manifest_digest": DIGEST,
            "schema": {},
        }
        for changes in invalid_kwargs:
            with (
                self.subTest(changes=changes),
                self.assertRaises(PluginSettingsValidationError),
            ):
                PluginSettingsSchemaArtifact(**{**defaults, **changes})

    def test_artifact_and_snapshot_accept_manifest_valid_long_plugin_id(self) -> None:
        plugin_id = "ai." + ("settings" * 40)

        artifact = PluginSettingsSchemaArtifact(
            plugin_id=plugin_id,
            plugin_version="1.2.3",
            manifest_digest=DIGEST,
            schema={},
        )
        snapshot = PluginSettingsSnapshot(
            plugin_id=plugin_id,
            plugin_version="1.2.3",
            manifest_digest=DIGEST,
            revision="event:42",
            settings={},
            created_at="2026-07-18T00:00:00Z",
            updated_at="2026-07-18T00:01:00Z",
        )

        self.assertEqual(artifact.plugin_id, plugin_id)
        self.assertEqual(snapshot.plugin_id, plugin_id)

    def test_snapshot_is_storage_only_identity_and_deeply_frozen(self) -> None:
        settings = memory_settings()
        snapshot = PluginSettingsSnapshot(
            plugin_id="ai.branespace.memory.local",
            plugin_version="0.1.0",
            manifest_digest=DIGEST,
            revision="event:42",
            settings=settings,
            created_at="2026-07-18T00:00:00Z",
            updated_at="2026-07-18T00:01:00Z",
        )
        settings["embedding_target"]["model_id"] = "mutated"

        self.assertEqual(snapshot.revision, "event:42")
        self.assertEqual(
            snapshot.settings["embedding_target"]["model_id"],
            "qwen3-embedding:0.6b",
        )
        with self.assertRaises(TypeError):
            snapshot.settings["embedding_target"]["model_id"] = "forbidden"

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
