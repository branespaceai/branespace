"""Saved connection coordinates never substitute for live options custody."""

import unittest

from pydantic import ValidationError

from branespace.surfaces.http.features.agents.sequential_presets.function_tool_schemas import (
    FunctionToolOptionResponse,
    FunctionToolSelectionResponse,
)


def remote():
    return {
        "binding_id": "11111111-1111-4111-8111-111111111111",
        "selection_key": "sha256:" + "1" * 64,
        "review_digest": "sha256:" + "2" * 64,
        "tool_scope_digest": "sha256:" + "4" * 64,
        "source_class": "remote_mcp",
        "source_id": "test.source",
        "public_name": "Lookup",
        "public_description": "Read the selected service.",
        "provider_id": "test.provider",
        "projection_id": None,
        "remote_tool_id": "lookup",
        "catalog_operation_id": None,
        "connection_id": "conn_" + "3" * 32,
        "risk_class": "critical",
        "effect_class": "read_only",
        "data_egress_class": "external_provider",
    }


class SavedToolProjectionTests(unittest.TestCase):
    def test_saved_target_accepts_historical_connection_but_never_live_custody(self):
        row = remote() | {"ordinal": 1}
        self.assertEqual(
            FunctionToolSelectionResponse.model_validate(row).connection_id, row["connection_id"]
        )
        # Unavailable historical metadata must leave the saved Profile inspectable.
        self.assertIsNone(
            FunctionToolSelectionResponse.model_validate(
                row | {"connection_id": None}
            ).connection_id
        )
        for changed in (
            {"catalog_operation_id": "22222222-2222-4222-8222-222222222222"},
            {"connection_id": "not-a-connection"},
            {"tool_scope_digest": "invalid"},
            {"projection_id": "typed.projection"},
        ):
            with self.subTest(changed=changed), self.assertRaises(ValidationError):
                FunctionToolSelectionResponse.model_validate(row | changed)

    def test_live_remote_option_still_requires_paired_catalog_origin(self):
        with self.assertRaises(ValidationError):
            FunctionToolOptionResponse.model_validate(remote())
        live = remote() | {"catalog_operation_id": "22222222-2222-4222-8222-222222222222"}
        self.assertEqual(
            FunctionToolOptionResponse.model_validate(live).connection_id, live["connection_id"]
        )
        with self.assertRaises(ValidationError):
            FunctionToolOptionResponse.model_validate(live | {"connection_id": None})

    def test_saved_typed_tool_retains_remote_origin_and_egress_fences(self):
        row = remote() | {
            "ordinal": 1,
            "source_class": "typed_capability",
            "projection_id": "typed.projection",
            "remote_tool_id": None,
        }
        FunctionToolSelectionResponse.model_validate(row)
        for changed in (
            {"catalog_operation_id": "22222222-2222-4222-8222-222222222222"},
            {"data_egress_class": "none"},
        ):
            with self.subTest(changed=changed), self.assertRaises(ValidationError):
                FunctionToolSelectionResponse.model_validate(row | changed)
