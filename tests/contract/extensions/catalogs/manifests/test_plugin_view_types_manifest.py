from __future__ import annotations

import unittest
from pathlib import Path

from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)


class PluginViewTypesManifestTests(unittest.TestCase):
    def test_v5_resource_grammar_and_authority_are_closed(self):
        declaration = valid_application_view()
        resource = declaration["resources"][0]
        invalid = (
            {"placement": "system.module"},
            {"placement": "contextual"},
            {"worker_access": False},
            {"worker_access": 1},
            {"file_access": ["network"]},
            {"file_access": ["open", "open"]},
            {"file_access": "open"},
            {"resources": [resource, resource]},
            {"resources": [resource | {"path": "web/entries.js"}]},
            {"resources": [resource | {"kind": "module"}]},
            {"resources": [resource | {"path": "../worker.js"}]},
            {"resources": [resource | {"url": "https://example.invalid"}]},
            {"resources": [resource | {"resource_id": "Bad"}]},
            {
                "resources": [
                    {"resource_id": f"r_{n}", "path": f"web/{n}.bin", "kind": "data"}
                    for n in range(33)
                ]
            },
        )
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(manifest_data(view_types=[declaration | change]))

    def test_v5_resource_paths_must_be_in_the_exact_runtime_artifact_set(self):
        with self.assertRaisesRegex(PluginManifestValidationError, "runtime_artifacts"):
            PluginManifest.from_source_mapping(manifest_data(view_types=[valid_application_view()]))

    def test_manifest_rejects_invalid_view_declarations(self) -> None:
        def reject(case: str, declaration: dict[str, object]) -> None:
            with self.subTest(case=case), self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(manifest_data(view_types=[declaration]))

        reject("unknown field", valid_view_type() | {"route": "/entries"})
        missing_script = valid_view_type()
        del missing_script["script_path"]
        reject("missing script", missing_script)

        for case, entries in (
            (
                "unknown access field",
                [valid_record_access() | {"operations": ["query"], "permission": "all"}],
            ),
            ("missing operations", [{"record_type_id": "fixture.entry.v1"}]),
            (
                "too many records",
                [
                    {"record_type_id": f"fixture.entry_{index}.v1", "operations": ["query"]}
                    for index in range(9)
                ],
            ),
            ("duplicate record", [valid_record_access(), valid_record_access()]),
            ("empty operations", [valid_record_access() | {"operations": []}]),
            ("duplicate operation", [valid_record_access() | {"operations": ["query", "query"]}]),
            ("unknown operation", [valid_record_access() | {"operations": ["mutate"]}]),
        ):
            reject(case, valid_view_type() | {"record_access": entries})

        reject("undeclared script", valid_view_type() | {"script_path": "web/missing.js"})
        reject("undeclared style", valid_view_type() | {"style_path": "web/missing.css"})
        reject("style equals script", valid_view_type() | {"style_path": "web/entries.js"})
        reject("null style", valid_view_type() | {"style_path": None})
        reject("long title", valid_view_type() | {"title": "x" * 129})
        reject("long description", valid_view_type() | {"description": "x" * 1_025})
        reject("padded title", valid_view_type() | {"title": " Padded "})
        reject("multiline description", valid_view_type() | {"description": "line one\nline two"})


BOARD_FIXTURE = Path(__file__).resolve().parents[4] / "fixtures/workspace_apps/board"


def valid_application_view():
    return {
        "view_type_id": "fixture.application.v1",
        "title": "Editor",
        "description": "Edit a scene.",
        "script_path": "web/entries.js",
        "record_access": [],
        "bridge_version": 5,
        "file_access": ["save", "open", "export"],
        "worker_access": True,
        "resources": [
            {"resource_id": "mesh", "path": "web/mesh.bin", "kind": "data"},
            {"resource_id": "compute", "path": "web/compute.js", "kind": "worker"},
        ],
    }


def manifest_data(
    *,
    view_types: list[dict[str, object]] | None = None,
    presentations: list[dict[str, object]] | None = None,
    runtime_artifacts: list[str] | None = None,
) -> dict[str, object]:
    data: dict[str, object] = {
        "id": "ai.branespace.fixture.views",
        "name": "Fixture Views",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": ["fixture.entry", "fixture.entry_version"],
        "relation_types": ["fixture.entry.has_version", "fixture.entry.has_content"],
        "event_types": [
            "fixture.entry.created",
            "fixture.entry.replaced",
            "fixture.entry.tombstoned",
        ],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "domain_record_types": [valid_domain_record_type()],
        "domain_record_presentations": (
            valid_presentations() if presentations is None else presentations
        ),
    }
    if view_types is not None:
        data["view_types"] = view_types
        if view_types or runtime_artifacts is not None:
            data["runtime_artifacts"] = (
                ["web/entries.js", "web/entries.css"]
                if runtime_artifacts is None
                else runtime_artifacts
            )
    elif runtime_artifacts is not None:
        data["runtime_artifacts"] = runtime_artifacts
    return data


def valid_domain_record_type() -> dict[str, object]:
    return {
        "record_type_id": "fixture.entry.v1",
        "stable_brane_type": "fixture.entry",
        "version_brane_type": "fixture.entry_version",
        "has_version_relation_type": "fixture.entry.has_version",
        "version_content_relation_type": "fixture.entry.has_content",
        "created_event_type": "fixture.entry.created",
        "replaced_event_type": "fixture.entry.replaced",
        "tombstoned_event_type": "fixture.entry.tombstoned",
        "record_schema_id": "fixture.entry.schema.v1",
        "record_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1, "maxLength": 160},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        "display": {"label_field": "/name", "summary_fields": []},
        "semantic_fields": ["/name"],
    }


def valid_presentations() -> list[dict[str, object]]:
    field = {"name": "name", "label": "Name", "control": "text"}
    return [
        {
            "id": "fixture.entry.presentation.create.v1",
            "domain_record_type_id": "fixture.entry.v1",
            "operation": "create",
            "title": "Create entry",
            "description": "Create one entry.",
            "fields": [field],
            "action_label": "Create entry",
        },
        {
            "id": "fixture.entry.presentation.read.v1",
            "domain_record_type_id": "fixture.entry.v1",
            "operation": "read",
            "title": "Entry details",
            "description": "Review one entry.",
            "fields": [field],
        },
        {
            "id": "fixture.entry.presentation.update.v1",
            "domain_record_type_id": "fixture.entry.v1",
            "operation": "update",
            "title": "Update entry",
            "description": "Replace one entry.",
            "fields": [field],
            "action_label": "Save entry",
        },
        {
            "id": "fixture.entry.presentation.delete.v1",
            "domain_record_type_id": "fixture.entry.v1",
            "operation": "delete",
            "title": "Remove entry",
            "description": "Remove one entry from active results.",
            "action_label": "Remove entry",
            "confirmation": "Remove this entry from active results?",
        },
    ]


def valid_operations() -> list[str]:
    return ["query", "read", "present_create", "present_update", "present_delete"]


def valid_record_access() -> dict[str, object]:
    return {
        "record_type_id": "fixture.entry.v1",
        "operations": valid_operations(),
    }


def valid_view_type() -> dict[str, object]:
    return {
        "view_type_id": "fixture.entries.view.v1",
        "title": "Fixture entries",
        "description": "Browse entries and open trusted record forms.",
        "script_path": "web/entries.js",
        "style_path": "web/entries.css",
        "record_access": [valid_record_access()],
    }


if __name__ == "__main__":
    unittest.main()
