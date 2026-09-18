from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordPresentationControl,
    DomainRecordPresentationOperation,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.services.extensions.plugins.activation import (
    manifest_contract_digest,
    manifest_contract_payload,
)


class PluginDomainRecordPresentationsManifestTests(unittest.TestCase):
    def test_manifest_accepts_all_four_closed_presentation_variants(self) -> None:
        manifest = PluginManifest.from_source_mapping(
            manifest_data(presentations=valid_presentations())
        )

        self.assertEqual(len(manifest.domain_record_presentations), 4)
        create, read, update, delete = manifest.domain_record_presentations
        self.assertIs(create.operation, DomainRecordPresentationOperation.CREATE)
        self.assertEqual(create.action_label, "Create record")
        self.assertEqual(
            tuple(field.name for field in create.fields),
            ("name", "status", "tags"),
        )
        self.assertIs(create.fields[1].control, DomainRecordPresentationControl.SELECT)
        self.assertIs(create.fields[2].control, DomainRecordPresentationControl.TAGS)
        self.assertIs(read.operation, DomainRecordPresentationOperation.READ)
        self.assertIsNone(read.action_label)
        self.assertIs(update.operation, DomainRecordPresentationOperation.UPDATE)
        self.assertEqual(update.action_label, "Save record")
        self.assertIs(delete.operation, DomainRecordPresentationOperation.DELETE)
        self.assertEqual(delete.fields, ())
        self.assertEqual(delete.confirmation, "Tombstone this record?")

    def test_presentation_family_is_bound_into_manifest_digest(self) -> None:
        without = PluginManifest.from_source_mapping(manifest_data())
        with_presentations = PluginManifest.from_source_mapping(
            manifest_data(presentations=valid_presentations())
        )
        changed_values = valid_presentations()
        changed_values[0] = {**changed_values[0], "title": "Add fixture record"}
        changed = PluginManifest.from_source_mapping(manifest_data(presentations=changed_values))

        self.assertNotIn("domain_record_presentations", manifest_contract_payload(without))
        payload = manifest_contract_payload(with_presentations)["domain_record_presentations"]
        self.assertEqual(payload[0]["operation"], "create")
        self.assertNotIn("action_label", payload[1])
        self.assertNotIn("fields", payload[3])
        self.assertNotEqual(
            manifest_contract_digest(without),
            manifest_contract_digest(with_presentations),
        )
        self.assertNotEqual(
            manifest_contract_digest(with_presentations),
            manifest_contract_digest(changed),
        )

    def test_manifest_rejects_unknown_or_missing_variant_fields(self) -> None:
        invalid = (
            {**valid_create_presentation(), "handler": "fixture:create"},
            {key: value for key, value in valid_create_presentation().items() if key != "fields"},
            {**valid_read_presentation(), "action_label": "Read"},
            {**valid_delete_presentation(), "fields": []},
            {
                key: value
                for key, value in valid_delete_presentation().items()
                if key != "confirmation"
            },
        )

        for presentation in invalid:
            with (
                self.subTest(presentation=presentation),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_source_mapping(manifest_data(presentations=[presentation]))

    def test_manifest_rejects_unknown_same_manifest_record_type(self) -> None:
        presentation = {
            **valid_read_presentation(),
            "domain_record_type_id": "fixture.unknown.v1",
        }

        with self.assertRaisesRegex(PluginManifestValidationError, "same manifest"):
            PluginManifest.from_source_mapping(manifest_data(presentations=[presentation]))

    def test_manifest_rejects_duplicate_ids_and_type_operation_pairs(self) -> None:
        create = valid_create_presentation()
        same_id = {**valid_read_presentation(), "id": create["id"]}
        same_pair = {**create, "id": "fixture.record.create_form_alt.v1"}

        with self.assertRaisesRegex(PluginManifestValidationError, "ids"):
            PluginManifest.from_source_mapping(manifest_data(presentations=[create, same_id]))
        with self.assertRaisesRegex(PluginManifestValidationError, "type-operation pairs"):
            PluginManifest.from_source_mapping(manifest_data(presentations=[create, same_pair]))

    def test_manifest_rejects_more_than_one_hundred_twenty_eight_presentations(self) -> None:
        presentations = [
            {
                **valid_read_presentation(),
                "id": f"fixture.record.read_form_{index}.v1",
                "domain_record_type_id": f"fixture.record_{index}.v1",
            }
            for index in range(129)
        ]

        with self.assertRaisesRegex(PluginManifestValidationError, "more than 128"):
            PluginManifest.from_source_mapping(manifest_data(presentations=presentations))

    def test_create_and_update_must_include_every_required_schema_field(self) -> None:
        presentation = valid_create_presentation()
        presentation["fields"] = presentation["fields"][:-1]

        with self.assertRaisesRegex(PluginManifestValidationError, "every required"):
            PluginManifest.from_source_mapping(manifest_data(presentations=[presentation]))

    def test_manifest_rejects_unknown_duplicate_or_nested_fields(self) -> None:
        invalid_field_lists = (
            [
                {"name": "missing", "label": "Missing", "control": "text"},
            ],
            [
                {"name": "name", "label": "Name", "control": "text"},
                {"name": "name", "label": "Name again", "control": "text"},
            ],
            [
                {"name": "/profile/name", "label": "Name", "control": "text"},
            ],
        )

        for fields in invalid_field_lists:
            presentation = {**valid_read_presentation(), "fields": fields}
            with self.subTest(fields=fields), self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(manifest_data(presentations=[presentation]))

    def test_manifest_cross_validates_controls_against_record_schema(self) -> None:
        invalid_fields = (
            {"name": "name", "label": "Name", "control": "select"},
            {"name": "status", "label": "Status", "control": "tags"},
            {"name": "tags", "label": "Tags", "control": "text"},
            {"name": "name", "label": "Name", "control": "checkbox"},
        )

        for field in invalid_fields:
            presentation = {**valid_read_presentation(), "fields": [field]}
            with self.subTest(field=field), self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(manifest_data(presentations=[presentation]))

    def test_manifest_bounds_presentation_fields_and_plain_text(self) -> None:
        too_many_fields = {
            **valid_read_presentation(),
            "fields": [valid_fields()[0] for _ in range(33)],
        }
        excessive_title = {
            **valid_read_presentation(),
            "title": "x" * 129,
        }
        padded_label = {
            **valid_read_presentation(),
            "fields": [{"name": "name", "label": " Name ", "control": "text"}],
        }

        for presentation in (too_many_fields, excessive_title, padded_label):
            with (
                self.subTest(presentation=presentation),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_source_mapping(manifest_data(presentations=[presentation]))

    def test_integer_control_requires_explicit_javascript_safe_bounds(self) -> None:
        record_type = valid_domain_record_type()
        record_type["record_schema"]["properties"]["score"] = {
            "type": "integer",
            "minimum": 0,
            "maximum": 100,
        }
        data = manifest_data(
            presentations=[
                {
                    **valid_read_presentation(),
                    "fields": [{"name": "score", "label": "Score", "control": "integer"}],
                }
            ]
        )
        data["domain_record_types"] = [record_type]

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(
            manifest.domain_record_presentations[0].fields[0].control.value,
            "integer",
        )
        record_type["record_schema"]["properties"]["score"] = {"type": "integer"}
        with self.assertRaisesRegex(PluginManifestValidationError, "JavaScript-safe"):
            PluginManifest.from_source_mapping(data)


def manifest_data(
    *,
    presentations: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    data: dict[str, object] = {
        "id": "ai.branespace.fixture.records",
        "name": "Fixture Records",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": ["fixture.record", "fixture.record_version"],
        "relation_types": ["fixture.record.has_version", "fixture.record.has_content"],
        "event_types": [
            "fixture.record.created",
            "fixture.record.replaced",
            "fixture.record.tombstoned",
        ],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "domain_record_types": [valid_domain_record_type()],
    }
    if presentations is not None:
        data["domain_record_presentations"] = presentations
    return data


def valid_domain_record_type() -> dict[str, object]:
    return {
        "record_type_id": "fixture.record.v1",
        "stable_brane_type": "fixture.record",
        "version_brane_type": "fixture.record_version",
        "has_version_relation_type": "fixture.record.has_version",
        "version_content_relation_type": "fixture.record.has_content",
        "created_event_type": "fixture.record.created",
        "replaced_event_type": "fixture.record.replaced",
        "tombstoned_event_type": "fixture.record.tombstoned",
        "record_schema_id": "fixture.record.schema.v1",
        "record_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1, "maxLength": 160},
                "status": {"type": "string", "enum": ["active", "inactive"]},
                "tags": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 32},
                    "maxItems": 8,
                },
            },
            "required": ["name", "status", "tags"],
            "additionalProperties": False,
        },
        "display": {"label_field": "/name", "summary_fields": ["/status"]},
        "semantic_fields": ["/name", "/status"],
    }


