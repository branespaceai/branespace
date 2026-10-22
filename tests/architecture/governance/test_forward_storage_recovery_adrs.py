"""Earlier backups require an explicit forward route, never rollback authority."""

import unittest

from tests.support.architecture.adr_corpus import ADR_DIRECTORY, adr_records, adr_status


class ForwardStorageRecoveryAdrTests(unittest.TestCase):
    def test_forward_recovery_preserves_current_admission_and_original_history(self):
        records = {number: text for number, _, text in adr_records()}
        self.assertEqual(adr_status(records["175"]), "Accepted")
        text = " ".join(records["175"].split())
        for clause in (
            "trusted adapter-declared exact forward recovery route",
            "never archive-supplied executable SQL",
            "source/prepared fingerprints, transformations and retained current admission",
            "without fabricated admission events or renumbered history",
            "no application/schema downgrade follows",
            "partial transformation retains explicit recovery custody without blind retry",
            "restoration requires a separate owner action",
            "exact schema/artifact recovery route must be demonstrated",
        ):
            self.assertIn(clause, text)
        self.assertIn(
            "2026-10-22 forward-recovery amendment", (ADR_DIRECTORY / "README.md").read_text()
        )
        self.assertIn("changes no installer authority", records["162"])
