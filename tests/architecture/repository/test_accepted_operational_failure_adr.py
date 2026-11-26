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
            "Successful Agent turns therefore produce neither a durable inbox notice nor a browser desktop alert",
            "dispatcher revokes the publisher",
            "no second execution state machine",
            "Membership is filtered before bounded keyset pagination",
            "does not add a free-text reporter to model, Memory",
            "do not change Normal or Alternate law",
            "Enabling requires an explicit user gesture and browser permission",
            "Clicking only focuses the local view",
            "No delivery guarantee",
            "no conversation titles, prompts, output, tool arguments",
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
        self.assertIn(
            "provider independence mandatory",
            " ".join(markdown_section(register, "Current Decision Spine").split()),
        )
        instructions = (ADR_DIRECTORY.parents[1] / "AGENTS.md").read_text()
        self.assertIn("Operational status is provider-independent", instructions)
        self.assertIn(
            "docs/adr/decisions/substrate/"
            "ADR-167-kernel-owned-operational-failures-and-capability-mediated-recovery.md",
            instructions,
        )
        self.assertNotIn("ADR-167", markdown_section(register, "Proposed Decisions"))

    def test_recovery_preserves_owner_authority_and_uncertain_effects(self):
        records = {number: contents for number, _, contents in adr_records()}
        decision = " ".join(records["167"].split())
        native_checks = " ".join(records["148"].split())
        self.assertIn(
            "A definite provider rejection of the synthetic request is feedback for that candidate",
            native_checks,
        )
        for boundary in (
            "unresolved -> resolved",
            "not a second execution state machine",
            "adds no plugin API leaf",
            "ordinary exceptions and invalid output also feed this service",
            "competing requests cannot dispatch twice",
            "a late result cannot clear a newer observation",
            "Closed execution and settled children allow a quiet rejection",
            "canonical archive evidence inside the dispatch interval and completed child receipts",
            "Generic MCP may have no available settlement proof and remain unresolved",
            "call the private worker facet directly",
            "Core observes bounded failure and readiness without creating a Job",
            "Status unavailable",
            "introduces no process sandbox or general availability guarantee",
            "Existing contract owners validate completion",
            "This is a strict dependency boundary",
            "must not branch on concrete plugin IDs, native protocols or provider implementation details",
            "Adding a provider for an existing contract must not require changes to shared operational-status code",
            "The shared kernel algorithm compares that evidence",
            "does not interpret arbitrary plugin events or infer provider health",
            "Surfaces project the resulting state and admitted action references",
            "Normal owner workflows must publish available recovery proof",
            "never replaced by plugin-specific clearing, dismissal or retirement behavior in the shared status stack",
            "Missing historical proof is never inferred",
            "exact terminal negative receipts for every observation and the captured revision",
            "Missing receipts, real Run failures and uncertain effects supply no clearance proof",
            "completed, durably admitted unit of work under that contract",
            "Queueing or liveness alone is insufficient",
            "it never reruns a query to obtain that proof",
            "retry only its local atomic receipt and observation write",
            "Pending settlement withholds complete reporting",
            "A status snapshot spanning a reporting transition",
            "Anonymous evidence of missing reports remains historically incomplete",
            "An optional pre-execution recovery lookup loses no observation",
            "A canonical brane/event binds the decision to the exact gap",
            "does not delete the negative evidence",
            "A newer concurrent gap remains unacknowledged",
            "all earlier dispatches have exact completed receipts",
            "no unresolved operation or effect remains",
            "an atomic terminal tombstone excludes late entry",
            "neither settles an unrelated failure nor authorizes a successor without current grants",
            "Missing evidence is not non-dispatch proof",
            "This owner-specific rule adds no generic retry authority",
            "A fresh authorized generation may recompute confirmed embedding work",
            "cannot replay the exact closed operation or an uncertain effect",
            "For host-local read-only queries without connection custody",
            "Old receipts and observation outcomes are unchanged",
            "Capture precedes the new execution",
            "Authority-local or opaque routes and missing legacy scope evidence are excluded",
        ):
            with self.subTest(boundary=boundary):
                self.assertIn(boundary, decision)
