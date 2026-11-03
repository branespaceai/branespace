"""Synthetic checks for the native gate's frozen data, oracle and rejection rules."""

import unittest
from array import array

from .native_ann_data import (
    EPOCH,
    QUERIES,
    SCOPES,
    assess,
    components,
    distance,
    exact,
    failures,
    population,
)
from .native_ann_oracle import OracleGate
from .native_ann_oracle import plan_metrics as oracle_plan
from .native_ann_postgresql import plan_metrics as postgres_plan


class NativeANNGateTests(unittest.TestCase):
    def test_exact_native_control_diagnostic_checks_real_vector_bytes(self):
        rows = tuple(row for row in population(256, 0, SCOPES[1]) if row.category == "current")
        gate = object.__new__(OracleGate)
        native = [(row.identity, row.payload, array("f", components(row.payload))) for row in rows]

        def execute(statement, parameters=None):
            if parameters is None:
                return native
            return [(identity, value) for value, identity in exact(rows, QUERIES[0])]

        gate.execute = execute
        self.assertEqual(gate.validate_exact_control(rows, QUERIES[:1])["rows"], 256)
        native[0][2][0] = 0.5
        with self.assertRaisesRegex(AssertionError, "Native control vector bytes differ"):
            gate.validate_exact_control(rows, QUERIES[:1])

    def test_every_ineligible_neighbor_is_closer_and_scopes_do_not_alias(self):
        rows = population(256, 2048)
        self.assertEqual(sum(row.member(EPOCH) for row in rows), 256)
        self.assertEqual(sum(row.member(0) for row in rows), 256 + 2048 - 128)
        self.assertEqual(sum(row.category == "unknown" for row in rows), 64)
        for query in QUERIES:
            live = [distance(row.payload, query) for row in rows if row.member(EPOCH)]
            excluded = [distance(row.payload, query) for row in rows if not row.member(EPOCH)]
            self.assertLess(max(excluded), min(live))
        other = population(256, 2048, SCOPES[1])
        self.assertFalse({row.identity for row in rows} & {row.identity for row in other})

    def test_oracle_excludes_staged_rows_and_counts_near_threshold_ties(self):
        rows = population(256, 0)
        top = [identity for _, identity in exact(rows, QUERIES[0])[:20]]
        result = assess(rows, QUERIES[0], top)
        self.assertEqual(
            result, {"count": 20, "unique": True, "membership_correct": True, "recall": 1}
        )
        top[0] = next(row.identity for row in rows if row.category == "unknown")
        self.assertFalse(assess(rows, QUERIES[0], top)["membership_correct"])

    def test_exact_fallback_unknown_counters_and_excess_work_cannot_pass(self):
        result = dict(
            count=20,
            unique=True,
            membership_correct=True,
            recall=1,
            ann_plan=True,
            candidate_rows=200,
            logical_reads=400,
            spill_bytes=0,
            payload_bytes=1280,
            dispatches=4,
            payload_correct=True,
        )
        self.assertEqual(failures(result, 256), [])
        for field, value in (
            ("ann_plan", False),
            ("candidate_rows", None),
            ("candidate_rows", 4097),
            ("logical_reads", 65537),
            ("spill_bytes", 1),
            ("recall", 0.85),
            ("count", 19),
        ):
            with self.subTest(field=field, value=value):
                self.assertTrue(failures(result | {field: value}, 256))

    def test_native_plan_counts_filter_removals_and_rejects_unobserved_work(self):
        plan = {
            "Node Type": "Limit",
            "Shared Hit Blocks": 11,
            "Plans": [
                {
                    "Node Type": "Index Scan",
                    "Index Name": "col_a_ann",
                    "Relation Name": "col_a",
                    "Order By": "synthetic",
                    "Actual Rows": 20,
                    "Actual Loops": 1,
                    "Rows Removed by Filter": 2048,
                }
            ],
        }
        result = postgres_plan(plan, "col_a")
        self.assertTrue(result["ann_plan"])
        self.assertEqual(result["candidate_rows"], 2068)
        self.assertIsNone(result["logical_reads"])
        plan["Plans"][0].pop("Actual Rows")
        self.assertIsNone(postgres_plan(plan, "col_a")["candidate_rows"])
        oracle = dict(
            id=0,
            operation="TABLE ACCESS",
            options="FULL",
            last_starts=1,
            object_name="VECTOR$COL_A_ANN$1$IVF_FLAT_CENTROID_PARTITIONS",
            last_output_rows=300,
            last_cr_buffer_gets=12,
            last_cu_buffer_gets=0,
            last_tempseg_size=None,
            filter_predicates="synthetic",
        )
        self.assertIsNone(oracle_plan([oracle], "col_a")["candidate_rows"])
        oracle["filter_predicates"] = None
        self.assertEqual(oracle_plan([oracle], "col_a")["candidate_rows"], 300)

    def test_oracle_ivf_lookup_scan_is_distinct_from_exact_distance_fallback(self):
        node = dict(
            id=0,
            operation="SELECT STATEMENT",
            options=None,
            object_name=None,
            last_starts=1,
            last_output_rows=20,
            last_cr_buffer_gets=43,
            last_cu_buffer_gets=0,
            last_tempseg_size=None,
            filter_predicates=None,
        )
        partition = node | {
            "id": 2,
            "operation": "TABLE ACCESS",
            "options": "FULL",
            "object_name": "VECTOR$COL_A_ANN$1$IVF_FLAT_CENTROID_PARTITIONS",
            "last_output_rows": 77,
        }
        centroid = partition | {"id": 3, "object_name": "VECTOR$COL_A_ANN$1$IVF_FLAT_CENTROIDS"}
        lookup = partition | {"id": 4, "object_name": "COL_A", "last_output_rows": 256}
        top = node | {"id": 1, "operation": "SORT", "options": "ORDER BY STOPKEY"}
        result = oracle_plan([node, top, partition, centroid, lookup], "col_a")
        self.assertTrue(result["ann_plan"])
        self.assertEqual(result["candidate_rows"], 77)
        self.assertEqual(result["base_table_scan_rows"], 256)
        self.assertFalse(oracle_plan([node, top, lookup], "col_a")["ann_plan"])

    def test_slot_versions_are_immutable_distinct_and_make_old_neighbors_closer(self):
        from .native_ann_screen import slot_version

        initial = tuple(row for row in population(256, 0) if row.member(EPOCH))
        for row in initial:
            versions = (row, slot_version(row, 1), slot_version(row, 2))
            self.assertEqual(len({item.identity for item in versions}), 3)
            self.assertEqual(len({item.payload for item in versions}), 3)
            for query in QUERIES:
                distances = tuple(distance(item.payload, query) for item in versions)
                self.assertLess(distances[0], distances[1])
                self.assertLess(distances[1], distances[2])

    def test_slot_gate_stops_at_first_failed_query_without_rescue_or_warm_retry(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import Mock

        from .native_ann_screen import slot_quality

        work = dict(
            ann_plan=True,
            candidate_rows=20,
            logical_reads=100,
            spill_bytes=0,
            payload_bytes=0,
            dispatches=4,
            elapsed_seconds=0.001,
        )
        gate = SimpleNamespace(
            begin_window=Mock(),
            end_window=Mock(return_value={}),
            query_current=Mock(return_value=([], {}, work)),
        )
        case = {"quality": []}
        rows = {row.source: row for row in population(256, 0) if row.member(EPOCH)}
        with TemporaryDirectory() as directory:
            rejected = slot_quality(
                gate, rows, "control", case, Path(directory) / "report.json", {}
            )
        self.assertIn("result_count", rejected)
        gate.query_current.assert_called_once()
        gate.end_window.assert_called_once()
        self.assertEqual(len(case["quality"][0]["queries"]), 1)

    def test_slot_failed_snapshot_cleanup_keeps_guard_until_native_close(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from .native_ann_postgresql import PostgreSQLSlotGate

        gate = object.__new__(PostgreSQLSlotGate)
        gate.binding = (0, 0, 0, 0)
        primary = LookupError("synthetic primary")
        calls = []

        def execute(sql, parameters=None):
            calls.append(sql)
            if sql.startswith("SELECT h.slot"):
                raise primary
            if sql == "ROLLBACK":
                raise OSError("synthetic cleanup")
            return SimpleNamespace(fetchone=lambda: (True,))

        gate.connection = SimpleNamespace(execute=execute, close=Mock())
        with self.assertRaises(LookupError) as caught:
            gate.query_current(QUERIES[0])
        self.assertIs(caught.exception, primary)
        gate.connection.close.assert_called_once()
        self.assertFalse(any("advisory_unlock" in sql for sql in calls))
