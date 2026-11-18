"""Accepted OAuth contract metadata and recipient-race boundaries."""

from __future__ import annotations

import unittest

from tests.architecture.capabilities.test_accepted_agent_tools_adrs import (
    companion,
    json_section,
)
from tests.support.architecture.adr_corpus import adr_records, markdown_section
from tools.repository.repository_paths import REPOSITORY_ROOT


class AcceptedOAuthAdrTests(unittest.TestCase):
    def test_operation_observations_preserve_storage_and_callback_custody(self) -> None:
        records = {number: text for number, _, text in adr_records()}
        storage = " ".join(records["175"].split())
        for clause in (
            "Only detached typed raw facts may outlive a lease",
            "Except for the bounded preparation observations below, "
            "every reuse requires fresh complete protected dependency evidence",
            "projection-only mutations/deletions and other processes",
            "cannot replace rollback-sensitive native mutation",
            "Changed evidence cannot rebase an operation's sealed authority",
            "Schema, trigger, privilege and dynamic-layout structure is audited at startup, "
            "physical connection open and owned maintenance",
            "Supported structural changes use maintenance custody",
            "schema-current revision detects another Core's maintenance",
            "before and after callbacks outside the adapter",
            "an old MVCC snapshot is insufficient",
            "unaffected promoted/Core availability",
            "admitted database-only plugin callbacks retain witnesses",
            "A proven commit followed by denial remains committed",
        ):
            self.assertIn(clause, storage)
        self.assertIn(
            "Amended by ADR-175 on 2026-10-31", markdown_section(records["160"], "Status")
        )

    def test_direct_boundary_schedule_and_refresh_proof_remain_explicit(self) -> None:
        rules = (
            companion(160)
            .split("### Operation-owned observations and fixed transitions (2026-10-31)", 1)[1]
            .split("\nFor typed OAuth invocations only,", 1)[0]
        )
        boundaries = {
            line.split("|")[1].strip()
            for line in rules.splitlines()
            if line.startswith("| ") and not line.startswith(("| Boundary", "| ---"))
        }
        self.assertEqual(
            boundaries,
            {
                "Reservation and provider-context entry",
                "Public endpoint property",
                "Public marker entry before preparation DNS",
                "After preparation DNS and dispatch marker",
                "Transport entry before DNS recheck",
                "After DNS before TLS",
                "After TLS before final DNS recheck",
                "After final DNS before vault access",
                "After vault access before token release",
                "Immediately before authenticated send",
                "After response before raw bytes return",
                "Public raw-response admission",
                "After provider parsing before successful disclosure",
            },
        )
        normalized = " ".join(rules.split())
        for clause in (
            "at its actual statement/snapshot visibility cut",
            "Ordinary grants retain ADR-010 current policy",
            "maintenance-grant revision remains pinned",
            "Agent/MCP owners retain their additional",
            "Candidate eligibility remains independently durable before publication",
            "If that proof does not hold, precommit confirmation remains",
            "Committed receipt and current policy are separate",
            "missing acknowledgement never permits automatic retry or proves abort",
            "the result is not response admission",
            "pure scanner cannot invoke the old invalidation callback inside another writer",
        ):
            self.assertIn(clause, normalized)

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
