from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.services.extensions.plugins.activation import (
    manifest_contract_digest,
    manifest_contract_payload,
)


class PluginDomainRecordTypesManifestTests(unittest.TestCase):
    def test_source_manifest_accepts_closed_domain_record_type(self) -> None:
        manifest = PluginManifest.from_source_mapping(
            manifest_data(domain_record_types=[valid_domain_record_type()])
        )

        self.assertEqual(len(manifest.domain_record_types), 1)
        declaration = manifest.domain_record_types[0]
        self.assertEqual(declaration.record_type_id, "fixture.record.v1")
        self.assertEqual(declaration.stable_brane_type, "fixture.record")
        self.assertEqual(declaration.version_brane_type, "fixture.record_version")
        self.assertEqual(declaration.record_schema_id, "fixture.record.schema.v1")
        self.assertEqual(declaration.display.label_field, "/name")
        self.assertEqual(declaration.display.summary_fields, ("/organization",))
        self.assertEqual(declaration.semantic_fields, ("/name", "/organization"))
        with self.assertRaises(TypeError):
            declaration.record_schema["properties"] = {}

    def test_manifest_allows_omitted_or_explicit_empty_family(self) -> None:
        omitted = PluginManifest.from_source_mapping(manifest_data())
        explicit = PluginManifest.from_source_mapping(manifest_data(domain_record_types=[]))

        self.assertEqual(omitted.domain_record_types, ())
        self.assertEqual(explicit.domain_record_types, ())
        self.assertNotIn("domain_record_types", manifest_contract_payload(omitted))
        self.assertNotIn("domain_record_types", manifest_contract_payload(explicit))
        self.assertEqual(manifest_contract_digest(omitted), manifest_contract_digest(explicit))

    def test_domain_record_type_is_bound_into_manifest_digest(self) -> None:
        without = PluginManifest.from_source_mapping(manifest_data())
        with_declaration = PluginManifest.from_source_mapping(
            manifest_data(domain_record_types=[valid_domain_record_type()])
        )
        equivalent = PluginManifest.from_source_mapping(
            manifest_data(
                domain_record_types=[
                    {
                        **valid_domain_record_type(),
                        "record_schema": {
                            "required": ["status", "organization", "name"],
                            "additionalProperties": False,
                            "properties": {
                                "status": {
                                    "enum": ["inactive", "active"],
                                    "type": "string",
                                },
                                "organization": {"maxLength": 160, "type": "string"},
                                "name": {
                                    "maxLength": 160,
                                    "minLength": 1,
                                    "type": "string",
                                },
                            },
                            "type": "object",
                        },
                    }
                ]
            )
        )
        changed = PluginManifest.from_source_mapping(
            manifest_data(
                domain_record_types=[
                    {
                        **valid_domain_record_type(),
                        "semantic_fields": ["/organization", "/name"],
                    }
                ]
            )
        )

        self.assertNotEqual(
            manifest_contract_digest(without), manifest_contract_digest(with_declaration)
        )
        self.assertEqual(
            manifest_contract_digest(with_declaration),
            manifest_contract_digest(equivalent),
        )
        self.assertNotEqual(
            manifest_contract_digest(with_declaration),
            manifest_contract_digest(changed),
        )
        self.assertEqual(
            manifest_contract_payload(with_declaration)["domain_record_types"][0]["record_type_id"],
            "fixture.record.v1",
        )

    def test_manifest_rejects_unknown_or_missing_domain_record_fields(self) -> None:
        unknown = {**valid_domain_record_type(), "handler": "fixture:mutate"}
        missing = valid_domain_record_type()
        missing.pop("record_schema_id")

        for declaration in (unknown, missing):
            with (
                self.subTest(declaration=declaration),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_source_mapping(manifest_data(domain_record_types=[declaration]))

    def test_manifest_rejects_more_than_thirty_two_or_duplicate_types(self) -> None:
        too_many = [
            {
                **valid_domain_record_type(),
                "record_type_id": f"fixture.record_{index}.v1",
                "record_schema_id": f"fixture.record_{index}.schema.v1",
                "stable_brane_type": f"fixture.record_{index}",
                "version_brane_type": f"fixture.record_{index}_version",
                "has_version_relation_type": f"fixture.record_{index}.has_version",
                "version_content_relation_type": f"fixture.record_{index}.has_content",
                "created_event_type": f"fixture.record_{index}.created",
                "replaced_event_type": f"fixture.record_{index}.replaced",
                "tombstoned_event_type": f"fixture.record_{index}.tombstoned",
            }
            for index in range(33)
        ]

        with self.assertRaisesRegex(PluginManifestValidationError, "more than 32"):
            PluginManifest.from_source_mapping(
                manifest_data(domain_record_types=too_many, include_all_type_roles=True)
            )
        with self.assertRaisesRegex(PluginManifestValidationError, "record_type_id"):
            PluginManifest.from_source_mapping(
                manifest_data(
                    domain_record_types=[valid_domain_record_type(), valid_domain_record_type()]
                )
            )

    def test_manifest_requires_distinct_roles_declared_by_same_manifest(self) -> None:
        invalid_declarations = (
            {**valid_domain_record_type(), "version_brane_type": "fixture.record"},
            {
                **valid_domain_record_type(),
                "version_content_relation_type": "fixture.record.has_version",
            },
            {
                **valid_domain_record_type(),
                "replaced_event_type": "fixture.record.created",
            },
            {
                **valid_domain_record_type(),
                "stable_brane_type": "fixture.undeclared",
            },
            {
                **valid_domain_record_type(),
                "has_version_relation_type": "fixture.undeclared_relation",
            },
            {
                **valid_domain_record_type(),
                "created_event_type": "fixture.undeclared_event",
            },
        )

        for declaration in invalid_declarations:
            with (
                self.subTest(declaration=declaration),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_source_mapping(manifest_data(domain_record_types=[declaration]))

    def test_manifest_reuses_closed_capability_contract_schema_language(self) -> None:
        invalid_schemas = (
            {"type": "object", "properties": {}, "required": []},
            {
                "type": "object",
                "properties": {"score": {"type": "number"}},
                "required": ["score"],
                "additionalProperties": False,
            },
            {
                "type": "object",
                "properties": {
                    "tags": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 32},
                        "uniqueItems": True,
                    }
                },
                "required": ["tags"],
                "additionalProperties": False,
            },
            {
                "type": "object",
                "properties": {"api_key": {"type": "string", "maxLength": 64}},
                "required": ["api_key"],
                "additionalProperties": False,
            },
        )

        for schema in invalid_schemas:
            declaration = {**valid_domain_record_type(), "record_schema": schema}
            with self.subTest(schema=schema), self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(manifest_data(domain_record_types=[declaration]))

    def test_manifest_rejects_invalid_or_non_string_selectors(self) -> None:
        invalid_updates = (
            {"display": {"label_field": "name", "summary_fields": ["/organization"]}},
            {"display": {"label_field": "/missing", "summary_fields": []}},
            {"display": {"label_field": "/organization", "summary_fields": []}},
            {"display": {"label_field": "/name", "summary_fields": ["/status"] * 9}},
            {"display": {"label_field": "/name", "summary_fields": ["/status", "/status"]}},
            {"semantic_fields": ["/missing"]},
            {"semantic_fields": ["/name"] * 17},
        )

        for update in invalid_updates:
            declaration = {**valid_domain_record_type(), **update}
            with self.subTest(update=update), self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(manifest_data(domain_record_types=[declaration]))

    def test_activation_allows_empty_entrypoint_for_domain_record_contract_only(self) -> None:
        manifest = PluginManifest.from_mapping(
            manifest_data(domain_record_types=[valid_domain_record_type()])
        )

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(len(manifest.domain_record_types), 1)

    def test_manifest_accepts_only_same_manifest_bounded_record_references(self) -> None:
        account = valid_domain_record_type()
        contact = {
            **valid_domain_record_type(),
            "record_type_id": "fixture.contact.v1",
            "record_schema_id": "fixture.contact.schema.v1",
            "stable_brane_type": "fixture.contact",
            "version_brane_type": "fixture.contact_version",
            "has_version_relation_type": "fixture.contact.has_version",
            "version_content_relation_type": "fixture.contact.has_content",
            "created_event_type": "fixture.contact.created",
            "replaced_event_type": "fixture.contact.replaced",
            "tombstoned_event_type": "fixture.contact.tombstoned",
            "record_schema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "minLength": 1, "maxLength": 160},
                    "account_id": {"type": "string", "minLength": 36, "maxLength": 36},
                },
                "required": ["name", "account_id"],
                "additionalProperties": False,
            },
            "display": {"label_field": "/name", "summary_fields": []},
            "semantic_fields": ["/name"],
            "record_references": [
                {
                    "field": "account_id",
                    "target_record_type_id": "fixture.record.v1",
                    "relation_type": "fixture.contact.belongs_to_account",
                }
            ],
        }
        data = manifest_data(
            domain_record_types=[account, contact],
            include_all_type_roles=True,
        )
        data["relation_types"].append("fixture.contact.belongs_to_account")

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(
            manifest.domain_record_types[1].record_references[0].target_record_type_id,
            "fixture.record.v1",
        )
        invalid_target = {
            **contact,
            "record_references": [
                {
                    **contact["record_references"][0],
                    "target_record_type_id": "fixture.missing.v1",
                }
            ],
        }
        with self.assertRaisesRegex(PluginManifestValidationError, "same manifest"):
            PluginManifest.from_source_mapping(
                {**data, "domain_record_types": [account, invalid_target]}
            )
        selected_reference = {
            **contact,
            "semantic_fields": ["/name", "/account_id"],
        }
        with self.assertRaisesRegex(PluginManifestValidationError, "display or semantic"):
            PluginManifest.from_source_mapping(
                {**data, "domain_record_types": [account, selected_reference]}
            )


