"""Cheap rejection guards distinguish actual SQL callers without timing claims."""

import ast
import json
import sqlite3
import unittest
from copy import deepcopy
from pathlib import Path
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
        (result,) = plans.explain(self.connection)
        return result

    def test_materialized_cte_alias_does_not_inherit_inner_table_scan(self):
        result = self.explain(
            "WITH chosen AS MATERIALIZED (SELECT e.* FROM events e WHERE id=?) "
            "SELECT * FROM chosen e",
            ("one",),
        )
        self.assertEqual(result["growing_table_scans"], [])
        self.assertEqual(result["proven_nonphysical_alias_scans"], ["SCAN e"])
        self.assertNotIn("unverified", result)

    def test_index_root_belongs_to_table_even_when_alias_is_reused(self):
        result = self.explain(
            "WITH chosen AS MATERIALIZED (SELECT e.id FROM events e WHERE id=?) "
            "SELECT id FROM chosen e UNION ALL SELECT id FROM events e INDEXED BY event_kind",
            ("one",),
        )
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
        result = self.explain(
            "WITH chosen AS MATERIALIZED (SELECT e.id FROM events e WHERE id=?) "
            "SELECT * FROM chosen c WHERE EXISTS (SELECT 1 FROM events e WHERE value=c.id) "
            "UNION ALL SELECT * FROM chosen e",
            ("one",),
        )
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
        schema = self.connection.execute(
            "SELECT rootpage,tbl_name FROM sqlite_master WHERE rootpage>0"
        )
        roots = dict(schema)
        for sql in ("SELECT COUNT(*) FROM events", "SELECT id FROM events ORDER BY id DESC"):
            with self.subTest(sql=sql):
                tables, errors = _physical_scan_tables(
                    self.connection.execute("EXPLAIN " + sql), roots
                )
                self.assertEqual(tables, {"events"})
                self.assertEqual(errors, [])

    def test_unknown_opcodes_and_reused_cursors_cannot_remove_scan(self):
        roots = {2: "events"}
        cases = (
            [(0, "NewScanMode", 1, 0, 0, None, 0, None)],
            [
                (0, "OpenRead", 1, 2, 0, None, 0, None),
                (1, "OpenEphemeral", 1, 2, 0, None, 0, None),
                (2, "Rewind", 1, 4, 0, None, 0, None),
            ],
            [(0, "OpenRead", 1, 2, 0, None, 16, None)],
            [(0, "Rewind", 8, 4, 0, None, 0, None)],
        )
        sql = "WITH chosen AS MATERIALIZED (SELECT e.* FROM events e WHERE id=?) SELECT * FROM chosen e"
        for program in cases:
            with self.subTest(program=program):
                _, errors = _physical_scan_tables(program, roots)
                self.assertTrue(errors)
                with patch(
                    "tests.support.agents.performance.plans._physical_scan_tables",
                    return_value=(set(), errors),
                ):
                    result = self.explain(sql, ("one",))
                self.assertTrue(result["growing_table_scans"])
                self.assertTrue(result["unverified"])
                self.assertNotIn("proven_nonphysical_alias_scans", result)


