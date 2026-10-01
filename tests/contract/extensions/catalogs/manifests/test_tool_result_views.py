"""Closed v4 disclosure declarations preserve every older view grammar."""

import unittest

from branespace.kernel.domain.capabilities.contract_declarations import CapabilityContractReference
from branespace.kernel.domain.extensions.plugin_views import (
    ViewTypeValidationError,
    parse_view_type_declarations,
    view_type_declaration_manifest_value,
)

PLUGIN = "ai.example.tools"
REFERENCE = CapabilityContractReference(PLUGIN, "example.query.v1", "sha256:" + "a" * 64)


def declaration():
    return dict(
        view_type_id="example.query.view.v1",
        title="Query chart",
        description="Bounded result chart.",
        script_path="web/query.js",
        record_access=[],
        operation_access=[],
        bridge_version=4,
        placement="contextual",
        tool_result_access=dict(
            provider_id=PLUGIN + ".query",
            capability_name="example.query",
            response_field="presentation_json",
            contract_reference=dict(
                steward_plugin_id=PLUGIN,
                contract_id=REFERENCE.contract_id,
                contract_digest=REFERENCE.contract_digest,
            ),
        ),
    )


def parse(value, **changes):
    options = dict(
        domain_record_types=(),
        domain_record_presentations=(),
        runtime_artifacts=("web/query.js",),
        plugin_id=PLUGIN,
        provided_contracts={"example.query": (REFERENCE,)},
    )
    return parse_view_type_declarations([value], **(options | changes))[0]


class ToolResultViewDeclarationTests(unittest.TestCase):
    def test_exact_local_declaration_round_trips_and_needs_no_crud_type(self):
        value = declaration()
        parsed = parse(value)
        self.assertEqual(parsed.bridge_version, 4)
        self.assertEqual(view_type_declaration_manifest_value(parsed), value)

    def test_readonly_profile_cannot_mix_subjects_operations_or_other_versions(self):
        for change in (
            {"bridge_version": 3},
            {"bridge_version": 2},
            {"placement": "workspace"},
            {"subject_access": []},
            {"tool_result_access": None},
            {"record_access": [{"record_type_id": "example.record.v1", "operations": ["read"]}]},
            {
                "operation_access": [
                    {
                        "operation_id": "query",
                        **{
                            k: v
                            for k, v in declaration()["tool_result_access"].items()
                            if k != "response_field"
                        },
                    }
                ]
            },
        ):
            with self.subTest(change=change), self.assertRaises(ViewTypeValidationError):
                parse(declaration() | change)

    def test_exact_same_plugin_provided_contract_and_closed_response_selector(self):
        for change in (
            {"provider_id": "ai.other.query"},
            {"response_field": "payload.rows[0]"},
            {"extra": True},
            {
                "contract_reference": {
                    "steward_plugin_id": "ai.other",
                    "contract_id": "example.query.v1",
                    "contract_digest": REFERENCE.contract_digest,
                }
            },
        ):
            value = declaration()
            value["tool_result_access"].update(change)
            with self.subTest(change=change), self.assertRaises(ViewTypeValidationError):
                parse(value)
        with self.assertRaises(ViewTypeValidationError):
            parse(declaration(), provided_contracts={})
