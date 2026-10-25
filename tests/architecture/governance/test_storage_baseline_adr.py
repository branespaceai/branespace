"""The pre-public baseline reset changes no history or effect authority."""

import unittest

from tests.support.architecture.adr_corpus import adr_records


class StorageBaselineDecisionTests(unittest.TestCase):
    def test_baseline_cutover_is_bounded_by_the_accepted_storage_decisions(self):
        records = {number: " ".join(text.split()) for number, _, text in adr_records()}
        for number, clauses in {
            "001": (
                "one-time pre-release baseline",
                "without replaying retired intermediate schemas",
                "neither initialization nor maintenance may rewrite",
                "baseline resources are immutable",
            ),
            "175": (
                "This one-time cutover admits fresh stores only",
                "does not rewrite applied receipts",
                "transactional or nontransactional DDL recovery retain their engine-owned rules",
            ),
        }.items():
            for clause in clauses:
                with self.subTest(adr=number, clause=clause):
                    self.assertIn(clause, records[number])