def manifest_data(
    *,
    domain_record_types: list[dict[str, object]] | None = None,
    include_all_type_roles: bool = False,
) -> dict[str, object]:
    declarations = [] if domain_record_types is None else domain_record_types
    if include_all_type_roles:
        brane_types = [
            role
            for declaration in declarations
            for role in (
                str(declaration["stable_brane_type"]),
                str(declaration["version_brane_type"]),
            )
        ]
        relation_types = [
            role
            for declaration in declarations
            for role in (
                str(declaration["has_version_relation_type"]),
                str(declaration["version_content_relation_type"]),
            )
        ]
        event_types = [
            role
            for declaration in declarations
            for role in (
                str(declaration["created_event_type"]),
                str(declaration["replaced_event_type"]),
                str(declaration["tombstoned_event_type"]),
            )
        ]
    else:
        brane_types = ["fixture.record", "fixture.record_version"]
        relation_types = ["fixture.record.has_version", "fixture.record.has_content"]
        event_types = [
            "fixture.record.created",
            "fixture.record.replaced",
            "fixture.record.tombstoned",
        ]
    data: dict[str, object] = {
        "id": "ai.branespace.fixture.records",
        "name": "Fixture Records",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": brane_types,
        "relation_types": relation_types,
        "event_types": event_types,
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    if domain_record_types is not None:
        data["domain_record_types"] = domain_record_types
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
                "organization": {"type": "string", "maxLength": 160},
                "status": {"type": "string", "enum": ["active", "inactive"]},
            },
            "required": ["name", "organization", "status"],
            "additionalProperties": False,
        },
        "display": {
            "label_field": "/name",
            "summary_fields": ["/organization"],
        },
        "semantic_fields": ["/name", "/organization"],
    }


if __name__ == "__main__":
    unittest.main()
