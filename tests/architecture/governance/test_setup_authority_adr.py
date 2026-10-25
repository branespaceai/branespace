"""Pre-Core setup authority retains native custody and bounded delegated renewal."""

import unittest

from tests.support.architecture.adr_corpus import adr_records


class SetupAuthorityAdrTests(unittest.TestCase):
    def test_pre_core_setup_keeps_authority_and_uncertain_credential_custody_distinct(self):
        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        for clause in (
            "cannot be promoted into normal Shell authority",
            "No durable browser credential registry is created outside",
            "Authority verification precedes request-body parsing",
            "Creation cannot replace an existing item",
            "Absence alone does not prove an uncertain write never happened",
            "Abandonment cannot erase unresolved custody or reuse its references",
            "Bounded retention fails closed rather than evicting unresolved records",
            "do not cancel or release an already-dispatched native operation",
            "does not admit a foreign database or define a restored-history transition",
            "absolute four-hour limit from native launch",
            "Renewal atomically consumes that credential",
            "An expired action bearer, ordinary Shell access or a page URL alone cannot renew setup",
            "A lost renewal reply permits no replay",
            "never repeats a database, vault or maintenance action",
        ):
            self.assertIn(clause, records["175"])

    def test_setup_renewal_reciprocal_metadata_excludes_ordinary_shell_authority(self):
        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        self.assertIn("Owner-approved 2026-10-24", records["175"])
        self.assertIn("Amended by ADR-175 on 2026-10-24", records["162"])
        self.assertIn(
            "ordinary browser bindings, open and renewal still grant no setup authority",
            records["162"],
        )
