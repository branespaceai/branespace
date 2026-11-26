"""Remote readiness is a bounded new-task amendment, not generic catalog authority."""

import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_status,
    markdown_section,
)


class RemoteChannelCatalogPreflightAdrTests(unittest.TestCase):
    def setUp(self):
        self.agent = next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text()
        self.channel = next(ADR_DIRECTORY.rglob("ADR-170-*.md")).read_text()
        self.companion = (
            ADR_DIRECTORY / "companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        self.amendment = " ".join(
            self.companion.split(
                "The coordinated ADR-159/170 2026-09-27 remote preflight amendment", 1
            )[1]
            .split("For a selected profile, the trusted Shell", 1)[0]
            .split()
        )

    def test_existing_accepted_owners_and_exact_companion_record_the_amendment(self):
        for record in (self.agent, self.channel):
            self.assertEqual(adr_status(record), "Accepted")
            self.assertIn("2026-09-27", markdown_section(record, "Status"))
            self.assertIn("2026-09-27 remote preflight amendment", record)
        self.assertIn("Amended with ADR-159", markdown_section(self.channel, "Status"))
        self.assertIn("Amended by ADR-170", markdown_section(self.agent, "Status"))
        self.assertIn("159", adr_declared_amendment_targets(self.channel))
        self.assertEqual(self.agent.count("Normative companion:"), 1)
        self.assertNotIn("Normative companion:", self.channel)
        self.assertLess(len(self.agent.splitlines()), 450)
        self.assertLess(len(self.channel.splitlines()), 300)
        self.assertIn(
            "2026-09-27 remote preflight amendment",
            (ADR_DIRECTORY / "README.md").read_text(),
        )

    def test_remote_preflight_has_exact_private_new_task_authority(self):
        for phrase in (
            "fresh ordinary task message on one exact live paired channel route",
            "performs duplicate lookup before preflight",
            "Profile preparation and the durable session-turn claim follow preflight",
            "original saved Profile and exact selected source/client/connection targets",
            "Public catalog-discovery commands retain their local-origin admission",
            "original valid canonical observed lineage and unchanged saved selection before network work",
            "at most 60,000 milliseconds remaining permits at most one new discovery",
            "unavailable or revoked exact grants fail closed",
            "existing exact catalog grant and independently admitted credential authority",
            "before reservation, DNS, catalog credential release, request dispatch and response admission",
            "Independent OAuth maintenance checks the route before initiation and after settlement",
            "original credential owner completes any already admitted exchange under its own live authority",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, self.amendment)

    def test_remote_preflight_preserves_uncertainty_and_prepared_lifetimes(self):
        for phrase in (
            "canonical catalog-operation journal and stable command key",
            "bound to the route revision, message and target",
            "There is no separate durable preflight object",
            "Pending or unknown discovery blocks another dispatch, including for a new message",
            "never automatically retried",
            "Route/Profile currentness and stop/cancellation",
            "cannot extend an operation's lifetime",
            "complete canonical observation equivalent for every selected definition",
            "fixed 300,000-millisecond observation interval",
            "permanent mismatch quarantine including change-back",
            "an admitted Run retains its pinned witness and original approved Run deadline",
            "catalog age alone does not shorten that lifetime",
            "they cannot renew a retained Run",
            "Status, approval and cancellation messages, startup, timers and per-tool "
            "invocations never trigger catalog discovery",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, self.amendment)

    def test_catalog_age_admits_new_runs_without_shortening_original_run_authority(self):
        text = " ".join(self.companion.split())
        for phrase in (
            "Freshness must pass before establishing the exact Run's retained authority",
            "original finite approved Run/delegation deadline, checked on both clocks",
            "No later observation replaces that witness",
            "Skipping catalog age alone is not invocation authority",
            "Unadmitted preparation, unrelated Runs, restart and lost custody cannot use",
            "permanent later-mismatch quarantine",
            "New operation approvals keep their existing maximum of 120 seconds",
            "reserved operations keep their existing maximum of 60 seconds",
            "No issued approval or operation is extended",
            "Existing live/historical Runs and receipts are not migrated",
            "an unobserved remote change to remain undetected through the original Run lifetime",
        ):
            self.assertIn(phrase, text)
        for adr in (self.agent, self.channel):
            self.assertEqual(adr_status(adr), "Accepted")
            self.assertIn("2026-09-30", adr)
        self.assertIn(
            "2026-09-30 catalog-lifetime amendment", (ADR_DIRECTORY / "README.md").read_text()
        )

    def test_selected_equivalence_is_reciprocal_without_new_remote_authority(self):
        self.assertIn("2026-11-16", markdown_section(self.channel, "Status"))
        self.assertIn("owner-approved with ADR-170", markdown_section(self.agent, "Status"))
        self.assertIn("exactly equivalent selected definitions", self.channel)
        self.assertIn("changed selected definition or local-command", self.channel)
        self.assertIn(
            "unrelated catalog changes grant nothing and legacy conflicts stay blocked",
            (ADR_DIRECTORY / "README.md").read_text(),
        )