def valid_presentations() -> list[dict[str, object]]:
    return [
        valid_create_presentation(),
        valid_read_presentation(),
        valid_update_presentation(),
        valid_delete_presentation(),
    ]


def valid_fields() -> list[dict[str, str]]:
    return [
        {"name": "name", "label": "Name", "control": "text"},
        {"name": "status", "label": "Status", "control": "select"},
        {"name": "tags", "label": "Tags", "control": "tags"},
    ]


def valid_create_presentation() -> dict[str, object]:
    return {
        "id": "fixture.record.create_form.v1",
        "domain_record_type_id": "fixture.record.v1",
        "operation": "create",
        "title": "Create fixture record",
        "description": "Create one fixture record.",
        "fields": valid_fields(),
        "action_label": "Create record",
    }


def valid_read_presentation() -> dict[str, object]:
    return {
        "id": "fixture.record.read_form.v1",
        "domain_record_type_id": "fixture.record.v1",
        "operation": "read",
        "title": "Fixture record",
        "description": "Inspect one fixture record.",
        "fields": valid_fields(),
    }


def valid_update_presentation() -> dict[str, object]:
    return {
        "id": "fixture.record.update_form.v1",
        "domain_record_type_id": "fixture.record.v1",
        "operation": "update",
        "title": "Update fixture record",
        "description": "Replace one fixture record.",
        "fields": valid_fields(),
        "action_label": "Save record",
    }


def valid_delete_presentation() -> dict[str, object]:
    return {
        "id": "fixture.record.delete_form.v1",
        "domain_record_type_id": "fixture.record.v1",
        "operation": "delete",
        "title": "Tombstone fixture record",
        "description": "Hide one fixture record from active queries.",
        "action_label": "Tombstone record",
        "confirmation": "Tombstone this record?",
    }


if __name__ == "__main__":
    unittest.main()
