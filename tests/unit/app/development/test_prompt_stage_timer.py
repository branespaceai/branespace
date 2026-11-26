"""The diagnostic timer must preserve function identity and record no content."""

import json
import sys
import threading
import unittest
from contextlib import contextmanager, suppress
from datetime import datetime
from threading import Thread
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from tests.support.agents.performance import timer as current
from tests.support.agents.performance.timer import StageTimer, _duration


class PromptStageTimerTests(unittest.TestCase):
    def test_oracle_registry_includes_private_fixed_read_lifetime(self):
        from inspect import unwrap

        from branespace.data_layer.oracle.transactions.fixed_reads import _snapshot
        from tests.support.agents.performance.instrumentation import _oracle_checks

        timer = StageTimer()
        _oracle_checks(timer)
        code = unwrap(_snapshot).__code__
        self.assertEqual(timer._watches[code].kind, "storage_visit")
        self.assertEqual(timer._watches[code].label, "native_fixed_read_visit")
        self.assertEqual(timer._storage_reason_codes[code], "entry")

    def test_native_visits_span_generator_yield_and_separate_check_reasons(self):
        now = [0]

        class Cursor:
            def execute(self, statement):
                now[0] += 1_000_000
                return self

        def witness():
            Cursor().execute("BEGIN private_native_check; END;")

        def callback():
            witness()

        def write():
            callback()

        @contextmanager
        def visit():
            witness()
            yield
            witness()

        timer = StageTimer(clock=lambda: now[0])
        timer.watch(Cursor.execute, kind="native_statement", label="execute")
        timer.watch(witness, kind="storage_check", label="native_witness")
        timer.watch(visit.__wrapped__, kind="storage_visit", label="native_read_visit")
        timer.storage_check_reasons(
            ((visit.__wrapped__, "entry"), (write, "write"), (callback, "callback"))
        )
        with timer, visit():
            callback()
            write()
        result = timer.snapshot(include_timeline=True)
        (visit_row,) = result["timeline"]["storage_visits_ns"]
        self.assertEqual(
            (visit_row[0], visit_row[1], visit_row[3], visit_row[4]),
            (0, 4_000_000, "native_read_visit", False),
        )
        checks = result["timeline"]["storage_check_executions_ns"]
        self.assertEqual(len(checks), len(result["timeline"]["executions_ns"]))
        self.assertEqual(
            [row[4] for row in checks], [("entry",), ("callback",), ("write",), ("end",)]
        )
        self.assertNotIn("private", json.dumps(result))

    def test_failed_visit_is_not_counted_as_success_and_partial_visit_is_rejected(self):
        @contextmanager
        def visit():
            yield

        timer = StageTimer()
        timer.watch(visit.__wrapped__, kind="storage_visit", label="native_read_visit")
        with timer, self.assertRaises(ValueError), visit():
            raise ValueError("private failure")
        (row,) = timer.snapshot(include_timeline=True)["timeline"]["storage_visits_ns"]
        self.assertTrue(row[4])
        pending = visit()
        timer = StageTimer()
        timer.watch(visit.__wrapped__, kind="storage_visit", label="native_read_visit")
        with self.assertRaisesRegex(RuntimeError, "outlived"), timer:
            pending.__enter__()
        pending.__exit__(None, None, None)

    def test_native_sql_categories_keep_bundled_audits_and_separate_currentness(self):
        from tests.support.agents.performance.instrumentation import _statement_checks

        class Cursor:
            def execute(self, statement):
                return self

        def eligibility():
            Cursor().execute("SELECT SYS_CONTEXT('USERENV','SESSION_USER') FROM dual")
            Cursor().execute("SELECT privilege FROM session_privs")

        def physical_audit():
            Cursor().execute("BEGIN SELECT complete INTO :private FROM core_schema_current; END;")

        timer = StageTimer(
            statement_check_classifier=_statement_checks,
            statement_check_labels=(
                "native_structure",
                "native_session_custody",
                "native_schema_currentness",
            ),
        )
        timer.watch(Cursor.execute, kind="native_statement", label="execute")
        timer.watch(eligibility, kind="storage_check", label="native_structure")
        timer.watch(physical_audit, kind="storage_check", label="native_structure")
        with timer:
            eligibility()
            physical_audit()
            Cursor().execute("SELECT revision FROM core_schema_current")
            Cursor().execute("SELECT privilege FROM session_privs")
            Cursor().execute("SELECT trigger_body FROM all_triggers")
            Cursor().execute("SELECT revision FROM oracle_storage_changes")
            Cursor().execute("SELECT role FROM session_roles")
        result = timer.snapshot(include_timeline=True)
        checks = result["timeline"]["storage_check_executions_ns"]
        self.assertEqual(len(checks), 7)
        self.assertEqual(sum("native_structure" in row[3] for row in checks), 5)
        self.assertEqual(sum("native_session_custody" in row[3] for row in checks), 2)
        self.assertEqual(sum("native_schema_currentness" in row[3] for row in checks), 2)
        self.assertEqual(len(result["timeline"]["executions_ns"]), 8)
        self.assertNotIn("private", json.dumps(result))

    def test_approval_wait_attributes_executions_and_keeps_repeated_model_sends(self):
        now = [0]

        class Cursor:
            def execute(self, statement):
                now[0] += 1_000_000
                return self

        def send(self):
            now[0] += 1_000_000

        timer = StageTimer(clock=lambda: now[0])
        timer.watch(Cursor.execute, kind="native_statement", label="execute")
        timer.watch(send, kind="send", label="model_request")
        timer.model_ports((12345,))
        connection = SimpleNamespace(
            host="localhost", port=12345, _buffer=[b"POST /tools HTTP/1.1"]
        )
        with timer:
            send(connection)
            timer.mark("approval_requested")
            Cursor().execute("SELECT private_column")
            worker = Thread(target=lambda: Cursor().execute("SELECT other_private_column"))
            worker.start()
            worker.join()
            now[0] += 10_000_000_000
            timer.mark("approval_submitted")
            send(connection)
            timer.mark("final_answer")
        (wait,) = timer.approval_waits()
        self.assertEqual(wait["waiting_thread_executions"], 1)
        self.assertEqual(sum(wait["executions_by_thread"].values()), 2)
        events = timer.tool_cycles([])
        self.assertEqual(sum(row["event"] == "provider_request_sent" for row in events), 2)
        self.assertEqual(events[-1]["event"], "final_answer")
        self.assertNotIn("private", json.dumps(timer.snapshot(include_timeline=True)))

    def test_send_preparation_is_a_separate_window_before_the_submission(self):
        now = [0]
        timer = StageTimer(clock=lambda: now[0])
        with timer:
            timer.mark("send_preparation_started")
            now[0] = 10_000_000
            timer.mark("send_preparation_completed")
            now[0] = 11_000_000
            timer.mark("request_received")
            now[0] = 15_000_000
            timer.mark("provider_request_sent")
        windows = timer.windows([])
        self.assertEqual(
            windows[0]["stage"], "send_preparation_started_to_send_preparation_completed"
        )
        self.assertEqual(windows[0]["wall_ms"], 10)
        self.assertEqual(sum(row["wall_ms"] for row in windows), 15)

    def test_parallel_cpu_cannot_erase_another_threads_wait(self):
        from tests.support.agents.performance.timer import _cpu_duration

        rows = [
            (1, 0, 8, "stage", "stage", ("stage",), 0, 10),
            (2, 0, 5, "stage", "stage", ("stage",), 0, 10),
        ]
        self.assertEqual(_cpu_duration(rows), 13)
        self.assertEqual(_cpu_duration(rows, wall=True), 20)
        self.assertEqual(_cpu_duration(rows, wall=True) - _cpu_duration(rows), 7)

    def test_waiting_is_not_reported_as_python_computing(self):
        wall, cpu = [0], [0]

        def decode():
            wall[0] += 2_000_000
            cpu[0] += 2_000_000

        def stage():
            wall[0] += 21_000_000
            cpu[0] += 1_000_000
            decode()

        timer = StageTimer(
            clock=lambda: wall[0], thread_clock=lambda: cpu[0], process_clock=lambda: cpu[0]
        )
        timer.watch(stage, kind="stage", label="preparation")
        timer.watch(decode, kind="decode", label="json_decode")
        with timer:
            timer.mark("request_received")
            stage()
            timer.mark("provider_request_sent")
        result = timer.snapshot()
        row = next(row for row in result["stages"] if row["stage"] == "preparation")
        self.assertEqual((row["wall_ms"], row["computing_ms"], row["waiting_ms"]), (23, 3, 20))
        self.assertEqual((row["remainder_computing_ms"], row["remainder_waiting_ms"]), (1, 20))
        self.assertEqual(result["markers_computing_ms"]["provider_request_sent"], 3)
        self.assertEqual(sum(row["computing_ms"] for row in timer.windows([])), 3)

    def test_shared_driver_wrapper_is_observed_without_calling_its_documentation_function(self):
        from functools import wraps

        now = [0]

        def sync_operation(f):
            @wraps(f)
            def wrapper(self, *args):
                now[0] += 2_000_000
                return self if f.__name__ == "execute" else [("private-result",)]

            return wrapper

        class Cursor:
            @sync_operation
            def execute(self):
                raise AssertionError("The driver never calls this body.")

            @sync_operation
            def fetchall(self):
                raise AssertionError("The driver never calls this body.")

            @sync_operation
            def close(self):
                raise AssertionError("An unrelated wrapper must not become a statement.")

        cursor, timer = Cursor(), StageTimer(clock=lambda: now[0])
        timer.watch_native_statement(Cursor.execute)
        timer.watch_native_statement(Cursor.fetchall)
        with timer:
            cursor.execute("SELECT private_column")
            cursor.fetchall()
            cursor.close()
        result = timer.snapshot()
        self.assertEqual(result["statements"][0]["executions"], 1)
        self.assertEqual(result["statements"][0]["statement_ms"], 4)
        self.assertEqual(result["statements"][0]["rows_fetched"], 1)
        self.assertNotIn("private", json.dumps(result))

    def test_direct_native_sql_is_counted_without_double_counting_leased_calls(self):
        now = [0]

        class Cursor:
            def execute(self, statement, parameters=None):
                now[0] += 2_000_000
                return self

            def fetchall(self):
                now[0] += 1_000_000
                return [("private-result",)]

        def invoke(call, *args):
            return call(*args)

        cursor, timer = Cursor(), StageTimer(clock=lambda: now[0])
        timer.watch(Cursor.execute, kind="native_statement", label="execute")
        timer.watch(Cursor.fetchall, kind="native_statement", label="fetchall")
        timer.watch(invoke, kind="statement", label="leased_statement")
        with timer:
            cursor.execute("SELECT private_column", {"secret": "private-value"})
            cursor.fetchall()
            invoke(cursor.execute, "SELECT private_column", {"secret": "private-value"})
            invoke(cursor.fetchall)
        result = timer.snapshot(include_timeline=True)
        self.assertEqual(result["statements"][0]["executions"], 2)
        self.assertEqual(result["statements"][0]["statement_ms"], 6)
        self.assertEqual(result["statements"][0]["rows_fetched"], 2)
        self.assertEqual(len(result["timeline"]["statements_ns"]), 4)
        self.assertEqual(len(result["timeline"]["executions_ns"]), 2)
        self.assertNotIn("private", json.dumps(result))

    def test_nested_and_threaded_work_keeps_original_functions_and_no_arguments(self):
        def decode(secret):
            return secret.upper()

        def stage(secret):
            return decode(secret)

        original = stage
        timer = StageTimer()
        timer.watch(stage, kind="stage", label="preparation")
        timer.watch(decode, kind="decode", label="json_decode")
        with timer:
            timer.mark("request_received")
            self.assertEqual(stage("private-sentinel"), "PRIVATE-SENTINEL")
            thread = Thread(target=stage, args=("other-private-sentinel",))
            thread.start()
            thread.join()
        result = timer.snapshot()
        self.assertIs(stage, original)
        self.assertNotIn("sentinel", json.dumps(result))
        self.assertEqual(
            next(row["calls"] for row in result["calls"] if row["boundary"] == "preparation"), 2
        )
        self.assertGreaterEqual(result["stages"][0]["wall_ms"], result["stages"][0]["decode_ms"])

    def test_failed_stage_is_closed_and_failure_text_is_not_recorded(self):
        def stage():
            raise ValueError("private-failure")

        timer = StageTimer()
        timer.watch(stage, kind="stage", label="preparation")
        with timer, self.assertRaises(ValueError):
            stage()
        result = timer.snapshot()
        self.assertNotIn("private-failure", json.dumps(result))
        self.assertEqual(
            result["failures"],
            [dict(stage="preparation", error_type="ValueError", source_sites=[])],
        )

    def test_interval_union_does_not_double_count_overlap(self):
        self.assertEqual(_duration([(0, 10), (2, 5), (8, 12), (20, 25)]), 17)

    def test_overflow_cannot_be_reported_as_complete(self):
        def stage():
            pass

        timer = StageTimer(maximum_intervals=1)
        timer.watch(stage, kind="stage", label="preparation")
        with timer:
            stage()
            stage()
        with self.assertRaisesRegex(RuntimeError, "overflowed"):
            timer.snapshot()

    def test_windows_cover_unwatched_gaps_and_partition_all_elapsed_time(self):
        tick = iter((0, 1_000_000, 4_000_000, 10_000_000))
        timer = StageTimer(clock=lambda: next(tick))
        with timer:
            timer.mark("request_received")
            timer.mark("provider_request_sent")
        result = timer.snapshot()
        datetime.fromisoformat(result["wall_started_at"])
        windows = timer.windows([])
        self.assertEqual([row["wall_ms"] for row in windows], [4, 6])
        self.assertEqual(sum(row["remainder_ms"] for row in windows), 10)

    def test_classifier_and_destination_sends_are_distinct_and_failed_sends_do_not_count(self):
        def send(self):
            if self.fail:
                raise OSError("private-network-error")

        timer = StageTimer()
        timer.watch(send, kind="send", label="model_request")
        timer.model_ports((12345,))
        connection = SimpleNamespace(
            host="127.0.0.1", port=12345, fail=True, _buffer=[b"POST /route HTTP/1.1"]
        )
        with timer:
            with self.assertRaises(OSError):
                send(connection)
            self.assertNotIn("classifier_request_sent", timer._marks)
            connection.fail = False
            send(connection)
            connection._buffer = [b"POST /tools HTTP/1.1"]
            send(connection)
        result = timer.snapshot()
        self.assertLess(
            result["markers_ms"]["classifier_request_sent"],
            result["markers_ms"]["provider_request_sent"],
        )
        self.assertNotIn("private-network-error", json.dumps(result))

    def test_network_is_separate_and_terminal_window_requires_terminal_evidence(self):
        now = [0]

        def network(secret):
            now[0] += 4_000_000

        def stage():
            network("private-network-content")
            now[0] += 1_000_000

        timer = StageTimer(clock=lambda: now[0])
        timer.watch(stage, kind="stage", label="tool")
        timer.watch(network, kind="network", label="network_receive")
        with timer:
            stage()
        result = timer.snapshot()
        self.assertEqual(result["stages"][0]["network_ms"], 4)
        self.assertEqual(result["stages"][0]["remainder_ms"], 1)
        at = result["wall_started_at"]
        events = [dict(event_type="kernel.job.state_changed", created_at=at, job_terminal=False)]
        self.assertFalse(any("job_terminal" in row["stage"] for row in timer.windows(events)))
        events.append(dict(event_type="kernel.job.state_changed", created_at=at, job_terminal=True))
        self.assertTrue(any("job_terminal" in row["stage"] for row in timer.windows(events)))
        self.assertNotIn("private-network-content", json.dumps(result))

    def test_optional_timeline_retains_only_offsets_labels_and_counts(self):
        now = [0]

        def stage(secret):
            now[0] += 5_000_000

        timer = StageTimer(clock=lambda: now[0])
        timer.watch(stage, kind="stage", label="tool")
        with timer:
            stage("private-sentinel")
        self.assertNotIn("timeline", timer.snapshot())
        result = timer.snapshot(include_timeline=True)
        self.assertEqual(
            result["timeline"]["intervals_ns"], [(0, 5_000_000, "tool", "stage", ("tool",))]
        )
        self.assertNotIn("sentinel", json.dumps(result))

    def test_private_mcp_module_discovery_does_not_require_sys_modules(self):
        import sys
        import weakref

        from tests.support.agents.performance.timer import retained_mcp_modules

        class PrivateModule(ModuleType):
            pass

        module = PrivateModule("_synthetic_private_mcp")
        module.__file__ = "/synthetic/branespace_mcp_http.py"
        proxy = weakref.proxy(module)
        self.assertNotIn(module.__name__, sys.modules)
        found = retained_mcp_modules()
        self.assertIn(module, found)
        self.assertTrue(all(item is not proxy for item in found))