class OracleFirstBudgetTests(unittest.TestCase):
    @staticmethod
    def busy_failure():
        return dict(
            stage="input_claim",
            error_type="TransactionAdmissionBusy",
            source_sites=[
                f"{site}:{index + 1}" for index, site in enumerate(budgets._QUEUE_CLAIM_BUSY_ORIGIN)
            ],
        )

    def completed_busy_pairs(self, scenario="routed_mcp"):
        oracle, sqlite = self.pairs(scenario), self.pairs(scenario, oracle=False)
        for values in (oracle, sqlite):
            for sample in values:
                for prompt in (sample, sample["second_prompt"]):
                    methods = (["tools/list"] if prompt["catalog_state"] == "restored" else []) + (
                        ["tools/call"] if scenario == "routed_mcp" else []
                    )
                    prompt.update(
                        model_requests=dict(
                            fixed_basic=1, fixed_tools=1, routed_plain=2, routed_mcp=3
                        )[scenario],
                        mcp_requests=len(methods),
                        mcp_methods=methods,
                    )
        for sample in oracle:
            for prompt in (sample, sample["second_prompt"]):
                prompt["timer"]["failures"] = [self.busy_failure()]
        return oracle, sqlite

    @staticmethod
    def prompt(scenario, *, oracle, ordinal):
        executions = [
            (point, "unattributed", f"sql-{point}") for point in range(1, 51 if oracle else 41)
        ]
        checks = [
            (point, stage, digest, ("native_witness",), ("entry",))
            for point, stage, digest in executions[:8]
        ]
        checks += [
            (point, stage, digest, ("native_structure",), ())
            for point, stage, digest in executions[8:18]
        ]
        return dict(
            scenario=scenario,
            state="completed",
            role_set="full",
            timer_mode="full",
            entrypoint="asgi_queued_submission",
            send_preparation="shell_http_no_recent_ui_hint",
            prompt_ordinal=ordinal,
            measurement_recipe_sha256="recipe",
            catalog_state="restored"
            if ordinal == 0 and scenario in {"fixed_tools", "routed_mcp"}
            else "fresh",
            durable_milestones=[],
            native_network=dict(round_trips_upper_bound=87) if oracle else None,
            timer=dict(
                failures=[],
                storage_check_coverage=dict(
                    visits=["native_read_visit", "native_write_visit", "native_fixed_read_visit"],
                    checks=["native_witness", "native_structure", "native_session_custody"],
                ),
                timeline=dict(
                    markers_ns=dict(
                        send_preparation_started=0,
                        request_received=1,
                        provider_request_sent=75,
                        turn_completed=100,
                        final_answer=100,
                    ),
                    executions_ns=executions,
                    rows_ns=[],
                    intervals_ns=[],
                    storage_visits_ns=[
                        (0, 20, 1, "native_read_visit", False),
                        (25, 90, 1, "native_write_visit", False),
                    ],
                    storage_check_executions_ns=checks,
                ),
            ),
        )

    def pairs(self, scenario="routed_mcp", *, oracle=True):
        identity = dict(
            database_id=123, instance_name="fixture", startup_time="fixed", pdb="FREEPDB1"
        )
        return [
            self.prompt(scenario, oracle=oracle, ordinal=0)
            | dict(
                source_artifact="same-core",
                scale="small",
                sample=index,
                database_restore=dict(
                    schema="owned-oracle-logical-restore.v1",
                    database_snapshot_kind="logical_schema_datapump",
                    database_restarted=False,
                    container_id="owned",
                    database_sha256="logical",
                    dump_sha256="dump",
                    instance_before=dict(identity),
                    instance_after=dict(identity),
                ),
                second_prompt=self.prompt(scenario, oracle=oracle, ordinal=1),
            )
            for index in range(3)
        ]

    def test_all_scenarios_enforce_both_phases_and_keep_sql_and_rpc_distinct(self):
        for scenario in budgets.SCENARIOS:
            with self.subTest(scenario=scenario):
                result, failures = budgets.require_oracle_first_budget(
                    self.pairs(scenario), self.pairs(scenario, oracle=False), scenario
                )
                self.assertEqual(failures, [])
                for phase in ("cold", "warm"):
                    self.assertEqual(result[phase]["sql_execution_ratio"], 1.25)
                    self.assertEqual(result[phase]["oracle"]["executions"], 50)
                    self.assertEqual(result[phase]["oracle"]["network_round_trips_upper_bound"], 87)
                    native, *_ = result[phase]["oracle"]["native_samples"]
                    self.assertEqual(native["native_witness_sql_per_visit"], 4)
                    self.assertEqual(native["structural_check_sql"], 10)
                    self.assertIn("local_send_ms", result[phase]["oracle"])
                    self.assertIn("local_final_ms", result[phase]["oracle"])

    def test_failed_warm_or_unmatched_source_recipe_sample_or_catalog_cannot_pass(self):
        cases = (
            ("source_artifact", "another-core"),
            ("measurement_recipe_sha256", "another-recipe"),
            ("sample", 1),
            ("scale", "short"),
        )
        for key, value in cases:
            oracle = self.pairs()
            oracle[0][key] = value
            with self.subTest(key=key), self.assertRaises(AssertionError):
                budgets.require_oracle_first_budget(oracle, self.pairs(oracle=False), "routed_mcp")
        for key, value in (
            ("state", "failed"),
            ("catalog_state", "restored"),
            ("prompt_ordinal", 0),
            ("timer_mode", "minimal"),
            ("measurement_recipe_sha256", "another-recipe"),
        ):
            oracle = self.pairs()
            oracle[0]["second_prompt"][key] = value
            with self.subTest(warm_key=key), self.assertRaises(AssertionError):
                budgets.require_oracle_first_budget(oracle, self.pairs(oracle=False), "routed_mcp")

    def test_all_exceeded_gates_are_retained_including_warm_only_failure(self):
        oracle = self.pairs()
        for sample in oracle:
            warm = sample["second_prompt"]["timer"]["timeline"]
            warm["executions_ns"] += [(51, "unattributed", "extra")] * 20
            warm["storage_check_executions_ns"] += [
                (51, "unattributed", "extra", ("native_witness", "native_structure"), ("write",))
            ]
        result, failures = budgets.require_oracle_first_budget(
            oracle, self.pairs(oracle=False), "routed_mcp"
        )
        self.assertEqual(result["warm"]["sql_execution_ratio"], 1.75)
        self.assertEqual(len(failures), 7)
        self.assertTrue(all("warm" in failure for failure in failures))
        self.assertTrue(any("structural check SQL 11 > 10" in failure for failure in failures))
        self.assertTrue(any("SQL/outer visit 4.500 > 4" in failure for failure in failures))

    def test_missing_coverage_unreconciled_checks_and_fake_segments_cannot_pass(self):
        sample = self.prompt("fixed_basic", oracle=True, ordinal=0)
        invalid = deepcopy(sample)
        invalid["timer"]["storage_check_coverage"]["checks"] = []
        with self.assertRaisesRegex(AssertionError, "coverage"):
            budgets.native_storage_counts(invalid)
        invalid = deepcopy(sample)
        invalid["timer"]["timeline"]["storage_check_executions_ns"].append(
            (99, "unattributed", "missing", ("native_witness",), ("end",))
        )
        with self.assertRaisesRegex(AssertionError, "reconcile"):
            budgets.native_storage_counts(invalid)
        invalid = deepcopy(sample)
        invalid["timer"]["timeline"]["storage_visits_ns"].append(
            (2, 3, 1, "counter_segment", False)
        )
        with self.assertRaisesRegex(AssertionError, "actual native"):
            budgets.native_storage_counts(invalid)

    def test_fixed_reads_are_visible_without_relaxing_witness_denominator(self):
        sample = self.prompt("fixed_basic", oracle=True, ordinal=0)
        sample["timer"]["timeline"]["storage_visits_ns"].append(
            (21, 24, 1, "native_fixed_read_visit", False)
        )
        counts = budgets.native_storage_counts(sample)
        self.assertEqual(counts["all_completed_outer_visits"], 3)
        self.assertEqual(counts["completed_fixed_read_visits"], 1)
        self.assertEqual(counts["completed_outer_visits"], 2)
        self.assertEqual(counts["native_witness_sql_per_visit"], 4)
        sample["timer"]["storage_check_coverage"]["visits"].remove("native_fixed_read_visit")
        with self.assertRaisesRegex(AssertionError, "coverage"):
            budgets.native_storage_counts(sample)

    def test_failed_and_partial_visits_do_not_inflate_denominator(self):
        sample = self.prompt("fixed_basic", oracle=True, ordinal=0)
        sample["timer"]["timeline"]["storage_visits_ns"] += [
            (10, 20, 2, "native_write_visit", True),
            (30, 101, 2, "native_read_visit", False),
        ]
        counts = budgets.native_storage_counts(sample)
        self.assertEqual(counts["completed_outer_visits"], 2)
        self.assertEqual(counts["failed_outer_visits"], 1)
        self.assertEqual(counts["partially_overlapping_visits"], 1)
        self.assertEqual(counts["native_witness_sql_per_visit"], 4)

    def test_restart_changed_instance_or_dump_and_missing_restore_proof_cannot_pass(self):
        for field, value in (
            ("database_restarted", True),
            ("schema", "physical-copy"),
            ("container_id", "other"),
            ("dump_sha256", "other-dump"),
            ("instance_before", None),
        ):
            oracle = self.pairs()
            oracle[0]["database_restore"][field] = value
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(AssertionError, "Oracle samples"),
            ):
                budgets.require_oracle_first_budget(oracle, self.pairs(oracle=False), "routed_mcp")
        oracle = self.pairs()
        oracle[0]["database_restore"]["instance_after"]["startup_time"] = "restarted"
        with self.assertRaisesRegex(AssertionError, "without instance restart"):
            budgets.require_oracle_first_budget(oracle, self.pairs(oracle=False), "routed_mcp")

    def test_registered_unstarted_claim_busy_keeps_raw_failures_and_counts(self):
        for scenario in budgets.SCENARIOS:
            oracle, sqlite = self.completed_busy_pairs(scenario)
            original = deepcopy((oracle, sqlite))
            result, failures = budgets.require_oracle_first_budget(oracle, sqlite, scenario)
            self.assertEqual(failures, [])
            self.assertEqual((oracle, sqlite), original)
            for phase in ("cold", "warm"):
                values = result[phase]["oracle"]
                self.assertEqual(values["executions"], 50)
                self.assertEqual(values["network_round_trips_upper_bound"], 87)
                self.assertEqual(
                    values["timer_failure_dispositions"],
                    [dict(raw_count=1, handled_unstarted_claim_busy=[0], fatal_count=0)] * 3,
                )

    def test_registered_origin_is_the_confirmed_prebody_busy_raise(self):
        import branespace

        root = Path(branespace.__file__).parent
        source = ast.parse((root / "data_layer/oracle/transactions/unit_of_work.py").read_text())
        self.assertTrue(
            any(
                isinstance(node, ast.ImportFrom)
                and node.module == "branespace.kernel.ports.substrate.transactions"
                and any(
                    item.name == "TransactionAdmissionBusy" and item.asname is None
                    for item in node.names
                )
                for node in source.body
            )
        )
        self.assertFalse(
            any(
                isinstance(node, ast.Name)
                and isinstance(node.ctx, ast.Store)
                and node.id == "TransactionAdmissionBusy"
                for node in ast.walk(source)
            )
        )
        transaction = next(
            node
            for node in ast.walk(source)
            if isinstance(node, ast.FunctionDef) and node.name == "_native_transaction"
        )
        self.assertEqual(
            budgets._QUEUE_CLAIM_BUSY_ORIGIN[-1],
            f"branespace.data_layer.oracle.transactions.unit_of_work:{transaction.name}",
        )
        assignments = [
            node
            for node in ast.walk(transaction)
            if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "TransactionAdmissionBusy"
        ]
        self.assertEqual(len(assignments), 1)
        parent = next(
            node
            for node in ast.walk(transaction)
            if isinstance(node, ast.If) and assignments[0] in node.body
        )
        self.assertEqual(ast.unparse(parent.test), "not entered and native_busy")
        self.assertEqual(
            ast.unparse(assignments[0]),
            "refusal = TransactionAdmissionBusy('Core write admission is busy.')",
        )
        self.assertEqual(ast.unparse(parent.body[1]), "self._unstarted_refusal = refusal")
        self.assertEqual(ast.unparse(parent.body[2]), "raise refusal from None")
        busy_sources = {
            (ast.unparse(handler.type), ast.unparse(node.value))
            for handler in ast.walk(transaction)
            if isinstance(handler, ast.ExceptHandler) and handler.type
            for node in handler.body
            if isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "native_busy" for t in node.targets)
        }
        self.assertEqual(
            busy_sources,
            {
                ("_WriterRowBusy", "True"),
                ("_WriterRowBusy", "lock_writer_namespace is _SERIALIZATION_ROW"),
                (
                    "_MaintenanceAdmissionBusy",
                    "defer_unstarted and admit_core_write is _MAINTENANCE_ADMISSION",
                ),
            },
        )
        handler = next(
            node
            for node in ast.walk(source)
            if isinstance(node, ast.ExceptHandler) and parent in node.body
        )
        position = handler.body.index(parent)
        self.assertEqual(ast.unparse(handler.body[position - 1]), "scope.outcome = 'rolled_back'")
        self.assertIsInstance(handler.body[position - 2], ast.Try)
        self.assertEqual(
            ast.unparse(handler.body[position - 2].body[0]),
            "self._rollback(require_active=entered)",
        )
        rollback_failure = handler.body[position - 2].handlers[0]
        self.assertTrue(
            any(
                isinstance(node, ast.Raise)
                and isinstance(node.exc, ast.Call)
                and isinstance(node.exc.func, ast.Name)
                and node.exc.func.id == "TransactionRollbackOutcomeUnknownError"
                for node in ast.walk(rollback_failure)
            )
        )
        self.assertEqual(
            ast.unparse(handler.body[position + 1].test),
            "entered and isinstance(primary, TransactionAdmissionBusy)",
        )
        self.assertEqual(
            ast.unparse(handler.body[position + 1].body[0].exc),
            "TransactionError('Transaction body failed after admission.')",
        )
        instrumentation = ast.parse(
            (root.parent / "tests/support/agents/performance/instrumentation.py").read_text()
        )
        stages = next(
            node.value
            for node in instrumentation.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "_STAGES" for target in node.targets
            )
        )
        self.assertIn(
            (
                "branespace.app.server.features.agents.agent_sessions.pending_inputs",
                "AppPendingInputEndpoint._claim_inventory",
                "input_claim",
            ),
            ast.literal_eval(stages),
        )

    def test_body_unknown_foreign_stage_type_or_origin_remains_fatal(self):
        replacements = (
            dict(error_type="TransactionError"),
            dict(error_type="TransactionRollbackOutcomeUnknownError"),
            dict(error_type="TransactionCommitOutcomeUnknownError"),
            dict(error_type="ForeignTransactionAdmissionBusy"),
            dict(stage="input_dispatch"),
            dict(
                source_sites=self.busy_failure()["source_sites"][:-1]
                + ["branespace.data_layer.oracle.transactions.unit_of_work:transaction_body:356"]
            ),
            dict(source_sites=["foreign.claim:claim:1"] + self.busy_failure()["source_sites"]),
            dict(source_sites=self.busy_failure()["source_sites"][-1:]),
            dict(
                source_sites=self.busy_failure()["source_sites"][:-1]
                + ["foreign.unit_of_work:transaction:354"]
            ),
            dict(
                source_sites=self.busy_failure()["source_sites"][:-1]
                + ["branespace.data_layer.oracle.transactions.unit_of_work:_native_transaction:0"]
            ),
            dict(
                source_sites=self.busy_failure()["source_sites"][:-1]
                + [
                    "branespace.data_layer.oracle.transactions.unit_of_work:_native_transaction:unknown"
                ]
            ),
            dict(source_sites=None),
            dict(unknown_extra_proof=True),
        )
        for replacement in replacements:
            with self.subTest(replacement=replacement):
                oracle, sqlite = self.completed_busy_pairs()
                oracle[0]["timer"]["failures"][0].update(replacement)
                _, failures = budgets.require_oracle_first_budget(oracle, sqlite, "routed_mcp")
                self.assertIn("oracle cold: timer recorded a failure", failures)

    def test_missing_sequence_proof_or_unknown_outcome_does_not_exempt_busy(self):
        for field, value in (
            ("model_requests", 4),
            ("model_requests", True),
            ("mcp_requests", 3),
            ("mcp_methods", ["tools/call", "tools/list"]),
            ("mcp_methods", None),
        ):
            with self.subTest(field=field):
                oracle, sqlite = self.completed_busy_pairs()
                oracle[0][field] = value
                _, failures = budgets.require_oracle_first_budget(oracle, sqlite, "routed_mcp")
                self.assertIn("oracle cold: timer recorded a failure", failures)
        oracle, sqlite = self.completed_busy_pairs()
        oracle[0]["state"] = "outcome_unknown"
        with self.assertRaisesRegex(AssertionError, "incomplete"):
            budgets.require_oracle_first_budget(oracle, sqlite, "routed_mcp")

    def test_unrelated_core_change_and_valid_line_shift_preserve_contract(self):
        oracle, sqlite = self.completed_busy_pairs()
        for sample in oracle + sqlite:
            sample["source_artifact"] = "another-matching-verified-core"
        for sample in oracle:
            for prompt in (sample, sample["second_prompt"]):
                failure = prompt["timer"]["failures"][0]
                failure["source_sites"] = [
                    f"{site.rpartition(':')[0]}:999" for site in failure["source_sites"]
                ]
        original = deepcopy((oracle, sqlite))
        _, failures = budgets.require_oracle_first_budget(oracle, sqlite, "routed_mcp")
        self.assertEqual(failures, [])
        self.assertEqual((oracle, sqlite), original)

    def test_sqlite_busy_requires_its_own_prebody_origin_and_preserves_all_costs(self):
        oracle, sqlite = self.completed_busy_pairs()
        sites = [origin + ":17" for origin in budgets._SQLITE_CLAIM_BUSY_ORIGIN]
        sqlite[0]["timer"]["failures"] = [self.busy_failure() | {"source_sites": sites}]
        raw = deepcopy(sqlite)
        result, failures = budgets.require_oracle_first_budget(oracle, sqlite, "routed_mcp")
        self.assertEqual(failures, [])
        self.assertEqual(
            result["cold"]["sqlite"]["timer_failure_dispositions"][0],
            dict(raw_count=1, handled_unstarted_claim_busy=[0], fatal_count=0),
        )
        self.assertEqual(sqlite, raw)
        for source in (sites[:-1], [*sites[:-1], "fake:_admitted_writer:17"]):
            sqlite[0]["timer"]["failures"][0]["source_sites"] = source
            _, failures = budgets.require_oracle_first_budget(oracle, sqlite, "routed_mcp")
            self.assertIn("sqlite cold: timer recorded a failure", failures)

    def test_other_engine_mixed_failure_and_saturation_cannot_be_hidden(self):
        oracle, sqlite = self.completed_busy_pairs()
        sqlite[0]["timer"]["failures"] = [self.busy_failure()]
        _, failures = budgets.require_oracle_first_budget(oracle, sqlite, "routed_mcp")
        self.assertIn("sqlite cold: timer recorded a failure", failures)
        oracle, sqlite = self.completed_busy_pairs()
        oracle[0]["timer"]["failures"].append(
            dict(stage="input_claim", error_type="ValueError", source_sites=[])
        )
        result, failures = budgets.require_oracle_first_budget(oracle, sqlite, "routed_mcp")
        self.assertIn("oracle cold: timer recorded a failure", failures)
        self.assertEqual(
            result["cold"]["oracle"]["timer_failure_dispositions"][0],
            dict(raw_count=2, handled_unstarted_claim_busy=[0], fatal_count=1),
        )
        oracle, sqlite = self.completed_busy_pairs()
        oracle[0]["timer"]["failures"] = [self.busy_failure()] * 64
        _, failures = budgets.require_oracle_first_budget(oracle, sqlite, "routed_mcp")
        self.assertIn("oracle cold: timer recorded a failure", failures)

    def test_handled_busy_never_removes_sql_or_inflates_visit_denominator(self):
        oracle, sqlite = self.completed_busy_pairs()
        for sample in oracle:
            warm = sample["second_prompt"]["timer"]["timeline"]
            warm["executions_ns"] += [(51, "input_claim", "busy-sql")] * 20
            warm["storage_check_executions_ns"] += [
                (51, "input_claim", "busy-sql", ("native_witness", "native_structure"), ("entry",))
            ]
            warm["storage_visits_ns"].append((30, 40, 2, "native_write_visit", True))
        original = deepcopy(oracle)
        result, failures = budgets.require_oracle_first_budget(oracle, sqlite, "routed_mcp")
        self.assertEqual(oracle, original)
        self.assertEqual(len(failures), 7)
        self.assertEqual(result["warm"]["sql_execution_ratio"], 1.75)
        self.assertTrue(any("structural check SQL 11 > 10" in item for item in failures))
        self.assertTrue(any("SQL/outer visit 4.500 > 4" in item for item in failures))
        self.assertEqual(result["warm"]["oracle"]["native_samples"][0]["failed_outer_visits"], 1)
        self.assertEqual(result["warm"]["oracle"]["native_samples"][0]["completed_outer_visits"], 2)


