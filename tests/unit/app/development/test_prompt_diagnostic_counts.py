"""Cheap rejection guards distinguish actual SQL callers without timing claims."""

import json
import sqlite3
import unittest
from types import ModuleType
from unittest.mock import patch

from tests.support.agents.performance import budgets
from tests.support.agents.performance.plans import ReadPlans, _physical_scan_tables
from tests.support.agents.performance.timer import StageTimer


class ScopedPlanScanTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        self.connection.executescript("""
            CREATE TABLE events(id TEXT PRIMARY KEY, event_type TEXT, value TEXT);
            CREATE INDEX event_kind ON events(event_type);
            CREATE TABLE operations(intent_event_id TEXT);
            CREATE TABLE reservations(state TEXT);
        """)

    def explain(self, sql, values=()):
        plans = ReadPlans()
        plans.observe((sql, values))
        result, = plans.explain(self.connection)
        return result

    def test_materialized_cte_alias_does_not_inherit_inner_table_scan(self):
        result = self.explain("WITH chosen AS MATERIALIZED (SELECT e.* FROM events e WHERE id=?) "
                              "SELECT * FROM chosen e", ("one",))
        self.assertEqual(result["growing_table_scans"], [])
        self.assertEqual(result["proven_nonphysical_alias_scans"], ["SCAN e"])
        self.assertNotIn("unverified", result)

    def test_index_root_belongs_to_table_even_when_alias_is_reused(self):
        result = self.explain("WITH chosen AS MATERIALIZED (SELECT e.id FROM events e WHERE id=?) "
            "SELECT id FROM chosen e UNION ALL SELECT id FROM events e INDEXED BY event_kind", ("one",))
        self.assertTrue(result["growing_table_scans"])
        self.assertTrue(any("event_kind" in scan for scan in result["growing_table_scans"]))
        self.assertTrue(result["unverified"])
        self.assertNotIn("proven_nonphysical_alias_scans", result)

    def test_cte_without_outer_alias_does_not_inherit_inner_alias(self):
        for body in (
            "MATERIALIZED (SELECT e.* FROM events e WHERE id=?)",
            "(SELECT e.*, ROW_NUMBER() OVER (ORDER BY id) n FROM events e WHERE id=?)",
        ):
            with self.subTest(body=body):
                result = self.explain("WITH e AS " + body + " SELECT * FROM e", ("one",))
                self.assertEqual(result["growing_table_scans"], [])
                self.assertEqual(result["proven_nonphysical_alias_scans"], ["SCAN e"])
                self.assertNotIn("unverified", result)

    def test_correlated_subquery_physical_scan_stays_flagged(self):
        result = self.explain("WITH chosen AS MATERIALIZED (SELECT e.id FROM events e WHERE id=?) "
            "SELECT * FROM chosen c WHERE EXISTS (SELECT 1 FROM events e WHERE value=c.id) "
            "UNION ALL SELECT * FROM chosen e", ("one",))
        self.assertTrue(result["growing_table_scans"])
        self.assertTrue(result["unverified"])

    def test_limit_and_exists_do_not_excuse_filtered_physical_scans(self):
        queries = (
            "SELECT 1 FROM operations o WHERE NOT EXISTS (SELECT 1 FROM events e WHERE e.id=o.intent_event_id) LIMIT 1",
            "SELECT 1 FROM reservations WHERE state='reserved' LIMIT 1",
            "SELECT EXISTS(SELECT 1 FROM events WHERE value='rare')",
            "SELECT COUNT(*) FROM events",
        )
        for sql in queries:
            with self.subTest(sql=sql):
                self.assertTrue(self.explain(sql)["growing_table_scans"])

    def test_count_reverse_scan_and_index_roots_are_physical(self):
        schema = self.connection.execute("SELECT rootpage,tbl_name FROM sqlite_master WHERE rootpage>0")
        roots = dict(schema)
        for sql in ("SELECT COUNT(*) FROM events", "SELECT id FROM events ORDER BY id DESC"):
            with self.subTest(sql=sql):
                tables, errors = _physical_scan_tables(self.connection.execute("EXPLAIN " + sql), roots)
                self.assertEqual(tables, {"events"})
                self.assertEqual(errors, [])

    def test_unknown_opcodes_and_reused_cursors_cannot_remove_scan(self):
        roots = {2: "events"}
        cases = (
            [(0, "NewScanMode", 1, 0, 0, None, 0, None)],
            [(0, "OpenRead", 1, 2, 0, None, 0, None),
             (1, "OpenEphemeral", 1, 2, 0, None, 0, None),
             (2, "Rewind", 1, 4, 0, None, 0, None)],
            [(0, "OpenRead", 1, 2, 0, None, 16, None)],
            [(0, "Rewind", 8, 4, 0, None, 0, None)],
        )
        sql = "WITH chosen AS MATERIALIZED (SELECT e.* FROM events e WHERE id=?) SELECT * FROM chosen e"
        for program in cases:
            with self.subTest(program=program):
                _, errors = _physical_scan_tables(program, roots)
                self.assertTrue(errors)
                with patch("tests.support.agents.performance.plans._physical_scan_tables",
                           return_value=(set(), errors)):
                    result = self.explain(sql, ("one",))
                self.assertTrue(result["growing_table_scans"])
                self.assertTrue(result["unverified"])
                self.assertNotIn("proven_nonphysical_alias_scans", result)