class SendPreparationTests(unittest.TestCase):
    def run_preparation(self, *, latest, response=None):
        from unittest.mock import Mock

        from tests.support.agents.performance.preparation import prepare_send

        profile = dict(
            preset_id="fixture",
            revision="revision",
            status="active",
            function_tool_binding_set_digest="digest",
            function_tool_bindings=[
                dict(source_id="source", connection_id="connection", source_class="remote_mcp"),
            ],
        )
        calls = []

        def get(path, **kwargs):
            self.assertNotIn("idempotency-key", {key.lower() for key in kwargs["headers"]})
            calls.append(("get", path))
            body = (
                dict(operation=latest)
                if path.endswith("catalog-operations")
                else dict(
                    authority_requirement_id="review",
                    selection_revision=1,
                    grant_revision=2,
                    grant_status="active",
                    expires_in_seconds=60,
                )
                if path.endswith("catalog-authority")
                else profile
            )
            return SimpleNamespace(status_code=200, json=lambda: body)

        def post(path, **kwargs):
            self.assertNotIn("idempotency-key", {key.lower() for key in kwargs["headers"]})
            self.assertNotEqual(kwargs["json"]["idempotency_key"], "queued-turn-key")
            calls.append(("post", path))
            return SimpleNamespace(status_code=200, json=lambda: response)

        client = Mock(get=get, post=post)
        metadata = dict(scenarios=dict(tool_preset_id="fixture", tool_revision="revision"))
        return lambda: prepare_send(
            SimpleNamespace(client=client),
            metadata,
            scenario="fixed_tools",
            headers={"Idempotency-Key": "queued-turn-key"},
        ), calls

    def test_fresh_catalog_uses_the_shell_profile_latest_profile_sequence(self):
        from time import time_ns

        run, calls = self.run_preparation(
            latest=dict(
                status="observed",
                dispatch_status="started",
                catalog_available=False,
                expires_at_epoch_ms=time_ns() // 1_000_000 + 120_000,
            )
        )
        run()
        self.assertEqual(
            [(method, path.rsplit("/", 1)[-1]) for method, path in calls],
            [("get", "fixture"), ("get", "catalog-operations"), ("get", "fixture")],
        )

    def test_expired_catalog_refreshes_existing_authority_once_before_submission(self):
        from time import time_ns

        run, calls = self.run_preparation(
            latest=dict(
                status="observed",
                dispatch_status="started",
                catalog_available=True,
                diagnostic_code=None,
                expires_at_epoch_ms=1,
            ),
            response=dict(
                status="observed",
                dispatch_status="started",
                catalog_available=True,
                expires_at_epoch_ms=time_ns() // 1_000_000 + 120_000,
            ),
        )
        run()
        self.assertEqual(
            [(method, path.rsplit("/", 1)[-1]) for method, path in calls],
            [
                ("get", "fixture"),
                ("get", "catalog-operations"),
                ("get", "catalog-authority"),
                ("get", "fixture"),
                ("post", "catalog-operations"),
                ("get", "fixture"),
            ],
        )

    def test_uncertain_catalog_preparation_cannot_issue_or_retry_a_refresh(self):
        run, calls = self.run_preparation(
            latest=dict(
                status="dispatch_started",
                dispatch_status="unknown",
                catalog_available=False,
                expires_at_epoch_ms=None,
            )
        )
        with self.assertRaises(RuntimeError):
            run()
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(method == "get" for method, _ in calls))


