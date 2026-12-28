"""Complete real-interface indexing observation with setup reported separately."""

import os
import unittest

from .indexing import run_indexing


class SQLiteIndexingMeasurementTests(unittest.TestCase):
    @unittest.skipUnless(
        os.environ.get("BRANESPACE_RELEVANCE_PLUGIN_ROOT"),
        "requires explicit disposable relevance plugin source",
    )
    def test_reconcile_one_embedding_durable_promotion_then_idle(self):
        report = run_indexing()
        self.assertTrue(report["valid"], report["observer_errors"])
        self.assertIn("promoted", report["worker_states"])
        self.assertEqual(report["worker_states"][-1], "idle")
        names = [row["name"] for row in report["windows"]]
        self.assertEqual(names[0], "setup")
        self.assertEqual(names[-2:], ["verification", "cleanup"])
        self.assertGreater(report["windows"][0]["connections_opened"], 0)
        self.assertGreater(report["application"]["sql_read_statements"], 0)
        self.assertGreater(report["application"]["vm_steps_approx"], 0)
        self.assertTrue(any(row["read_sites"] for row in report["windows"][1:-2]))
        self.assertEqual(report["lifecycle"]["open_failures"], 0)
        self.assertEqual(report["lifecycle"]["close_failures"], 0)
        self.assertEqual(report["lifecycle"]["live"], 0)
        self.assertEqual(report["lifecycle"]["opened"], report["lifecycle"]["closed"])
        boundaries = report["boundaries"]
        self.assertEqual(
            [marker["name"] for marker in boundaries["markers"]],
            ["embedding_provider_dispatch"],
        )
        self.assertEqual(boundaries["markers"][0]["active_context_ids"], [])
        self.assertTrue(all(row["outcome"] != "open" for row in boundaries["contexts"]))
        self.assertEqual(
            {row["kind"] for row in boundaries["contexts"]},
            {"phase.read", "phase.write", "phase.projection_operation", "borrower.primary"},
        )
