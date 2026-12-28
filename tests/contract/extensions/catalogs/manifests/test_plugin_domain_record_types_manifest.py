from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)
from tests.support.extensions.plugin_activation import feature_manifest_data


class PluginDomainRecordTypesManifestTests(unittest.TestCase):
    def test_manifest_rejects_invalid_domain_record_declarations(self) -> None:
        def reject(case: str, declaration: dict[str, object]) -> None:
            with self.subTest(case=case), self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(manifest_data(domain_record_types=[declaration]))

        missing = valid_domain_record_type()
        del missing["record_schema_id"]
        reject("missing schema id", missing)
        for field, value in (
            ("handler", "fixture:mutate"),
            ("version_brane_type", "fixture.record"),
            ("version_content_relation_type", "fixture.record.has_version"),
            ("replaced_event_type", "fixture.record.created"),
            ("stable_brane_type", "fixture.undeclared"),
            ("has_version_relation_type", "fixture.undeclared_relation"),
            ("created_event_type", "fixture.undeclared_event"),
        ):
            reject(field, valid_domain_record_type() | {field: value})

        open_schema = {"type": "object", "properties": {}, "required": []}
        reject("open schema", valid_domain_record_type() | {"record_schema": open_schema})
        for name, spec in (
            ("score", {"type": "number"}),
            (
                "tags",
                {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 32},
                    "uniqueItems": True,
                },
            ),
            ("api_key", {"type": "string", "maxLength": 64}),
        ):
            schema = {
                "type": "object",
                "properties": {name: spec},
                "required": [name],
                "additionalProperties": False,
            }
            reject(name, valid_domain_record_type() | {"record_schema": schema})

        for case, label, summaries in (
            ("relative label", "name", ["/organization"]),
            ("missing label", "/missing", []),
            ("organization label", "/organization", []),
            ("too many summaries", "/name", ["/status"] * 9),
            ("duplicate summary", "/name", ["/status", "/status"]),
        ):
            display = {"label_field": label, "summary_fields": summaries}
            reject(case, valid_domain_record_type() | {"display": display})
        reject(
            "missing semantic field", valid_domain_record_type() | {"semantic_fields": ["/missing"]}
        )
        reject(
            "too many semantic fields",
            valid_domain_record_type() | {"semantic_fields": ["/name"] * 17},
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
    data = feature_manifest_data("ai.branespace.fixture.records")
    data["name"] = "Fixture Records"
    data["brane_types"] = brane_types
    data["relation_types"] = relation_types
    data["event_types"] = event_types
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