class PromptBudgetTests(unittest.TestCase):
    def test_final_answer_includes_work_after_turn_completion(self):
        from tests.support.agents.performance.budgets import sample_counts

        sample = self.sample()
        timeline = sample["timer"]["timeline"]
        timeline["markers_ns"]["final_answer"] = 20_000_000
        timeline["executions_ns"].append((19_000_000, "function_tool_turn", "hash"))
        self.assertEqual(sample_counts(sample)["executions"], 2)
        self.assertEqual(sample_counts(sample)["local_final_ms"], 20)

    def test_engine_ratio_uses_warm_pair_and_reports_cold_ratio(self):
        from tests.support.agents.performance.oracle_homes import compare_pair

        sqlite = [
            self.sample(send_ms=2) | {"second_prompt": self.sample(send_ms=1)} for _ in range(3)
        ]
        oracle = [
            self.sample(send_ms=20) | {"second_prompt": self.sample(send_ms=1.5)} for _ in range(3)
        ]
        result = compare_pair(oracle, sqlite)
        self.assertEqual(result["cold_ratio"], 10)
        self.assertEqual(result["warm_ratio"], 1.5)
        del oracle[0]["second_prompt"]
        with self.assertRaisesRegex(ValueError, "missing warm sample"):
            compare_pair(oracle, sqlite)

    def test_send_preparation_cannot_be_subtracted_from_the_budget(self):
        from tests.support.agents.performance.budgets import sample_counts

        sample = self.sample(send_ms=20)
        timeline = sample["timer"]["timeline"]
        timeline["markers_ns"].update(send_preparation_started=0, request_received=10_000_000)
        counts = sample_counts(sample)
        self.assertEqual(counts["local_send_ms"], 20)
        self.assertEqual(counts["before_send_executions"], 1)
        self.assertEqual(counts["rows"], 1)

    def sample(self, scenario="routed_mcp", *, send_ms=1, executions=1, rows=1, events=1):
        return dict(
            scenario=scenario,
            state="completed",
            durable_milestones=[{}] * events,
            timer=dict(
                stages=[dict(stage="input_admission", wall_ms=1)],
                timeline=dict(
                    markers_ns=dict(
                        request_received=0,
                        provider_request_sent=int(send_ms * 1_000_000),
                        turn_completed=int((send_ms + 1) * 1_000_000),
                    ),
                    executions_ns=[(0, "input_admission", "digest")] * executions,
                    rows_ns=[(0, rows)],
                    intervals_ns=[],
                ),
            ),
        )

    def test_counts_separate_execution_from_fetch_and_clip_at_completed_turn(self):
        from tests.support.agents.performance.budgets import sample_counts

        sample = self.sample(send_ms=2)
        timeline = sample["timer"]["timeline"]
        timeline["executions_ns"] += [
            (2_500_000, "input_claim", "other"),
            (3_500_000, "unattributed", "after"),
        ]
        timeline["statements_ns"] = [(0, 1, "input_admission", "fetch")] * 10
        timeline["rows_ns"] += [(2_500_000, 4), (3_500_000, 20)]
        value = sample_counts(sample)
        self.assertEqual(
            (value["executions"], value["before_send_executions"], value["rows"]), (2, 1, 5)
        )
        self.assertEqual(value["stages"], {"input_admission": 1, "input_claim": 1})

    def test_routed_history_walk_budget_includes_router_and_stops_at_destination(self):
        from tests.support.agents.performance.budgets import require_scenario_budget

        sample = self.sample("routed_mcp", send_ms=2)
        intervals = sample["timer"]["timeline"]["intervals_ns"]
        intervals.extend((0, 1, "history", "stage", ["history"]) for _ in range(3))
        intervals.append((3_000_000, 3_000_001, "history", "stage", ["history"]))
        require_scenario_budget([sample] * 3, "routed_mcp")
        intervals.append((1, 2, "history", "stage", ["history"]))
        with self.assertRaisesRegex(AssertionError, "history_builds_before_send"):
            require_scenario_budget([sample] * 3, "routed_mcp")

    def test_each_scenario_enforces_every_frozen_ceiling(self):
        from tests.support.agents.performance.budgets import SCENARIOS, require_scenario_budget

        for scenario, limits in SCENARIOS.items():
            require_scenario_budget([self.sample(scenario) for _ in range(3)], scenario)
            for field in ("executions", "rows", "events", "local_send_ms"):
                values = {"send_ms" if field == "local_send_ms" else field: limits[field] + 1}
                with (
                    self.subTest(scenario=scenario, field=field),
                    self.assertRaisesRegex(AssertionError, field),
                ):
                    require_scenario_budget(
                        [self.sample(scenario, **values) for _ in range(3)], scenario
                    )
            with (
                self.subTest(scenario=scenario, field="before_send"),
                self.assertRaisesRegex(
                    AssertionError,
                    "before_send_executions",
                ),
            ):
                require_scenario_budget(
                    [
                        self.sample(scenario, executions=limits["before_send_executions"] + 1)
                        for _ in range(3)
                    ],
                    scenario,
                )

    def test_stage_limits_and_unknown_stage_cannot_hide_behind_total(self):
        from tests.support.agents.performance.budgets import (
            STAGE_EXECUTIONS,
            require_scenario_budget,
        )

        for stage, limit in (*STAGE_EXECUTIONS.items(), ("unclassified_new_stage", 0)):
            sample = self.sample(executions=0)
            sample["timer"]["timeline"]["executions_ns"] = [(0, stage, "digest")] * (limit + 1)
            with (
                self.subTest(stage=stage),
                self.assertRaisesRegex(AssertionError, "stage " + stage),
            ):
                require_scenario_budget([sample] * 3, "routed_mcp")

    def test_three_samples_completion_and_scale_are_required(self):
        from tests.support.agents.performance.budgets import (
            require_scale_budget,
            require_scenario_budget,
        )

        normal = [self.sample() for _ in range(3)]
        require_scale_budget(normal, normal, normal)
        with self.assertRaises(AssertionError):
            require_scenario_budget(normal[:2], "routed_mcp")
        failed = self.sample()
        failed["state"] = "failed"
        with self.assertRaises(AssertionError):
            require_scenario_budget([failed, *normal[:2]], "routed_mcp")
        large = [self.sample() for _ in range(3)]
        for sample in large:
            sample["timer"]["stages"][0]["wall_ms"] = 1.11
        with self.assertRaisesRegex(AssertionError, "input_admission"):
            require_scale_budget(normal, large, normal)
        with self.assertRaisesRegex(AssertionError, "conversation growth"):
            require_scale_budget(normal, normal, [self.sample(send_ms=302) for _ in range(3)])

    def test_child_and_loopback_time_remain_in_local_fixture_budget(self):
        from tests.support.agents.performance.budgets import sample_counts

        sample = self.sample(send_ms=1501)
        sample["timer"]["timeline"]["intervals_ns"] = [(0, 1_500_000_000, "context", "child", ())]
        self.assertEqual(sample_counts(sample)["local_send_ms"], 1501)