class StatementAcquisitionTests(unittest.TestCase):
    def capture(self, *, enabled=True, depth=10, maximum_frames=64):
        class Cursor:
            def execute(self, statement, parameters=None):
                return self

            def fetchall(self):
                return [("private result",)]

        executor = ModuleType("branespace.data_layer.fixture.parents")
        exec(
            "def _read(cursor):\n cursor.execute('SELECT private_text')\n return cursor.fetchall()",
            executor.__dict__,
        )
        callers = []
        for name in ("invocations", "source_graphs"):
            module = ModuleType("branespace.data_layer.fixture." + name)
            module.__dict__["read"] = executor._read
            exec("def acquire(cursor):\n return read(cursor)", module.__dict__)
            callers.append(module.acquire)
        wrappers = ModuleType("branespace.app.fixture")
        source = "def wrapper0(call, cursor):\n return call(cursor)\n"
        for index in range(1, depth):
            source += (
                f"def wrapper{index}(call, cursor):\n return wrapper{index - 1}(call, cursor)\n"
            )
        exec(source, wrappers.__dict__)
        outer = getattr(wrappers, f"wrapper{depth - 1}")

        def stage():
            for call in (callers[0], callers[1], callers[1]):
                outer(call, Cursor())

        timer = StageTimer(
            capture_statement_callsites=enabled, maximum_statement_callsite_frames=maximum_frames
        )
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
            self.assertEqual(
                budgets.statement_executions(
                    snapshot,
                    stage="context_source_graphs",
                    source_sites=(
                        "branespace.data_layer.fixture.parents:_read",
                        f"branespace.data_layer.fixture.{caller}:acquire",
                    ),
                ),
                expected,
            )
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
        self.assertTrue(
            all(
                any(":wrapper99:" in site for site in row["source_sites"])
                for row in snapshot["statement_callsites"]
            )
        )
        for value in (15, 257, True, 64.0):
            with self.assertRaises(ValueError):
                StageTimer(maximum_statement_callsite_frames=value)


