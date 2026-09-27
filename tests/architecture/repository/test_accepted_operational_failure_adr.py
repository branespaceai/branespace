import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    markdown_section,
)


class AcceptedOperationalFailureAdrTests(unittest.TestCase):
    def test_notification_inbox_keeps_attention_separate_from_execution(self):
        records = {number: contents for number, _, contents in adr_records()}
        decision = records["169"]
        self.assertEqual(adr_status(decision), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(decision), {"004", "016"})
        self.assertNotIn("Normative companion:", markdown_section(decision, "Status"))
        self.assertLessEqual(len(decision.splitlines()), 300)
        for number in ("004", "016"):
            self.assertIn("Amended by ADR-169", markdown_section(records[number], "Status"))
        text = " ".join(decision.split())
        for invariant in (
            "single local operator",
            "monotonic, idempotent local attention changes",
            "Opening the center does not mark anything read",
            "dispatcher revokes the publisher",
            "no second execution state machine",
            "Membership is filtered before bounded keyset pagination",
            "does not add a free-text reporter to model, Memory",
            "do not change Normal or Alternate law",
        ):
            self.assertIn(invariant, text)

    def test_kernel_envelope_is_accepted_bounded_and_reciprocal(self):
        records = {number: contents for number, _, contents in adr_records()}
        decision = records["167"]
        self.assertEqual(adr_status(decision), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(decision), {"004", "156", "161"})
        self.assertNotIn("Normative companion:", markdown_section(decision, "Status"))
        self.assertLessEqual(len(decision.splitlines()), 300)
        for number in ("004", "156", "161"):
            self.assertIn("Amended by ADR-167", markdown_section(records[number], "Status"))
        register = (ADR_DIRECTORY / "README.md").read_text()
        self.assertIn("ADR-167", markdown_section(register, "Current Decision Spine"))
        self.assertNotIn("ADR-167", markdown_section(register, "Proposed Decisions"))
        next_number = max(int(number) for number in records) + 1
        self.assertIn(f"The next eligible number is `{next_number}`", register)

    def test_recovery_preserves_owner_authority_and_uncertain_effects(self):
        records = {number: contents for number, _, contents in adr_records()}
        decision = " ".join(records["167"].split())
        for boundary in (
            "unresolved -> resolved",
            "not a second execution state machine",
            "adds no plugin API leaf",
            "ordinary exceptions and invalid output also feed this service",
            "competing requests cannot dispatch twice",
            "a late result cannot clear a newer observation",
            "Generic MCP may have no available settlement proof and remain unresolved",
            "call the private worker facet directly",
            "Core observes bounded failure and readiness without creating a Job",
            "Status unavailable",
            "introduces no process sandbox or general availability guarantee",
            "Existing contract owners validate completion",
            "Missing historical proof is never inferred",
            "it never reruns a query to obtain that proof",
            "retry only its local atomic receipt and observation write",
            "Pending settlement withholds complete reporting",
            "A status snapshot spanning a reporting transition",
            "Anonymous evidence of missing reports remains incomplete",
        ):
            with self.subTest(boundary=boundary):
                self.assertIn(boundary, decision)