class CompleteMatrixBudgetTests(unittest.TestCase):
    def test_missing_cases_are_failures_for_each_home_and_scenario(self):
        from tests.support.agents.performance.budgets import SCENARIOS, require_matrix_budget

        measured, failures = require_matrix_budget({})
        self.assertFalse(measured)
        for scenario in SCENARIOS:
            for scale in ("small", "large", "short"):
                self.assertTrue(
                    any(item.startswith(scale + "-" + scenario + ":") for item in failures)
                )
            self.assertTrue(any(item.startswith(scenario + " scaling:") for item in failures))

    def test_scenario_caps_are_at_least_as_strict_as_the_routed_reduction(self):
        from tests.support.agents.performance.budgets import SCENARIOS, SHORT_SEND_MS

        baseline = {
            "fixed_basic": (3585, 25282, 1048, 2731.671),
            "fixed_tools": (6357, 57614, 1050, 5044.298),
            "routed_plain": (5877, 41843, 1869, 4151.877),
        }
        ratios = (1000 / 11651, 8000 / 90243, 200 / 2725)
        for scenario, before in baseline.items():
            for name, previous, ratio in zip(
                ("executions", "rows", "events"), before[:3], ratios, strict=True
            ):
                self.assertLessEqual(SCENARIOS[scenario][name] / previous, ratio)
        # The later staged instruction explicitly replaces time limits only.
        self.assertEqual(
            {key: row["local_send_ms"] for key, row in SCENARIOS.items()},
            dict(fixed_basic=1000, routed_plain=1500, fixed_tools=2000, routed_mcp=2500),
        )
        self.assertEqual(
            SHORT_SEND_MS,
            dict(fixed_basic=600, routed_plain=900, fixed_tools=1500, routed_mcp=2000),
        )