class StatementAcquisitionTests(unittest.TestCase):
    def capture(self, *, enabled=True, depth=10, maximum_frames=64):
        class Cursor:
            def execute(self, statement, parameters=None):
                return self

            def fetchall(self):
                return [("private result",)]

        executor = ModuleType("branespace.data_layer.fixture.parents")
        exec("def _read(cursor):\n cursor.execute('SELECT private_text')\n return cursor.fetchall()", executor.__dict__)
        callers = []
        for name in ("invocations", "source_graphs"):
            module = ModuleType("branespace.data_layer.fixture." + name)
            module.__dict__["read"] = executor._read
            exec("def acquire(cursor):\n return read(cursor)", module.__dict__)
            callers.append(module.acquire)
        wrappers = ModuleType("branespace.app.fixture")
        source = "def wrapper0(call, cursor):\n return call(cursor)\n"
        for index in range(1, depth):
            source += f"def wrapper{index}(call, cursor):\n return wrapper{index-1}(call, cursor)\n"
        exec(source, wrappers.__dict__)
        outer = getattr(wrappers, f"wrapper{depth-1}")

        def stage():
            for call in (callers[0], callers[1], callers[1]):
                outer(call, Cursor())

        timer = StageTimer(capture_statement_callsites=enabled,
                           maximum_statement_callsite_frames=maximum_frames)
        timer.watch(Cursor.execute, kind="native_statement", label="execute")
        timer.watch(Cursor.fetchall, kind="native_statement", label="fetchall")
        timer.watch(stage, kind="stage", label="context_source_graphs")
        with timer:
            stage()
        return timer

    def test_shared_sql_executor_keeps_each_full_acquisition_stack_and_actual_count(self):
        snapshot = self.capture().snapshot()
        self.assertEqual(len(snapshot["statements"]), 1)
        self.assertEqual(snapshot["statements"][0]["executions"], 3)
        self.assertEqual(snapshot["statements"][0]["rows_fetched"], 3)
        sites = snapshot["statement_callsites"]
        self.assertEqual(len(sites), 2)
        for row in sites:
            self.assertGreater(len(row["source_sites"]), 8)
            self.assertTrue(any(":wrapper9:" in site for site in row["source_sites"]))
        self.assertEqual(budgets.statement_executions(snapshot), 3)
        self.assertEqual(budgets.statement_executions(snapshot, stage="other"), 0)
        for caller, expected in (("invocations", 1), ("source_graphs", 2)):
            self.assertEqual(budgets.statement_executions(
                snapshot, stage="context_source_graphs", source_sites=(
                    "branespace.data_layer.fixture.parents:_read",
                    f"branespace.data_layer.fixture.{caller}:acquire",
                ),
            ), expected)
        self.assertNotIn("private", json.dumps(snapshot))

    def test_default_timer_does_not_capture_or_claim_complete_callsite_counts(self):
        snapshot = self.capture(enabled=False).snapshot()
        self.assertNotIn("statement_callsites", snapshot)
        self.assertEqual(snapshot["statements"][0]["executions"], 3)
        self.assertEqual(len(snapshot["statements"][0]["source_sites"]), 8)
        with self.assertRaisesRegex(AssertionError, "not captured"):
            budgets.statement_executions(snapshot)

    def test_truncated_callsite_capture_cannot_claim_complete_counts(self):
        timer = self.capture(depth=65)
        with self.assertRaisesRegex(RuntimeError, "overflowed"):
            timer.snapshot()

    def test_explicit_deep_diagnostic_keeps_actual_caller_counts_and_a_bound(self):
        snapshot = self.capture(depth=100, maximum_frames=256).snapshot()
        self.assertEqual(budgets.statement_executions(snapshot), 3)
        self.assertTrue(all(any(":wrapper99:" in site for site in row["source_sites"])
                            for row in snapshot["statement_callsites"]))
        for value in (15, 257, True, 64.0):
            with self.assertRaises(ValueError):
                StageTimer(maximum_statement_callsite_frames=value)


