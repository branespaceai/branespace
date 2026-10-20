"""Accepted OAuth contract metadata and recipient-race boundaries."""

from __future__ import annotations

import unittest

from tests.architecture.capabilities.test_accepted_agent_tools_adrs import (
    companion,
    json_section,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


class AcceptedOAuthAdrTests(unittest.TestCase):
    def test_oauth_packages_are_metadata_only_fixed_effects(self) -> None:
        for row in json_section(160, "Frozen public package inventory"):
            self.assertEqual(row["steward_plugin_id"], "ai.branespace.core.connections")
            package = row["package"]
            request = package["request_schema"]["schema"]
            response = package["response_schema"]["schema"]
            self.assertEqual(
                set(request["properties"]),
                {
                    "schema_version",
                    "operation_id",
                    "effect_kind",
                    "authority_scope_digest",
                    "operation_seal_digest",
                    "deadline_epoch_ms",
                    "nonce",
                },
            )
            self.assertEqual(
                set(response["properties"]),
                {
                    "schema_version",
                    "operation_id",
                    "outcome",
                    "private_result_commitment_digest",
                    "private_payload_serialized",
                },
            )
            self.assertIs(response["properties"]["private_payload_serialized"]["const"], False)
            self.assertEqual(set(request["required"]), set(request["properties"]))
            self.assertEqual(set(response["required"]), set(response["properties"]))

    def test_recipient_trust_and_credential_races_are_not_hidden(self) -> None:
        text = " ".join(companion(160).split())
        for clause in (
            "authorization_response_iss_parameter_supported=true",
            "resource-indicator",
            "one current record per slot",
            "metadata_discovery",
            "browser_ceremony",
            "No timeout releases an uncertain writer/use fence",
            "no recursive/composed decoding occurs",
            "reconciliation operation cannot upgrade, regenerate, or invent",
        ):
            self.assertTrue(clause in text, clause)
        security = " ".join((REPOSITORY_ROOT / ".github/SECURITY.md").read_text().split())
        self.assertIn("not a confidentiality guarantee", security)
        self.assertIn("Raw plus normalized response admission", security)