def _boundary_visit():
    yield None


def _boundary_operation():
    return 7


class PromptStageTimerBoundaryTests(unittest.TestCase):
    def start(self, module=current):
        timer = module.StageTimer()
        timer.watch(_boundary_visit, kind="storage_visit", label="native_read_visit")
        timer.watch(_boundary_operation, kind="decode", label="decode")
        timer.__enter__()
        self.addCleanup(self.cleanup, timer)
        return timer

    @staticmethod
    def cleanup(timer):
        if timer._tool is not None:
            with suppress(RuntimeError):
                timer.__exit__(None, None, None)

    def test_finish_waits_for_storage_only_visit_and_counts_it_once(self):
        timer = self.start()
        pending = _boundary_visit()
        next(pending)
        self.assertFalse(timer._active)

        def finish(_delay):
            with self.assertRaises(StopIteration):
                next(pending)

        with patch.object(current, "sleep", side_effect=finish) as sleeping:
            timer.finish_when_idle()
        timer.__exit__(None, None, None)
        self.assertEqual(sleeping.call_args.args, (0.005,))
        self.assertEqual(sleeping.call_count, 1)
        self.assertEqual(len(timer._storage_visit_receipts), 1)
        self.assertFalse(timer._storage_visits)
        self.assertTrue(timer.snapshot()["timer_scope_complete"])

    def test_post_cut_operation_before_monitor_release_is_not_half_recorded(self):
        timer = self.start()
        _boundary_operation()
        original_free = sys.monitoring.free_tool_id
        called, failures = [], []

        def free(slot):
            def execute():
                try:
                    called.append(_boundary_operation())
                except BaseException as error:
                    failures.append(error)

            thread = threading.Thread(target=execute)
            thread.start()
            thread.join(2)
            self.assertFalse(thread.is_alive())
            original_free(slot)

        with patch.object(sys.monitoring, "free_tool_id", free):
            timer.finish_when_idle()
        self.assertEqual(called, [7])
        self.assertFalse(failures)
        self.assertEqual(sum(timer._calls.values()), 1)
        self.assertEqual(len(timer._intervals), 1)
        self.assertFalse(timer._active)
        with self.assertRaisesRegex(RuntimeError, "closed timer"):
            timer.mark("final_answer")

    def test_admitted_callback_finishes_transition_before_close_cut(self):
        timer = self.start()
        admitted, release, closed = threading.Event(), threading.Event(), threading.Event()
        failures = []
        original_enter = timer._enter_locked

        def enter(code, frame):
            if code is _boundary_operation.__code__:
                admitted.set()
                if not release.wait(2):
                    raise AssertionError("missing callback release")
            original_enter(code, frame)

        def invoke():
            try:
                _boundary_operation()
            except BaseException as error:
                failures.append(error)

        def close():
            try:
                timer.finish_when_idle()
                closed.set()
            except BaseException as error:
                failures.append(error)

        with patch.object(timer, "_enter_locked", enter):
            worker = threading.Thread(target=invoke)
            closer = threading.Thread(target=close)
            worker.start()
            try:
                self.assertTrue(admitted.wait(2))
                closer.start()
                self.assertFalse(closed.wait(0.01))
            finally:
                release.set()
                worker.join(2)
                closer.join(2)
        self.assertFalse(worker.is_alive() or closer.is_alive())
        self.assertFalse(failures)
        self.assertTrue(closed.is_set())
        self.assertEqual(sum(timer._calls.values()), 1)
        self.assertEqual(len(timer._intervals), 1)

    def test_same_five_second_bound_rejects_genuine_leak_without_clipping(self):
        timer = self.start()
        pending = _boundary_visit()
        next(pending)
        with (
            patch.object(current, "monotonic", side_effect=(0, 5)),
            patch.object(current, "sleep") as sleep,
            self.assertRaisesRegex(RuntimeError, "outlived the timing scope"),
        ):
            timer.finish_when_idle()
        sleep.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, "outlived the timing scope"):
            timer.__exit__(None, None, None)
        snapshot = timer.snapshot()
        self.assertFalse(snapshot["timer_scope_complete"])
        self.assertEqual(snapshot["unfinished"]["storage_visit_count"], 1)
        self.assertEqual(snapshot["unfinished"]["storage_visits"][0]["label"], "native_read_visit")
        self.assertTrue(snapshot["unfinished"]["storage_visits"][0]["yielded"])
        self.assertFalse(timer._storage_visit_receipts)
        self.assertEqual(len(timer._storage_visits), 1)
        pending.close()
        self.assertEqual(timer.snapshot(), snapshot)
        self.assertIsNone(timer._tool)

    def test_existing_monitor_is_untouched_and_local_flags_are_cleared(self):
        slot = next(n for n in (2, 3, 4) if sys.monitoring.get_tool(n) is None)
        sys.monitoring.use_tool_id(slot, "unrelated-boundary-test")
        self.addCleanup(sys.monitoring.free_tool_id, slot)
        timer = self.start()
        owned = timer._tool
        timer.finish_when_idle()
        self.assertEqual(sys.monitoring.get_tool(slot), "unrelated-boundary-test")
        self.assertIsNone(sys.monitoring.get_tool(owned))
        self.assertEqual(sys.monitoring.get_local_events(owned, _boundary_operation.__code__), 0)
        self.assertEqual(sys.monitoring.get_local_events(owned, _boundary_visit.__code__), 0)

    def test_failed_registration_clears_previously_installed_local_flags(self):
        timer = current.StageTimer()
        timer.watch(_boundary_operation, kind="decode", label="decode")
        timer.watch(_boundary_visit, kind="storage_visit", label="native_read_visit")
        original_local = sys.monitoring.set_local_events
        enabled = []

        def install(slot, code, events):
            if events:
                enabled.append((slot, code))
                if len(enabled) == 2:
                    raise RuntimeError("injected registration failure")
            return original_local(slot, code, events)

        with (
            patch.object(sys.monitoring, "set_local_events", install),
            self.assertRaisesRegex(RuntimeError, "injected registration failure"),
        ):
            timer.__enter__()
        self.assertEqual(len(enabled), 2)
        self.assertIsNone(timer._tool)
        for slot, code in enabled:
            self.assertIsNone(sys.monitoring.get_tool(slot))
            self.assertEqual(sys.monitoring.get_local_events(slot, code), 0)

    def test_failed_monitor_cleanup_retains_owned_inert_slot_until_explicit_close(self):
        timer = self.start()
        slot, original_local = timer._tool, sys.monitoring.set_local_events
        refused = []

        def clear(owned, code, events):
            if events == 0 and not refused:
                refused.append(code)
                raise RuntimeError("inert cleanup failure")
            return original_local(owned, code, events)

        with (
            patch.object(sys.monitoring, "set_local_events", clear),
            self.assertRaisesRegex(RuntimeError, "inert cleanup failure"),
        ):
            timer.finish_when_idle()
        self.assertEqual(timer._tool, slot)
        self.assertFalse(timer._accepting_events)
        self.assertEqual(sys.monitoring.get_tool(slot), "branespace-fixed-home-stage-timer")
        _boundary_operation()
        self.assertFalse(timer._calls)
        timer.__exit__(None, None, None)
        self.assertIsNone(timer._tool)
        self.assertEqual(sys.monitoring.get_local_events(slot, _boundary_operation.__code__), 0)
