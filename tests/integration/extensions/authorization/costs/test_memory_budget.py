"""The ratchet passes; the 19-operation acceptance gate stays red until achieved.

Run the named ratchet test during R&D. Run this module to see both the fixed
regression ceiling and the outstanding acceptance failure. Neither is skipped,
xfail-marked, automatically rebased, or made green by narrowing the fixture.
"""

import unittest

from .memory_operations import (
    TARGET_OPERATIONS,
    assert_complete_census,
    assert_ratchet,
    capture_memory_turn,
)


class MemoryOperationBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report, cls.diagnostics = capture_memory_turn()
        if not cls.report["complete"]:
            raise AssertionError(
                cls.diagnostics + "\nObserver errors: " + repr(cls.report["observer_errors"])
            )

    def test_memory_turn_does_not_regress(self):
        assert_ratchet(self, self.report)

    def test_worker_initialization_owns_one_acquisition_and_snapshot(self):
        operations = [item for item in self.report["operations"] if item["name"] == "run.initialize"]
        self.assertEqual(len(operations), 1)
        self.assertEqual(len(operations[0]["acquisitions"]), 1)
        self.assertEqual(len(operations[0]["cuts"]), 1)

    def test_memory_turn_reaches_19_operations(self):
        assert_complete_census(self, self.report)
        self.assertLessEqual(
            self.report["counts"]["database_units"], TARGET_OPERATIONS,
            f"Outstanding operation-ownership defects: {self.report['counts']}",
        )
        self.assertEqual(self.report["violations"], [], "Every acquisition needs its real operation owner")
