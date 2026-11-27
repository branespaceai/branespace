from __future__ import annotations

import json
import unittest
from pathlib import Path

from branespace.kernel.domain.extensions.plugin_views import ViewRecordOperation
from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.services.extensions.plugins.activation import (
    manifest_contract_digest,
    manifest_contract_payload,
)


class PluginViewTypesManifestTests(unittest.TestCase):
    def test_file_preview_has_exact_digest_bound_type_and_no_other_access(self):
        subject = dict(
            kind="file_version",
            media_type="application/x-scene",
            extensions=[".scene"],
            magic="SCENE",
            max_bytes=16777216,
        )
        view = valid_view_type() | dict(
            bridge_version=7,
            placement="contextual",
            operation_access=[],
            record_access=[],
            subject_access=[subject],
        )

        def parse(**changes):
            return PluginManifest.from_source_mapping(manifest_data(view_types=[view | changes]))

        original = parse()
        self.assertEqual(original.view_types[0].subject_access[0].manifest_value(), subject)
        for change in (
            dict(media_type="application/json"),
            dict(magic="other"),
            dict(max_bytes=300),
            dict(extensions=[".cutroom.json"]),
        ):
            with self.subTest(change=change):
                self.assertNotEqual(
                    manifest_contract_digest(original),
                    manifest_contract_digest(parse(subject_access=[subject | change])),
                )
        for change in (
            dict(placement="workspace"),
            dict(bridge_version=3),
            dict(subject_access=[]),
            dict(subject_access=[subject, subject]),
            dict(record_access=[valid_record_access()]),
            dict(worker_access=True),
            dict(file_access=["save"]),
            dict(resources=[]),
            dict(agent_access={}),
            *(
                dict(subject_access=[subject | field])
                for field in (
                    dict(magic=""),
                    dict(max_bytes=16777217),
                    dict(extensions=["*.scene"]),
                    dict(media_type="image/*"),
                    dict(path="/tmp/file"),
                    dict(max_bytes=True),
                )
            ),
        ):
            with self.subTest(change=change), self.assertRaises(PluginManifestValidationError):
                parse(**change)

    def test_app_contracts_have_portable_object_schemas_and_can_acknowledge_a_preview(self):
        view = valid_view_type() | {
            "bridge_version": 6,
            "agent_access": {"describe": "board.inspect.v1", "propose": "board.preview.v1"},
        }
        changes = (
            (0, "request_schema", {"type": "integer"}),
            (0, "response_schema", {"type": "array", "items": {"type": "string"}}),
            (
                1,
                "response_schema",
                {
                    "type": "object",
                    "properties": {"status": {"type": "string", "const": "saved"}},
                    "required": ["status"],
                    "additionalProperties": False,
                },
            ),
        )
        for target, field, schema in changes:
            data = manifest_data(view_types=[view])
            data["capabilities"]["contracts"] = board_contracts()
            data["capabilities"]["contracts"][target][field]["schema"] = schema
            with self.subTest(field=field), self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(data)

    def test_agent_access_requires_two_distinct_same_manifest_contracts_on_v6(self):
        view = valid_view_type() | {
            "bridge_version": 6,
            "agent_access": {"describe": "board.inspect.v1", "propose": "board.preview.v1"},
        }

        def parse(candidate):
            data = manifest_data(view_types=[candidate])
            data["capabilities"]["contracts"] = board_contracts()
            return PluginManifest.from_source_mapping(data)

        manifest = parse(view)
        self.assertEqual(
            manifest_contract_payload(manifest)["view_types"][0]["agent_access"],
            view["agent_access"],
        )
        for change in (
            {"bridge_version": 5},
            {"placement": "contextual"},
            {"agent_access": None},
            {"agent_access": {"describe": "board.inspect.v1"}},
            {"agent_access": {**view["agent_access"], "apply": "board.preview.v1"}},
            {"agent_access": {**view["agent_access"], "describe": "board.preview.v1"}},
            {"agent_access": {**view["agent_access"], "describe": "other.inspect.v1"}},
            {"agent_access": {**view["agent_access"], "describe": "bad/id"}},
        ):
            with self.subTest(change=change), self.assertRaises(PluginManifestValidationError):
                parse(view | change)

    def test_v5_resources_and_file_rights_are_normalized_and_digest_bound(self):
        declaration = valid_application_view()
        paths = ["web/entries.js", "web/mesh.bin", "web/compute.js"]
        first = PluginManifest.from_mapping(
            manifest_data(view_types=[declaration], runtime_artifacts=paths)
        )
        value = manifest_contract_payload(first)["view_types"][0]
        self.assertEqual(value["file_access"], ["export", "open", "save"])
        self.assertTrue(value["worker_access"])
        self.assertEqual([r["resource_id"] for r in value["resources"]], ["compute", "mesh"])
        reordered = dict(
            declaration,
            resources=list(reversed(declaration["resources"])),
            file_access=["export", "save", "open"],
        )
        second = PluginManifest.from_mapping(
            manifest_data(view_types=[reordered], runtime_artifacts=paths)
        )
        self.assertEqual(manifest_contract_digest(first), manifest_contract_digest(second))
        for change in ({"file_access": ["open"]}, {"resources": declaration["resources"][:1]}):
            changed = PluginManifest.from_source_mapping(
                manifest_data(view_types=[declaration | change], runtime_artifacts=paths)
            )
            self.assertNotEqual(manifest_contract_digest(first), manifest_contract_digest(changed))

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

    def test_legacy_views_reject_even_empty_v5_fields_and_v5_defaults_are_explicit(self):
        for field, value in (("file_access", []), ("worker_access", False), ("resources", [])):
            for declaration in (
                valid_view_type(),
                valid_view_type() | {"bridge_version": 2},
                contextual_view_type(),
            ):
                with (
                    self.subTest(field=field, declaration=declaration),
                    self.assertRaises(PluginManifestValidationError),
                ):
                    PluginManifest.from_source_mapping(
                        manifest_data(view_types=[declaration | {field: value}])
                    )
        declaration = valid_view_type() | {"bridge_version": 5}
        parsed = PluginManifest.from_source_mapping(manifest_data(view_types=[declaration]))
        value = manifest_contract_payload(parsed)["view_types"][0]
        self.assertEqual(value["file_access"], [])
        self.assertEqual(value["resources"], [])
        self.assertFalse(value["worker_access"])

    def test_source_manifest_accepts_closed_view_type(self) -> None:
        manifest = PluginManifest.from_source_mapping(manifest_data(view_types=[valid_view_type()]))

        self.assertEqual(len(manifest.view_types), 1)
        declaration = manifest.view_types[0]
        self.assertEqual(declaration.view_type_id, "fixture.entries.view.v1")
        self.assertEqual(declaration.script_path, "web/entries.js")
        self.assertEqual(declaration.style_path, "web/entries.css")
        self.assertEqual(
            declaration.record_access[0].operations,
            tuple(ViewRecordOperation(operation) for operation in valid_operations()),
        )

    def test_manifest_allows_omitted_or_explicit_empty_family(self) -> None:
        omitted = PluginManifest.from_source_mapping(manifest_data())
        explicit = PluginManifest.from_source_mapping(manifest_data(view_types=[]))

        self.assertEqual(omitted.view_types, ())
        self.assertEqual(explicit.view_types, ())
        self.assertNotIn("view_types", manifest_contract_payload(omitted))
        self.assertNotIn("view_types", manifest_contract_payload(explicit))
        self.assertEqual(manifest_contract_digest(omitted), manifest_contract_digest(explicit))

    def test_view_family_is_bound_into_manifest_digest_with_normalized_access(self) -> None:
        without = PluginManifest.from_source_mapping(manifest_data())
        with_view = PluginManifest.from_source_mapping(
            manifest_data(view_types=[valid_view_type()])
        )
        reordered_value = valid_view_type()
        reordered_value["record_access"] = [
            {
                "record_type_id": "fixture.entry.v1",
                "operations": list(reversed(valid_operations())),
            }
        ]
        reordered = PluginManifest.from_source_mapping(manifest_data(view_types=[reordered_value]))
        changed_value = valid_view_type()
        changed_value["title"] = "Entry workspace"
        changed = PluginManifest.from_source_mapping(manifest_data(view_types=[changed_value]))

        payload = manifest_contract_payload(with_view)["view_types"][0]
        self.assertEqual(payload["view_type_id"], "fixture.entries.view.v1")
        self.assertEqual(payload["record_access"][0]["operations"], valid_operations())
        self.assertNotEqual(manifest_contract_digest(without), manifest_contract_digest(with_view))
        self.assertEqual(manifest_contract_digest(with_view), manifest_contract_digest(reordered))
        self.assertNotEqual(manifest_contract_digest(with_view), manifest_contract_digest(changed))

    def test_manifest_rejects_unknown_or_missing_closed_fields(self) -> None:
        unknown_view = {**valid_view_type(), "route": "/entries"}
        missing_view = valid_view_type()
        missing_view.pop("script_path")
        unknown_access = valid_view_type()
        unknown_access["record_access"] = [
            {
                "record_type_id": "fixture.entry.v1",
                "operations": ["query"],
                "permission": "all",
            }
        ]
        missing_access = valid_view_type()
        missing_access["record_access"] = [{"record_type_id": "fixture.entry.v1"}]

        for declaration in (unknown_view, missing_view, unknown_access, missing_access):
            with (
                self.subTest(declaration=declaration),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_source_mapping(manifest_data(view_types=[declaration]))

    def test_manifest_bounds_and_uniquely_identifies_view_types(self) -> None:
        too_many = [
            {
                **valid_view_type(),
                "view_type_id": f"fixture.entries.view_{index}.v1",
            }
            for index in range(17)
        ]

        with self.assertRaisesRegex(PluginManifestValidationError, "more than 16"):
            PluginManifest.from_source_mapping(manifest_data(view_types=too_many))
        with self.assertRaisesRegex(PluginManifestValidationError, "view_type_id"):
            PluginManifest.from_source_mapping(
                manifest_data(view_types=[valid_view_type(), valid_view_type()])
            )

    def test_manifest_rejects_invalid_record_access_lists(self) -> None:
        invalid_access_lists = (
            [
                {
                    "record_type_id": f"fixture.entry_{index}.v1",
                    "operations": ["query"],
                }
                for index in range(9)
            ],
            [valid_record_access(), valid_record_access()],
            [{"record_type_id": "fixture.entry.v1", "operations": []}],
            [
                {
                    "record_type_id": "fixture.entry.v1",
                    "operations": ["query", "query"],
                }
            ],
            [
                {
                    "record_type_id": "fixture.entry.v1",
                    "operations": ["mutate"],
                }
            ],
        )

        for record_access in invalid_access_lists:
            declaration = {**valid_view_type(), "record_access": record_access}
            with (
                self.subTest(record_access=record_access),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_source_mapping(manifest_data(view_types=[declaration]))

    def test_record_access_must_reference_same_manifest_record_type(self) -> None:
        declaration = valid_view_type()
        declaration["record_access"] = [
            {"record_type_id": "fixture.unknown.v1", "operations": ["query"]}
        ]

        with self.assertRaisesRegex(PluginManifestValidationError, "same manifest"):
            PluginManifest.from_source_mapping(manifest_data(view_types=[declaration]))

    def test_present_access_requires_matching_same_manifest_presentation(self) -> None:
        pairs = (
            ("present_create", "create"),
            ("present_update", "update"),
            ("present_delete", "delete"),
        )

        for access_operation, presentation_operation in pairs:
            declaration = valid_view_type()
            declaration["record_access"] = [
                {
                    "record_type_id": "fixture.entry.v1",
                    "operations": [access_operation],
                }
            ]
            presentations = [
                item
                for item in valid_presentations()
                if item["operation"] != presentation_operation
            ]
            with (
                self.subTest(operation=access_operation),
                self.assertRaisesRegex(PluginManifestValidationError, "matching same-manifest"),
            ):
                PluginManifest.from_source_mapping(
                    manifest_data(
                        view_types=[declaration],
                        presentations=presentations,
                    )
                )

    def test_query_and_read_access_do_not_require_presentations(self) -> None:
        declaration = valid_view_type()
        declaration["record_access"] = [
            {
                "record_type_id": "fixture.entry.v1",
                "operations": ["query", "read"],
            }
        ]

        manifest = PluginManifest.from_source_mapping(
            manifest_data(view_types=[declaration], presentations=[])
        )

        self.assertEqual(
            manifest.view_types[0].record_access[0].operations,
            (ViewRecordOperation.QUERY, ViewRecordOperation.READ),
        )

    def test_contextual_subject_and_proposal_do_not_require_crud_presentations(self) -> None:
        manifest = PluginManifest.from_source_mapping(
            manifest_data(view_types=[contextual_view_type()], presentations=[])
        )

        declaration = manifest.view_types[0]
        self.assertEqual(declaration.bridge_version, 3)
        self.assertEqual(declaration.placement, "contextual")
        self.assertEqual(declaration.subject_access[0].kind, "domain_record")
        self.assertEqual(declaration.subject_access[0].record_type_id, "fixture.entry.v1")
        value = manifest_contract_payload(manifest)["view_types"][0]
        self.assertEqual(value["subject_access"], contextual_view_type()["subject_access"])
        self.assertEqual(value["operation_access"], [])
        self.assertEqual(value["record_access"][0]["operations"], ["read", "propose_update"])

    def test_contextual_subject_access_is_closed_owned_bounded_and_readable(self) -> None:
        invalid_subjects = (
            [],
            [{"kind": "brane", "record_type_id": "fixture.entry.v1"}],
            [{"kind": "domain_record", "record_type_id": "foreign.entry.v1"}],
            [{"kind": "domain_record", "record_type_id": "fixture.entry.v1", "route": "/api"}],
            [{"record_type_id": "fixture.entry.v1"}],
            [{"kind": "domain_record", "record_type_id": "fixture.entry.v1"}] * 2,
            [
                {"kind": "domain_record", "record_type_id": f"fixture.entry_{index}.v1"}
                for index in range(9)
            ],
        )
        for subjects in invalid_subjects:
            declaration = contextual_view_type() | {"subject_access": subjects}
            with self.subTest(subjects=subjects), self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(manifest_data(view_types=[declaration]))
        for operations in (
            [],
            ["query"],
            ["propose_update"],
            ["read", "query"],
            ["read", "present_create"],
            ["read", "present_update"],
            ["read", "present_delete"],
        ):
            declaration = contextual_view_type() | {
                "record_access": [{"record_type_id": "fixture.entry.v1", "operations": operations}]
            }
            with (
                self.subTest(operations=operations),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_source_mapping(manifest_data(view_types=[declaration]))

    def test_contextual_profile_cannot_widen_legacy_view_grammars(self) -> None:
        invalid_declarations = [
            valid_view_type() | {"subject_access": []},
            valid_view_type() | {"record_access": contextual_view_type()["record_access"]},
            contextual_view_type() | {"bridge_version": 2},
            contextual_view_type() | {"placement": "workspace"},
            contextual_view_type() | {"placement": "system.module"},
        ]
        v2 = valid_view_type() | {"bridge_version": 2, "placement": "workspace"}
        invalid_declarations.extend(
            (
                v2 | {"subject_access": []},
                v2 | {"record_access": contextual_view_type()["record_access"]},
            )
        )
        for declaration in invalid_declarations:
            with (
                self.subTest(declaration=declaration),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_source_mapping(manifest_data(view_types=[declaration]))

    def test_contextual_subject_cannot_claim_a_foreign_plugin_record(self) -> None:
        declaration = contextual_view_type() | {
            "subject_access": [{"kind": "domain_record", "record_type_id": "foreign.entry.v1"}],
            "record_access": [{"record_type_id": "foreign.entry.v1", "operations": ["read"]}],
        }
        with self.assertRaisesRegex(PluginManifestValidationError, "same manifest"):
            PluginManifest.from_source_mapping(manifest_data(view_types=[declaration]))

    def test_contextual_record_access_cannot_name_an_unbound_record_type(self) -> None:
        data = manifest_data(view_types=[contextual_view_type()])
        other = {
            key: value.replace("fixture.entry", "fixture.other")
            if isinstance(value, str)
            else value
            for key, value in valid_domain_record_type().items()
        }
        data["domain_record_types"].append(other)
        for field in ("brane_types", "relation_types", "event_types"):
            data[field].extend(
                item.replace("fixture.entry", "fixture.other") for item in data[field][:]
            )

        for operations in (["read"], ["read", "propose_update"]):
            declaration = contextual_view_type()
            declaration["record_access"].append(
                {"record_type_id": "fixture.other.v1", "operations": operations}
            )
            with (
                self.subTest(operations=operations),
                self.assertRaisesRegex(PluginManifestValidationError, "subject"),
            ):
                PluginManifest.from_source_mapping(data | {"view_types": [declaration]})

    def test_asset_paths_must_name_distinct_declared_runtime_artifacts(self) -> None:
        invalid_values = (
            {**valid_view_type(), "script_path": "web/missing.js"},
            {**valid_view_type(), "style_path": "web/missing.css"},
            {**valid_view_type(), "style_path": "web/entries.js"},
            {**valid_view_type(), "style_path": None},
        )

        for declaration in invalid_values:
            with (
                self.subTest(declaration=declaration),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_source_mapping(manifest_data(view_types=[declaration]))

    def test_style_asset_is_optional(self) -> None:
        declaration = valid_view_type()
        declaration.pop("style_path")

        manifest = PluginManifest.from_mapping(
            manifest_data(
                view_types=[declaration],
                runtime_artifacts=["web/entries.js"],
            )
        )

        self.assertIsNone(manifest.view_types[0].style_path)
        self.assertNotIn(
            "style_path",
            manifest_contract_payload(manifest)["view_types"][0],
        )

    def test_manifest_bounds_plain_text(self) -> None:
        invalid_values = (
            {**valid_view_type(), "title": "x" * 129},
            {**valid_view_type(), "description": "x" * 1_025},
            {**valid_view_type(), "title": " Padded "},
            {**valid_view_type(), "description": "line one\nline two"},
        )

        for declaration in invalid_values:
            with (
                self.subTest(declaration=declaration),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_source_mapping(manifest_data(view_types=[declaration]))

    def test_activation_allows_empty_entrypoint_only_for_exact_view_asset_set(self) -> None:
        manifest = PluginManifest.from_mapping(manifest_data(view_types=[valid_view_type()]))

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(len(manifest.view_types), 1)

        with self.assertRaisesRegex(PluginManifestValidationError, "entrypoints"):
            PluginManifest.from_mapping(
                manifest_data(
                    view_types=[valid_view_type()],
                    runtime_artifacts=[
                        "web/entries.js",
                        "web/entries.css",
                        "runtime.py",
                    ],
                )
            )


BOARD_FIXTURE = Path(__file__).resolve().parents[4] / "fixtures/workspace_apps/board"


def board_contracts():
    return json.loads((BOARD_FIXTURE / "plugin.json").read_text())["capabilities"]["contracts"]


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


def contextual_view_type() -> dict[str, object]:
    return valid_view_type() | {
        "view_type_id": "fixture.contextual.view.v1",
        "bridge_version": 3,
        "placement": "contextual",
        "subject_access": [{"kind": "domain_record", "record_type_id": "fixture.entry.v1"}],
        "record_access": [
            {"record_type_id": "fixture.entry.v1", "operations": ["read", "propose_update"]}
        ],
        "operation_access": [],
    }


if __name__ == "__main__":
    unittest.main()
