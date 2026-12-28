"""Closed v4 disclosure declarations preserve every older view grammar."""

import unittest

from branespace.kernel.domain.capabilities.contract_declarations import CapabilityContractReference
from branespace.kernel.domain.extensions.plugin_views import (
    ViewTypeValidationError,
    parse_view_type_declarations,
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
