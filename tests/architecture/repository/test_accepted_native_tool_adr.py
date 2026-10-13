from __future__ import annotations

import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    legacy_records,
    markdown_section,
)


class AcceptedNativeToolAdrTests(unittest.TestCase):
    def test_adr_148_is_accepted_closed_and_reciprocal(self) -> None:
        path = (
            ADR_DIRECTORY
            / "decisions/agents/ADR-148-explicit-native-image-generation-and-web-search-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        normalized = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(
            adr_declared_amendment_targets(adr),
            {"004", "071", "079", "081", "123", "131", "135", "144", "146", "147"},
        )
        self.assertNotIn("Normative companion:", markdown_section(adr, "Status"))
        self.assertLessEqual(len(adr.splitlines()), 300)

        required_clauses = (
            "`image.generate.v1`",
            "`image.generate.v2`",
            "`web.search.v1`",
            "`data_base64_chunks`",
            "at most 8,388,608 bytes",
            "1024 by 1024 pixels",
            "There is no `provider.tool`, `tool.invoke`",
            "An `image.generate` grant cannot authorize Web search",
            "agent.run.sequential.conversation_tools_trusted_host.v2",
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v2",
            "agent.run.sequential.conversation_tools_trusted_host.v3",
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v3",
            "agent.run.sequential.conversation_tools_trusted_host.v4",
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v4",
            "agent.run.semantics.sequential.conversation_tools_trusted_host.v4",
            "agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v5",
            "agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v4",
            "agent.run.request.sequential_conversation.v2",
            "agent.run.request.sequential_conversation_contextual.v3",
            "agent.run.request.sequential_conversation_contextual.v2",
            "agent.run.composition_preset.sequential_trusted_host.v4",
            "generic `agent.run.sequential.trusted_host.v1`",
            "conversation-v1 pair",
            "agent.run.image_generation_provider",
            "agent.run.web_search_provider",
            "An account model listing proves only",
            "one explicit positive integer action budget",
            "validated provider-owned settings, with a declared default and finite range",
            "not proof of provider-side cost enforcement",
            "preserve a fully completed, validated answer",
            "action records exceed the requested budget",
            "closed numeric diagnostics and host correlation",
            "at least one completed native Web action",
            "Known unsuccessful or unfinished action records are excluded from source collection",
            "their statuses remain unchanged",
            "Unknown or malformed statuses fail validation",
            "Missing answers, transport timeouts and incomplete response envelopes still fail",
            "An overrun authorizes no automatic retry, extra request or budget extension",
            "intermediate events and partial payloads do not cross",
            "Only the safe display name, media type, size, and digest cross",
            "Search Results Are Bounded Untrusted Evidence",
            "perform no automatic retry",
            "absent from live source registration",
            "separate read-only validator",
            "compare-and-swap replaces the managed record and default through canonical events",
            "Observed Compatibility Without Model-Name Allowlists",
            "V2 separates `available`, `unverified` and `unavailable`; v1 keeps its closed vocabulary",
            "explicit consent naming provider, model and capability",
            "disclosing fixed synthetic content and possible charges",
            "Kernel policy admits only registered high-risk image/search providers",
            "without synthetic plugin grants",
            "consumes one durable operation reservation before the typed provider membrane",
            "Duplicate identities never dispatch again",
            "unsettled reservations remain outcome-unknown across restart",
            "actual native tool execution, not merely HTTP/text success",
            "Only metadata-only terminal receipts persist",
            "connection binding digest and lifecycle event revision",
            "fixed test-template digest",
            "Canonical facts validate unchanged receipts across restart",
            "Transient failure neither proves unsupported status nor revokes older compatible evidence",
            "Explicit `unavailable` provider metadata always wins",
            "Catalogs remain transient",
            "Local receipt inspection repeats no network discovery or paid probes",
            "Unverified pairs admit only the explicit synthetic check above",
        )
        for clause in required_clauses:
            with self.subTest(clause=clause):
                self.assertIn(clause, normalized)
        self.assertNotIn("perform at most eight provider-internal", normalized)

        reciprocal = {
            "004": "`image_generate_v2` leaf",
            "071": "`image.generate.v2` contract current",
            "079": "`image.generate.authority_scope.v2`",
            "081": "fixes image dimensions at 1024 by 1024 pixels",
            "123": "text-v4/contextual-v5 pair",
            "131": "v1 compatibility does not imply v2 compatibility",
            "135": "conversation text-v4 and contextual-v5 execution profiles",
            "144": "current `image.generate.v2` admits one chunked image",
            "146": "current text-v4/contextual-v5 execution-profile mapping",
            "147": "select the text-v4/contextual-v5 pair",
        }
        records = {number: contents for number, _, contents in adr_records()}
        for number, clause in reciprocal.items():
            with self.subTest(number=number):
                self.assertIn("Amended by ADR-148 on 2026-08-29", records[number])
                self.assertIn(clause, " ".join(records[number].split()))
        self.assertIn("ADR-148's owner-approved 2026-10-03", records["081"])
        self.assertIn("Current amendment metadata (owner-approved", records["159"])
        self.assertIn(
            "| 2026-10-03, ADR-148 | Separate configurable Web request budget from result validation.",
            records["159"],
        )

    def test_register_and_security_policy_name_the_closed_boundary(self) -> None:
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        legacy = (ADR_DIRECTORY / "LEGACY-MAP.md").read_text(encoding="utf-8")
        security = (ADR_DIRECTORY.parent.parent / ".github/SECURITY.md").read_text(encoding="utf-8")

        self.assertIn("ADR-147 -> ADR-148", register)
        self.assertIn("ADR-148's owner-approved 2026-10-03 Web-budget amendment", register)
        self.assertIn("Fully completed, validated answers remain usable", security)
        self.assertIn("its status is not rewritten", security)
        self.assertIn("all-actions-completed", register)
        self.assertIn("another request, automatic retry, wider grant or budget extension", security)
        reserved = {int(number) for number, _, _ in adr_records()}
        reserved.update(int(number) for number, _, _, _ in legacy_records())
        next_number = max(reserved) + 1
        next_clause = f"The next eligible number is `{next_number}`"
        self.assertIn(next_clause, " ".join(register.split()))
        self.assertIn(next_clause, " ".join(legacy.split()))
        self.assertIn("not hidden `model.infer` tools", security)
        self.assertIn("untrusted external evidence", " ".join(security.split()))
        self.assertIn("image.generate.v2", security)
        self.assertIn("conversation_tools_trusted_host.v4", security)
        self.assertIn("conversation_contextual_tools_trusted_host.v5", security)
        self.assertIn("request-schema-v2/v3", security)
        self.assertIn(
            "generic sequential/contextual v1 packages remain live",
            " ".join(security.split()),
        )
        self.assertIn(
            "| `agent.run.sequential.conversation_trusted_host.v1` "
            "| Reserved historical contract/execution profile | ADR-148 |",
            legacy,
        )
        self.assertIn(
            "| `agent.run.request.sequential_conversation_contextual.v1` "
            "| Reserved historical request schema | ADR-148 |",
            legacy,
        )
        self.assertIn(
            "| `agent.run.sequential.conversation_tools_trusted_host.v2` "
            "| Reserved historical contract/execution profile | ADR-148 |",
            legacy,
        )
        self.assertIn(
            "| `agent.run.sequential.conversation_contextual_tools_trusted_host.v3` "
            "| Reserved historical contract/execution profile | ADR-148 |",
            legacy,
        )
        self.assertIn(
            "| `agent.run.sequential.conversation_contextual_tools_trusted_host.v4` "
            "| Reserved historical contract/execution profile | ADR-148 |",
            legacy,
        )
        self.assertIn(
            "| `agent.run.composition_preset.sequential_trusted_host.v2` "
            "| Reserved historical preset family | ADR-148 |",
            legacy,
        )
        self.assertIn(
            "| `agent.run.composition_preset.sequential_trusted_host.v3` "
            "| Reserved historical preset family | ADR-148 |",
            legacy,
        )


if __name__ == "__main__":
    unittest.main()
