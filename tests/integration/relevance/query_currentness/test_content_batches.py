"""The actual focus-page consumer keeps authority, cuts and scalar hook semantics."""

import unittest

from tests.integration.relevance.custody import test_selected_sources as fixture
from tests.integration.relevance.storage.content_reads import (
    check_lookahead,
)


class FocusContentBatchTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.SQLiteSelectedSourcesTests("runTest")
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.case.arrange()

    def test_aggregate_cut_preserves_consumed_lookahead_and_ignores_unconsumed_failure(self):
        for index in range(5):
            self.case.message(self.case.focus, text=str(index) * 32_760)
        access = self.case.access()
        selected = [item["reference"]["brane_id"] for item in access.read_focus_page()["items"]]
        clean = access.read_focus_page(include_text=True)
        self.assertEqual(len(clean["items"]), 2)
        self.assertEqual(clean["next_cursor"], selected[1])
        check_lookahead(self, lambda: access.read_focus_page(include_text=True), clean, selected, 2)