class DiagnosticSampleTests(unittest.TestCase):
    def sample(self, scenario="routed_mcp"):
        return dict(
            scenario=scenario, state="completed", timer_mode="full",
            entrypoint="asgi_queued_submission", durable_milestones=[{}], query_plans=[],
            timer=dict(timeline=dict(
                markers_ns=dict(send_preparation_started=0, request_received=10,
                                provider_request_sent=20, turn_completed=30, final_answer=40),
                executions_ns=[(5, "send_preparation", "digest"), (35, "input_settlement", "digest")],
                rows_ns=[(5, 1), (35, 1)], intervals_ns=[],
            )),
        )

    def test_single_sample_includes_send_preparation_and_post_turn_answer_work(self):
        sample = self.sample()
        with patch.object(budgets, "median", side_effect=AssertionError("not a median")):
            counts = budgets.require_diagnostic_counts(sample, "routed_mcp")
        self.assertEqual((counts["executions"], counts["before_send_executions"], counts["rows"]), (2, 1, 2))
        self.assertEqual(counts["local_final_ms"], 40 / 1e6)
        with self.assertRaisesRegex(AssertionError, "three samples"):
            budgets.require_scenario_budget([sample], "routed_mcp")

    def test_diagnostic_rejects_each_existing_count_ceiling_without_a_fake_median(self):
        for scenario, limits in budgets.SCENARIOS.items():
            for key in ("executions", "before_send_executions", "rows", "events"):
                sample = self.sample(scenario)
                timeline = sample["timer"]["timeline"]
                if key in {"executions", "before_send_executions"}:
                    timeline["executions_ns"] = [(5, "send_preparation", "digest")] * (limits[key] + 1)
                elif key == "rows":
                    timeline["rows_ns"] = [(5, limits[key] + 1)]
                else:
                    sample["durable_milestones"] = [{}] * (limits[key] + 1)
                with self.subTest(scenario=scenario, metric=key), self.assertRaisesRegex(AssertionError, key):
                    budgets.require_diagnostic_counts(sample, scenario)

    def test_unknown_and_zero_budget_stages_and_extra_history_are_rejected(self):
        for stage, limit in (*budgets.STAGE_EXECUTIONS.items(), ("new_stage", 0)):
            sample = self.sample()
            sample["timer"]["timeline"]["executions_ns"] = [(5, stage, "digest")] * (limit + 1)
            with self.subTest(stage=stage), self.assertRaisesRegex(AssertionError, "stage " + stage):
                budgets.require_diagnostic_counts(sample, "routed_mcp")
        sample = self.sample()
        sample["timer"]["timeline"]["intervals_ns"] = [(5, 10, "history", "stage", ())] * 4
        with self.assertRaisesRegex(AssertionError, "history_builds_before_send"):
            budgets.require_diagnostic_counts(sample, "routed_mcp")

    def test_incomplete_minimal_direct_or_failed_sample_cannot_pass(self):
        for key, value in (("state", "failed"), ("timer_mode", "minimal"),
                           ("entrypoint", "asgi_submission"), ("scenario", "other")):
            with self.subTest(key=key), self.assertRaises(AssertionError):
                budgets.require_diagnostic_counts(self.sample() | {key: value}, "routed_mcp")
        for marker in self.sample()["timer"]["timeline"]["markers_ns"]:
            sample = self.sample()
            del sample["timer"]["timeline"]["markers_ns"][marker]
            with self.subTest(marker=marker), self.assertRaisesRegex(AssertionError, "final answer"):
                budgets.require_diagnostic_counts(sample, "routed_mcp")

    def test_missing_or_bad_query_plan_is_a_rejection(self):
        for plans in (None, [{"growing_table_scans": ["scan"]}], [{"error": "Unavailable"}],
                      [{"unverified": True}]):
            sample = self.sample() | {"query_plans": plans}
            with self.subTest(plans=plans), self.assertRaisesRegex(AssertionError, "unverified plans"):
                budgets.require_diagnostic_counts(sample, "routed_mcp")

    def test_single_sample_wall_time_is_only_diagnostic(self):
        sample = self.sample()
        sample["timer"]["timeline"]["markers_ns"].update(
            provider_request_sent=10**12, turn_completed=10**12, final_answer=10**12,
        )
        self.assertGreater(budgets.require_diagnostic_counts(sample, "routed_mcp")["local_send_ms"],
                           budgets.SCENARIOS["routed_mcp"]["local_send_ms"])
