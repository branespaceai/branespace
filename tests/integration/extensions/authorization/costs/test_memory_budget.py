"""Fixed regression ceilings and the 19-operation acceptance gate.

Run the named ratchet test during R&D. Run this module to see both the fixed
regression ceiling and the outstanding acceptance failure. Neither is skipped,
xfail-marked, automatically rebased, or made green by narrowing the fixture.
"""

import unittest

from .memory_operations import (
    BEST_BATCHES,
    BEST_EXECUTES,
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

    def test_memory_statement_count_does_not_regress(self):
        # Keep this enforceable even while the independent operation ratchet is
        # red; its first failed assertion must not hide a statement regression.
        assert_complete_census(self, self.report)
        self.assertLessEqual(self.report["counts"]["executes"], BEST_EXECUTES)
        self.assertLessEqual(self.report["counts"]["batches"], BEST_BATCHES)

    def test_worker_initialization_owns_one_acquisition_and_snapshot(self):
        operations = [
            item for item in self.report["operations"] if item["name"] == "run.initialize"
        ]
        self.assertEqual(len(operations), 1)
        self.assertEqual(len(operations[0]["acquisitions"]), 1)
        self.assertEqual(len(operations[0]["cuts"]), 1)

    def test_cache_miss_and_context_begin_share_one_writer(self):
        (begin,) = [op for op in self.report["operations"] if op["budget_row"] == "context.begin"]
        self.assertEqual(len(begin["acquisitions"]), 1)
        self.assertEqual(len(begin["cuts"]), 1)

    def test_recall_settlement_owns_one_acquisition_and_snapshot(self):
        operations = [item for item in self.report["operations"] if item["name"] == "move.terminal"]
        self.assertEqual(len(operations), 1)
        self.assertEqual(operations[0]["budget_row"], "recall.settle")
        self.assertEqual(len(operations[0]["acquisitions"]), 1)
        self.assertEqual(len(operations[0]["cuts"]), 1)

    def test_memory_database_handles_acquire_no_storage(self):
        handle_methods = {
            "_prepare_profile_provider_database_for_claimed_effect",
            "_revalidate_profile_provider_database_admission_for_claimed_effect",
            "_revalidate_active_profile_provider_database_for_claimed_effect",
        }
        for acquisition in self.report["acquisitions"]:
            with self.subTest(acquisition=acquisition["id"]):
                self.assertTrue(
                    handle_methods.isdisjoint(
                        site.rsplit(":", 1)[-1] for site in acquisition["sites"]
                    ),
                    "Local Memory database handle lifetime cannot acquire storage",
                )

    def test_memory_turn_reaches_19_operations(self):
        assert_complete_census(self, self.report)
        self.assertLessEqual(
            self.report["counts"]["database_units"],
            TARGET_OPERATIONS,
            f"Outstanding operation-ownership defects: {self.report['counts']}",
        )
        self.assertEqual(
            self.report["violations"], [], "Every acquisition needs its real operation owner"
        )

    def test_host_result_handoffs_do_not_acquire_storage(self):
        for acquisition in self.report["acquisitions"]:
            methods = {site.rsplit(":", 1)[-1] for site in acquisition["sites"]}
            self.assertTrue(
                {"accept_callback_settlement", "_profile_reveal_result_state"}.isdisjoint(methods),
                f"Internal result handoff acquired storage: {acquisition['id']}",
            )
        deliveries = [
            row for row in self.report["operations"] if row["name"] == "callback.delivery"
        ]
        self.assertEqual(
            len(deliveries), 2, "Recall and model each have one actual frame disclosure"
        )

    def test_native_request_handoff_authority_cost_is_attributed(self):
        handoff = [
            row
            for row in self.report["acquisitions"]
            if any(site.endswith(":consume_prepared_model_request") for site in row["sites"])
        ]
        self.assertTrue(handoff, "Native request release requires current authority")
        for acquisition in handoff:
            self.assertTrue(acquisition["readonly"])
            self.assertEqual(len(acquisition["cuts"]), 1)
            owners = [
                row for row in self.report["operations"] if acquisition["id"] in row["acquisitions"]
            ]
            self.assertEqual([row["name"] for row in owners], ["currentness_facts"])

    def test_memory_fanout_metadata_opens_no_storage(self):
        for acquisition in self.report["acquisitions"]:
            methods = {site.rsplit(":", 1)[-1] for site in acquisition["sites"]}
            self.assertTrue(
                {"_claim_for_fanout", "_fanout_inputs"}.isdisjoint(methods),
                f"Local Memory plan custody acquired storage: {acquisition['id']}",
            )