class DiagnosticSampleTests(unittest.TestCase):
    def sample(self, scenario="routed_mcp"):
        return dict(
            scenario=scenario,
            state="completed",
            timer_mode="full",
            entrypoint="asgi_queued_submission",
            durable_milestones=[{}],
            query_plans=[],
            timer=dict(
                timeline=dict(
                    markers_ns=dict(
                        send_preparation_started=0,
                        request_received=10,
                        provider_request_sent=20,
                        turn_completed=30,
                        final_answer=40,
                    ),
                    executions_ns=[
                        (5, "send_preparation", "digest"),
                        (35, "input_settlement", "digest"),
                    ],
                    rows_ns=[(5, 1), (35, 1)],
                    intervals_ns=[],
                )
            ),
        )

    def test_single_sample_includes_send_preparation_and_post_turn_answer_work(self):
        sample = self.sample()
        with patch.object(budgets, "median", side_effect=AssertionError("not a median")):
            counts = budgets.require_diagnostic_counts(sample, "routed_mcp")
        self.assertEqual(
            (counts["executions"], counts["before_send_executions"], counts["rows"]), (2, 1, 2)
        )
        self.assertEqual(counts["local_final_ms"], 40 / 1e6)
        with self.assertRaisesRegex(AssertionError, "three samples"):
            budgets.require_scenario_budget([sample], "routed_mcp")

    def test_diagnostic_rejects_each_existing_count_ceiling_without_a_fake_median(self):
        for scenario, limits in budgets.SCENARIOS.items():
            for key in ("executions", "before_send_executions", "rows", "events"):
                sample = self.sample(scenario)
                timeline = sample["timer"]["timeline"]
                if key in {"executions", "before_send_executions"}:
                    timeline["executions_ns"] = [(5, "send_preparation", "digest")] * (
                        limits[key] + 1
                    )
                elif key == "rows":
                    timeline["rows_ns"] = [(5, limits[key] + 1)]
                else:
                    sample["durable_milestones"] = [{}] * (limits[key] + 1)
                with (
                    self.subTest(scenario=scenario, metric=key),
                    self.assertRaisesRegex(AssertionError, key),
                ):
                    budgets.require_diagnostic_counts(sample, scenario)

    def test_unknown_and_zero_budget_stages_and_extra_history_are_rejected(self):
        for stage, limit in (*budgets.STAGE_EXECUTIONS.items(), ("new_stage", 0)):
            sample = self.sample()
            sample["timer"]["timeline"]["executions_ns"] = [(5, stage, "digest")] * (limit + 1)
            with (
                self.subTest(stage=stage),
                self.assertRaisesRegex(AssertionError, "stage " + stage),
            ):
                budgets.require_diagnostic_counts(sample, "routed_mcp")
        sample = self.sample()
        sample["timer"]["timeline"]["intervals_ns"] = [(5, 10, "history", "stage", ())] * 4
        with self.assertRaisesRegex(AssertionError, "history_builds_before_send"):
            budgets.require_diagnostic_counts(sample, "routed_mcp")

    def test_incomplete_minimal_direct_or_failed_sample_cannot_pass(self):
        for key, value in (
            ("state", "failed"),
            ("timer_mode", "minimal"),
            ("entrypoint", "asgi_submission"),
            ("scenario", "other"),
        ):
            with self.subTest(key=key), self.assertRaises(AssertionError):
                budgets.require_diagnostic_counts(self.sample() | {key: value}, "routed_mcp")
        for marker in self.sample()["timer"]["timeline"]["markers_ns"]:
            sample = self.sample()
            del sample["timer"]["timeline"]["markers_ns"][marker]
            with (
                self.subTest(marker=marker),
                self.assertRaisesRegex(AssertionError, "final answer"),
            ):
                budgets.require_diagnostic_counts(sample, "routed_mcp")

    def test_missing_or_bad_query_plan_is_a_rejection(self):
        for plans in (
            None,
            [{"growing_table_scans": ["scan"]}],
            [{"error": "Unavailable"}],
            [{"unverified": True}],
        ):
            sample = self.sample() | {"query_plans": plans}
            with (
                self.subTest(plans=plans),
                self.assertRaisesRegex(AssertionError, "unverified plans"),
            ):
                budgets.require_diagnostic_counts(sample, "routed_mcp")

    def test_single_sample_wall_time_is_only_diagnostic(self):
        sample = self.sample()
        sample["timer"]["timeline"]["markers_ns"].update(
            provider_request_sent=10**12,
            turn_completed=10**12,
            final_answer=10**12,
        )
        self.assertGreater(
            budgets.require_diagnostic_counts(sample, "routed_mcp")["local_send_ms"],
            budgets.SCENARIOS["routed_mcp"]["local_send_ms"],
        )
