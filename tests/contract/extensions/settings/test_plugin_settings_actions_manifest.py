from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError

from branespace.kernel.domain.extensions.plugins import (
    MAX_PLUGIN_SETTINGS_ACTIONS,
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.services.extensions.plugins.activation import (
    manifest_contract_digest,
    manifest_contract_payload,
)


class PluginSettingsActionsManifestTests(unittest.TestCase):
    def test_missing_and_explicit_empty_settings_actions_are_equivalent(self) -> None:
        omitted = PluginManifest.from_mapping(manifest_data())
        explicit_data = manifest_data()
        explicit_data["settings_actions"] = []
        explicit = PluginManifest.from_mapping(explicit_data)

        self.assertEqual(omitted.settings_actions, ())
        self.assertEqual(explicit.settings_actions, ())
        self.assertNotIn("settings_actions", manifest_contract_payload(omitted))
        self.assertNotIn("settings_actions", manifest_contract_payload(explicit))
        self.assertEqual(
            manifest_contract_digest(omitted),
            manifest_contract_digest(explicit),
        )

    def test_settings_actions_are_parsed_in_order_as_immutable_values(self) -> None:
        data = manifest_data()
        data["settings_actions"] = [
            settings_action(action_id="memory.revectorize"),
            settings_action(
                action_id="memory.verify",
                label="Verify vector space",
            ),
        ]

        manifest = PluginManifest.from_mapping(data)

        self.assertEqual(
            [action.id for action in manifest.settings_actions],
            ["memory.revectorize", "memory.verify"],
        )
        action = manifest.settings_actions[0]
        self.assertEqual(action.label, "Revectorize memories")
        self.assertEqual(action.description, "Rebuild the private memory vector space.")
        self.assertEqual(action.placement, "plugin.settings")
        self.assertEqual(
            action.operation_contract_reference.steward_plugin_id,
            "ai.branespace.core.memory",
        )
        self.assertEqual(
            action.operation_contract_reference.contract_id,
            "memory.revectorize.v1",
        )
        with self.assertRaises(FrozenInstanceError):
            action.label = "Changed"

    def test_non_empty_settings_actions_participate_in_contract_digest(self) -> None:
        without_action = PluginManifest.from_mapping(manifest_data())
        with_action_data = manifest_data()
        with_action_data["settings_actions"] = [settings_action()]
        with_action = PluginManifest.from_mapping(with_action_data)
        equivalent = PluginManifest.from_mapping(with_action_data)
        changed_data = manifest_data()
        changed_data["settings_actions"] = [
            settings_action(description="Rebuild all private memory vectors.")
        ]
        changed = PluginManifest.from_mapping(changed_data)

        self.assertEqual(
            manifest_contract_payload(with_action)["settings_actions"],
            [
                {
                    "id": "memory.revectorize",
                    "label": "Revectorize memories",
                    "description": "Rebuild the private memory vector space.",
                    "placement": "plugin.settings",
                    "operation_contract_reference": operation_contract_reference(),
                }
            ],
        )
        self.assertNotEqual(
            manifest_contract_digest(without_action),
            manifest_contract_digest(with_action),
        )
        self.assertEqual(
            manifest_contract_digest(with_action),
            manifest_contract_digest(equivalent),
        )
        self.assertNotEqual(
            manifest_contract_digest(with_action),
            manifest_contract_digest(changed),
        )

    def test_settings_action_rejects_missing_fields(self) -> None:
        for field_name in (
            "id",
            "label",
            "description",
            "placement",
            "operation_contract_reference",
        ):
            action = settings_action()
            action.pop(field_name)
            data = manifest_data()
            data["settings_actions"] = [action]

            with (
                self.subTest(field_name=field_name),
                self.assertRaisesRegex(
                    PluginManifestValidationError,
                    "settings_actions item is missing fields",
                ),
            ):
                PluginManifest.from_mapping(data)

    def test_settings_action_rejects_executable_or_authority_fields(self) -> None:
        prohibited_fields = (
            "schema_id",
            "callable",
            "module",
            "script",
            "url",
            "route",
            "command",
            "payload",
            "provider_id",
            "risk_class",
            "authority",
        )
        for field_name in prohibited_fields:
            action = settings_action()
            action[field_name] = "prohibited"
            data = manifest_data()
            data["settings_actions"] = [action]

            with (
                self.subTest(field_name=field_name),
                self.assertRaisesRegex(
                    PluginManifestValidationError,
                    "settings_actions item contains unknown fields",
                ),
            ):
                PluginManifest.from_mapping(data)

    def test_settings_actions_reject_invalid_collection_shapes_and_limits(self) -> None:
        invalid_values = (
            {},
            "memory.revectorize",
            [settings_action(action_id=f"action.{index}") for index in range(33)],
        )

        for value in invalid_values:
            data = manifest_data()
            data["settings_actions"] = value

            with (
                self.subTest(value_type=type(value).__name__),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_mapping(data)

        self.assertEqual(MAX_PLUGIN_SETTINGS_ACTIONS, 32)

    def test_settings_actions_reject_duplicate_ids(self) -> None:
        data = manifest_data()
        data["settings_actions"] = [settings_action(), settings_action(label="Again")]

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "settings_actions must not contain duplicate ids: memory.revectorize",
        ):
            PluginManifest.from_mapping(data)

    def test_settings_action_id_is_a_bounded_lowercase_dotted_identifier(self) -> None:
        invalid_ids = ("Memory.Revectorize", "memory revectorize", "a" * 256)
        for action_id in invalid_ids:
            data = manifest_data()
            data["settings_actions"] = [settings_action(action_id=action_id)]

            with (
                self.subTest(action_id=action_id[:40]),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_mapping(data)

    def test_settings_action_presentation_is_unpadded_unicode_scalar_and_byte_bounded(
        self,
    ) -> None:
        invalid_fields = (
            ("label", ""),
            ("label", " padded"),
            ("label", "padded\N{NO-BREAK SPACE}"),
            ("label", "\ud800"),
            ("label", "é" * 65),
            ("description", ""),
            ("description", "padded "),
            ("description", "\udfff"),
            ("description", "x" * 1_025),
        )
        for field_name, invalid_value in invalid_fields:
            action = settings_action()
            action[field_name] = invalid_value
            data = manifest_data()
            data["settings_actions"] = [action]

            with (
                self.subTest(field_name=field_name, value_length=len(invalid_value)),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_mapping(data)

        boundary = settings_action(
            label="é" * 64,
            description="x" * 1_024,
        )
        data = manifest_data()
        data["settings_actions"] = [boundary]
        manifest = PluginManifest.from_mapping(data)
        self.assertEqual(manifest.settings_actions[0].label, "é" * 64)

    def test_settings_action_requires_literal_settings_placement(self) -> None:
        for placement in ("plugin.detail", "plugin.settings.revectorize", None):
            action = settings_action()
            action["placement"] = placement
            data = manifest_data()
            data["settings_actions"] = [action]

            with (
                self.subTest(placement=placement),
                self.assertRaisesRegex(
                    PluginManifestValidationError,
                    "settings_actions.placement must be plugin.settings",
                ),
            ):
                PluginManifest.from_mapping(data)

    def test_settings_action_requires_exact_adr117_operation_reference(self) -> None:
        invalid_references = (
            {
                **operation_contract_reference(),
                "command": "kernel.memory_revectorizations.start",
            },
            {
                "steward_plugin_id": "ai.branespace.core.memory",
                "contract_id": "memory.revectorize.v1",
            },
            {
                **operation_contract_reference(),
                "contract_id": "memory.revectorize",
            },
            {
                **operation_contract_reference(),
                "contract_digest": "sha256:not-a-digest",
            },
        )
        for reference in invalid_references:
            action = settings_action()
            action["operation_contract_reference"] = reference
            data = manifest_data()
            data["settings_actions"] = [action]

            with (
                self.subTest(reference=reference),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_mapping(data)


def settings_action(
    *,
    action_id: str = "memory.revectorize",
    label: str = "Revectorize memories",
    description: str = "Rebuild the private memory vector space.",
) -> dict[str, object]:
    return {
        "id": action_id,
        "label": label,
        "description": description,
        "placement": "plugin.settings",
        "operation_contract_reference": operation_contract_reference(),
    }


def operation_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": "ai.branespace.core.memory",
        "contract_id": "memory.revectorize.v1",
        "contract_digest": "sha256:" + "a" * 64,
    }


def manifest_data() -> dict[str, object]:
    return {
        "id": "ai.branespace.memory.fixture",
        "name": "Memory Fixture",
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": "memory_fixture:register"},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {},
            "required": [],
        },
    }


if __name__ == "__main__":
    unittest.main()
