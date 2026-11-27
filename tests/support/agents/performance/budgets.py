"""Prompt budgets from the owner's staged 14/15 November instructions.

Stage execution counts are exclusive (deepest timer boundary); overall caps
are independent. Fixed fixtures use instant loopback providers, so all time to
send counts: Python in a child and local fixture transport cannot disappear
from the budget. Live third-party attribution is reported separately.
"""

from collections import Counter
from statistics import median

SCENARIOS = {
    "fixed_basic": dict(
        executions=300, before_send_executions=150, rows=2200, events=70, local_send_ms=1000
    ),
    "fixed_tools": dict(
        executions=540, before_send_executions=300, rows=5000, events=70, local_send_ms=2000
    ),
    "routed_plain": dict(
        executions=500, before_send_executions=200, rows=3600, events=130, local_send_ms=1500
    ),
    "routed_mcp": dict(
        executions=1000, before_send_executions=600, rows=8000, events=200, local_send_ms=2500
    ),
}
SHORT_SEND_MS = dict(fixed_basic=600, routed_plain=900, fixed_tools=1500, routed_mcp=2000)

STAGE_EXECUTIONS = {
    "send_preparation": 10,
    "send_profile_read": 30,
    "send_catalog_read": 15,
    "send_catalog_authority": 30,
    "input_admission": 40,
    "input_claim": 35,
    "input_dispatch": 10,
    "routing_turn": 40,
    "catalog_readiness": 15,
    "catalog_refresh": 30,
    "destination_submission": 20,
    "acceptance": 15,
    "tool_role_preparation": 30,
    "memory_role_preparation": 15,
    "tool_turn_submission": 20,
    "history": 15,
    "tool_turn_context": 25,
    "tool_initial_consent": 25,
    "memory_initial_finalization": 15,
    "tool_challenge_preparation": 25,
    "tool_run_creation": 35,
    "tool_worker_initialization": 15,
    "memory_runtime_preparation": 0,
    "memory_callback_preparation": 0,
    "context_build": 25,
    "provider_discovery": 10,
    "provider_measurement": 35,
    "context_source_graphs": 15,
    "context_journal_begin": 20,
    "context_publication": 30,
    "function_tool_turn": 45,
    "remote_tool_execution": 40,
    "run_validation": 15,
    "run_completion": 30,
    "turn_completion": 30,
    "input_settlement": 15,
    "turn_claim": 15,
    "native_admission": 30,
    "native_cleanup": 20,
    "unattributed": 40,
}


def sample_counts(sample):
    timer = sample["timer"]
    timeline = timer["timeline"]
    markers = timeline["markers_ns"]
    start = markers.get("send_preparation_started", markers["request_received"])
    sent = markers["provider_request_sent"]
    end = markers.get("final_answer", markers["turn_completed"])
    executions = [row for row in timeline["executions_ns"] if start <= row[0] <= end]
    return dict(
        executions=len(executions),
        before_send_executions=sum(row[0] <= sent for row in executions),
        rows=sum(count for point, count in timeline["rows_ns"] if start <= point <= end),
        events=len(sample["durable_milestones"]),
        local_send_ms=(sent - start) / 1e6,
        local_final_ms=(end - start) / 1e6,
        history_builds_before_send=sum(
            start <= a <= sent and stage == "history" and kind == "stage"
            for a, _, stage, kind, _ in timeline.get("intervals_ns", ())
        ),
        stages=dict(Counter(row[1] for row in executions)),
    )


def statement_executions(snapshot, *, stage=None, source_sites=()):
    """Count real SQL matching every explicit caller, ignoring line numbers.

    Focused tests opt into StageTimer(capture_statement_callsites=True). A
    shared executor alone is not a semantic family: select its acquisition
    caller too. No inferred ownership or first-frame attribution is used.
    """
    if "statement_callsites" not in snapshot:
        raise AssertionError("Real statement callsites were not captured.")
    if (
        stage is not None
        and type(stage) is not str
        or type(source_sites) is not tuple
        or any(type(site) is not str or site.count(":") != 1 for site in source_sites)
    ):
        raise ValueError("Select a stage and/or module:function source sites.")
    required = set(source_sites)
    return sum(
        row["executions"]
        for row in snapshot["statement_callsites"]
        if (stage is None or row["stage"] == stage)
        and required <= {site.rsplit(":", 1)[0] for site in row["source_sites"]}
    )


def require_diagnostic_counts(sample, scenario):
    """Reject one complete queued sample; this is never median acceptance.

    Use the unchanged count ceilings to stop a bad candidate before the full
    matrix. Wall time is returned for investigation, not judged from one run.
    """
    if (
        scenario not in SCENARIOS
        or sample.get("scenario") != scenario
        or sample.get("state") != "completed"
        or sample.get("timer_mode") != "full"
        or sample.get("entrypoint") != "asgi_queued_submission"
    ):
        raise AssertionError("Diagnostic counts require one completed full queued sample.")
    markers = sample["timer"]["timeline"]["markers_ns"]
    if (
        not {
            "send_preparation_started",
            "request_received",
            "provider_request_sent",
            "turn_completed",
            "final_answer",
        }
        <= markers.keys()
    ):
        raise AssertionError("Diagnostic counts require Send preparation through final answer.")
    counts = sample_counts(sample)
    failures = []
    for key in ("executions", "before_send_executions", "rows", "events"):
        if counts[key] > SCENARIOS[scenario][key]:
            failures.append(f"{key}: {counts[key]} > {SCENARIOS[scenario][key]}")
    for stage, count in sorted(counts["stages"].items()):
        if count > STAGE_EXECUTIONS.get(stage, 0):
            failures.append(f"stage {stage}: {count} > {STAGE_EXECUTIONS.get(stage, 0)}")
    if scenario == "routed_mcp" and counts["history_builds_before_send"] > 3:
        failures.append(f"history_builds_before_send: {counts['history_builds_before_send']} > 3")
    plans = sample.get("query_plans")
    if plans is None or any(
        plan.get("growing_table_scans") or plan.get("error") or plan.get("unverified")
        for plan in plans
    ):
        failures.append("growing-table scans or unverified plans")
    if failures:
        raise AssertionError("Diagnostic rejection (not acceptance): " + "; ".join(failures))
    return counts


def require_scenario_budget(samples, scenario, *, scale="small"):
    if scenario not in SCENARIOS or len(samples) != 3:
        raise AssertionError("Budget verification requires one known scenario and three samples.")
    if any(sample["scenario"] != scenario or sample["state"] != "completed" for sample in samples):
        raise AssertionError("A budget cannot accept a failed or different scenario.")
    counts = [sample_counts(sample) for sample in samples]
    failures = []
    measured = {key: median(row[key] for row in counts) for key in SCENARIOS[scenario]}
    for key, limit in SCENARIOS[scenario].items():
        if key == "local_send_ms" and scale == "short":
            limit = SHORT_SEND_MS[scenario]
        if measured[key] > limit:
            failures.append(f"{key}: {measured[key]:.3f} > {limit}")
    stages = set().union(*(row["stages"] for row in counts))
    for stage in sorted(stages):
        value = median(row["stages"].get(stage, 0) for row in counts)
        if value > STAGE_EXECUTIONS.get(stage, 0):
            failures.append(f"stage {stage}: {value} > {STAGE_EXECUTIONS.get(stage, 0)}")
    if scenario == "routed_mcp":
        builds = median(row["history_builds_before_send"] for row in counts)
        if builds > 3:
            failures.append(f"history_builds_before_send: {builds} > 3")
    if failures:
        raise AssertionError("; ".join(failures))
    return measured


def require_scale_budget(small, large, short):
    if any(len(samples) != 3 for samples in (small, large, short)):
        raise AssertionError("Scale verification requires three samples of each home.")
    stages = {
        r["stage"] for samples in (small, large) for x in samples for r in x["timer"]["stages"]
    }
    failures = []
    for stage in sorted(stages):

        def time(samples, stage=stage):
            return median(
                next((r["wall_ms"] for r in x["timer"]["stages"] if r["stage"] == stage), 0)
                for x in samples
            )

        before, after = time(small), time(large)
        if after > before * 1.10:
            failures.append(f"stage {stage}: {after:.3f} > {before:.3f} * 1.10")
    long_time = median(sample_counts(x)["local_send_ms"] for x in small)
    short_time = median(sample_counts(x)["local_send_ms"] for x in short)
    if abs(long_time - short_time) > 300:
        failures.append(f"conversation growth: {abs(long_time - short_time):.3f} > 300ms")
    if failures:
        raise AssertionError("; ".join(failures))


def require_matrix_budget(matrix):
    """Collect every failed scenario and comparison without hiding later cases."""
    failures, measured = [], {}
    for scenario in SCENARIOS:
        for scale in ("small", "large", "short"):
            key = f"{scale}-{scenario}"
            samples = matrix.get(key, ())
            try:
                if len(samples) == 3:
                    counts = [sample_counts(sample) for sample in samples]
                    measured[key] = {
                        name: median(value[name] for value in counts)
                        for name in SCENARIOS[scenario]
                    }
                require_scenario_budget(samples, scenario, scale=scale)
            except (AssertionError, KeyError) as error:
                failures.append(f"{key}: {error}")
            scans = [
                plan
                for sample in samples
                for plan in sample["query_plans"]
                if plan.get("growing_table_scans") or plan.get("error")
            ]
            if scans:
                failures.append(f"{key}: {len(scans)} growing-table scans or unverified plans")
        try:
            require_scale_budget(
                *(matrix.get(f"{scale}-{scenario}", ()) for scale in ("small", "large", "short"))
            )
        except (AssertionError, KeyError) as error:
            failures.append(f"{scenario} scaling: {error}")
    return measured, failures


def native_storage_counts(sample):
    """Actual closed outer visits and SQL checks, never internal proof epochs."""
    timer = sample["timer"]
    timeline, coverage = timer["timeline"], timer.get("storage_check_coverage", {})
    visit_kinds = {"native_read_visit", "native_write_visit", "native_fixed_read_visit"}
    if not visit_kinds <= set(coverage.get("visits", ())) or not {
        "native_witness",
        "native_structure",
        "native_session_custody",
    } <= set(coverage.get("checks", ())):
        raise AssertionError("Native witness, structural SQL and outer-visit coverage is required.")
    marks = timeline["markers_ns"]
    low, high = marks["send_preparation_started"], marks["final_answer"]
    if any(
        len(row) != 5 or row[0] > row[1] or type(row[4]) is not bool or row[3] not in visit_kinds
        for row in timeline["storage_visits_ns"]
    ):
        raise AssertionError(
            "Only closed actual native read/write visits can form the denominator."
        )
    receipts = [row for row in timeline["storage_check_executions_ns"] if low <= row[0] <= high]
    executions = Counter(tuple(row) for row in timeline["executions_ns"] if low <= row[0] <= high)
    tagged = Counter(tuple(row[:3]) for row in receipts)
    if tagged - executions:
        raise AssertionError("Native check SQL receipts do not reconcile with real executions.")
    visits = [row for row in timeline["storage_visits_ns"] if low <= row[0] and row[1] <= high]
    all_completed = [row for row in visits if not row[4]]
    # Keep the originally published, stricter denominator. Fixed native reads
    # are real visits and are now visible, but must not improve this ratio.
    completed = [row for row in all_completed if row[3] != "native_fixed_read_visit"]
    witnesses = [row for row in receipts if "native_witness" in row[3]]
    if not completed:
        raise AssertionError("The native sample has no completed outer storage visits.")
    return dict(
        completed_outer_visits=len(completed),
        witness_denominator_scope="public_native_read_and_write_visits",
        all_completed_outer_visits=len(all_completed),
        completed_fixed_read_visits=len(all_completed) - len(completed),
        completed_visit_kinds=dict(Counter(row[3] for row in all_completed)),
        failed_outer_visits=sum(row[4] for row in visits),
        partially_overlapping_visits=sum(
            a < high and b > low and not (low <= a and b <= high)
            for a, b, *_ in timeline["storage_visits_ns"]
        ),
        native_witness_sql=len(witnesses),
        native_witness_sql_per_visit=len(witnesses) / len(completed),
        native_witness_reasons=dict(Counter(reason for row in witnesses for reason in row[4])),
        structural_check_sql=sum("native_structure" in row[3] for row in receipts),
        native_session_custody_sql=sum("native_session_custody" in row[3] for row in receipts),
        schema_currentness_sql=sum("native_schema_currentness" in row[3] for row in receipts),
    )


# The native contract raises this only before admission, after confirmed
# rollback; a source-structure regression verifies that rule. Match the complete
# stable origin chain, not arbitrary busy errors or line numbers that may move.
_QUEUE_CLAIM_BUSY_ORIGIN = (
    "branespace.app.server.features.agents.agent_sessions.pending_inputs:_claim_inventory",
    "branespace.app.services.agents.sessions.inputs.service:content_transaction",
    "branespace.app.services.agents.sessions.personal.storage:personal_turn_session",
    "branespace.data_layer.common.transactions.phase.deferred:admitted_transaction",
    "branespace.data_layer.common.transactions.phase.deferred:_admitted_phase",
    "branespace.data_layer.common.transactions.phase.deferred:observation_phase",
    "branespace.data_layer.common.transactions.phase:native_observation_phase",
    "branespace.data_layer.oracle.transactions.unit_of_work:transaction",
    "branespace.data_layer.common.transactions.connections.local_changes:observed",
    "branespace.data_layer.oracle.transactions.unit_of_work:_native_transaction",
)


_SQLITE_CLAIM_BUSY_ORIGIN = (
    *_QUEUE_CLAIM_BUSY_ORIGIN[:6],
    "branespace.data_layer.sqlite.transactions.snapshots:sqlite_observation_phase",
    "branespace.data_layer.sqlite.transactions.snapshots:_admitted_writer",
)


def _queued_claim_busy_origin(sites, *, engine):
    origins = {"oracle": _QUEUE_CLAIM_BUSY_ORIGIN, "sqlite": _SQLITE_CLAIM_BUSY_ORIGIN}.get(engine)
    if origins is None or type(sites) is not list or len(sites) != len(origins):
        return False
    for site, expected in zip(sites, origins, strict=True):
        if type(site) is not str:
            return False
        origin, separator, line = site.rpartition(":")
        if (
            not separator
            or origin != expected
            or not line.isascii()
            or not line.isdecimal()
            or int(line) <= 0
        ):
            return False
    return True


def _timer_failure_disposition(prompt, *, engine):
    """Classify one proven scheduling refusal without altering the raw timer.

    Completed runner results follow its exact provider/MCP sequence check. A
    stable source contract is checked separately; unknown origins stay fatal.
    The exception's SQL, time and failed visit remain in every budget.
    """
    failures = prompt["timer"].get("failures", [])
    if type(failures) is not list:
        return dict(raw_count=None, handled_unstarted_claim_busy=[], fatal_count=1)
    scenario = prompt.get("scenario")
    ordinal = prompt.get("prompt_ordinal")
    expected_catalog = (
        "restored" if ordinal == 0 and scenario in {"fixed_tools", "routed_mcp"} else "fresh"
    )
    expected_mcp = (["tools/list"] if expected_catalog == "restored" else []) + (
        ["tools/call"] if scenario == "routed_mcp" else []
    )
    expected_models = dict(fixed_basic=1, fixed_tools=1, routed_plain=2, routed_mcp=3).get(scenario)
    eligible = (
        engine in ("oracle", "sqlite")
        and len(failures) < 64
        and prompt.get("state") == "completed"
        and type(ordinal) is int
        and ordinal in (0, 1)
        and prompt.get("entrypoint") == "asgi_queued_submission"
        and prompt.get("send_preparation") == "shell_http_no_recent_ui_hint"
        and prompt.get("role_set") == prompt.get("timer_mode") == "full"
        and prompt.get("catalog_state") == expected_catalog
        and expected_models is not None
        and type(prompt.get("model_requests")) is int
        and prompt["model_requests"] == expected_models
        and type(prompt.get("mcp_requests")) is int
        and prompt["mcp_requests"] == len(expected_mcp)
        and type(prompt.get("mcp_methods")) is list
        and prompt["mcp_methods"] == expected_mcp
    )
    handled = [
        index
        for index, failure in enumerate(failures)
        if (
            eligible
            and type(failure) is dict
            and set(failure) == {"stage", "error_type", "source_sites"}
            and failure["stage"] == "input_claim"
            and failure["error_type"] == "TransactionAdmissionBusy"
            and _queued_claim_busy_origin(failure["source_sites"], engine=engine)
        )
    ]
    return dict(
        raw_count=len(failures),
        handled_unstarted_claim_busy=handled,
        fatal_count=len(failures) - len(handled),
    )


def require_oracle_first_budget(oracle, sqlite, scenario):
    """Same-build small-home paired gates; times and RPC counts stay distinct.

    Return all measurements and failures together. No earlier broad budget is
    relaxed by these additional Oracle-specific gates. Round trips cover the
    diagnostic scope through callback drain, not the exact final-answer cut.
    """
    if scenario not in SCENARIOS or any(len(values) != 3 for values in (oracle, sqlite)):
        raise AssertionError("Oracle-first comparison requires three pairs for one known scenario.")
    artifacts = {sample.get("source_artifact") for values in (oracle, sqlite) for sample in values}
    recipes = {
        sample.get("measurement_recipe_sha256") for values in (oracle, sqlite) for sample in values
    }
    if len(artifacts) != 1 or None in artifacts or len(recipes) != 1 or None in recipes:
        raise AssertionError(
            "Both engines must carry the exact same source and measurement recipe."
        )
    if any(sample.get("scale") != "small" for values in (oracle, sqlite) for sample in values):
        raise AssertionError("Oracle-first budgets require the small fixed home.")
    if any(
        sorted(sample.get("sample", -1) for sample in values) != [0, 1, 2]
        for values in (oracle, sqlite)
    ):
        raise AssertionError("Each engine requires three distinct restored sample pairs.")
    restores = []
    for sample in oracle:
        receipt = sample.get("database_restore", {})
        before, after = receipt.get("instance_before"), receipt.get("instance_after")
        if (
            receipt.get("schema") != "owned-oracle-logical-restore.v1"
            or receipt.get("database_snapshot_kind") != "logical_schema_datapump"
            or receipt.get("database_restarted") is not False
            or type(before) is not dict
            or before != after
            or set(before) != {"database_id", "instance_name", "startup_time", "pdb"}
            or before["pdb"] != "FREEPDB1"
            or any(value in (None, "") for value in before.values())
            or any(
                not receipt.get(key) for key in ("container_id", "database_sha256", "dump_sha256")
            )
        ):
            raise AssertionError(
                "Oracle samples require verified logical restore without instance restart."
            )
        restores.append(
            (
                receipt["container_id"],
                receipt["database_sha256"],
                receipt["dump_sha256"],
                tuple(sorted(before.items())),
            )
        )
    if len(set(restores)) != 1:
        raise AssertionError(
            "Oracle samples must restore the same dump in the same unchanged instance."
        )
    result, failures = {}, []
    for phase, key, ordinal in (("cold", None, 0), ("warm", "second_prompt", 1)):
        groups = {}
        for engine, values in (("oracle", oracle), ("sqlite", sqlite)):
            prompts = [sample if key is None else sample.get(key, {}) for sample in values]
            expected_catalog = (
                "restored"
                if ordinal == 0 and scenario in {"fixed_tools", "routed_mcp"}
                else "fresh"
            )
            if any(
                prompt.get("state") != "completed"
                or prompt.get("scenario") != scenario
                or prompt.get("role_set") != "full"
                or prompt.get("timer_mode") != "full"
                or prompt.get("entrypoint") != "asgi_queued_submission"
                or prompt.get("send_preparation") != "shell_http_no_recent_ui_hint"
                or prompt.get("prompt_ordinal") != ordinal
                or prompt.get("catalog_state") != expected_catalog
                for prompt in prompts
            ):
                raise AssertionError(
                    f"{engine} {phase}: incomplete or mismatched fixed prompt recipe."
                )
            dispositions = [_timer_failure_disposition(prompt, engine=engine) for prompt in prompts]
            if any(disposition["fatal_count"] for disposition in dispositions):
                failures.append(f"{engine} {phase}: timer recorded a failure")
            if any(prompt.get("measurement_recipe_sha256") not in recipes for prompt in prompts):
                raise AssertionError(
                    "Both cold and warm prompts must use the pinned measurement recipe."
                )
            counts = [sample_counts(prompt) for prompt in prompts]
            groups[engine] = dict(
                catalog_state=expected_catalog,
                timer_failure_dispositions=dispositions,
                **{
                    metric: median(row[metric] for row in counts)
                    for metric in (
                        "executions",
                        "before_send_executions",
                        "local_send_ms",
                        "local_final_ms",
                    )
                },
            )
            if engine == "oracle":
                native = [native_storage_counts(prompt) for prompt in prompts]
                groups[engine]["native_samples"] = native
                networks = [prompt.get("native_network") for prompt in prompts]
                if any(
                    network is None
                    or type(network.get("round_trips_upper_bound")) is not int
                    or network["round_trips_upper_bound"] < 0
                    for network in networks
                ):
                    raise AssertionError(
                        "Measured Oracle SQL*Net counts are required separately from SQL."
                    )
                groups[engine]["network_round_trips_upper_bound"] = median(
                    network["round_trips_upper_bound"] for network in networks
                )
                groups[engine]["network_scope"] = (
                    "diagnostic scope including post-final callback drain"
                )
                for index, measured in enumerate(native):
                    if measured["native_witness_sql_per_visit"] > 4:
                        failures.append(
                            f"{phase} sample {index}: native witness SQL/outer visit "
                            f"{measured['native_witness_sql_per_visit']:.3f} > 4"
                        )
                    if measured["structural_check_sql"] > 10:
                        failures.append(
                            f"{phase} sample {index}: structural check SQL "
                            f"{measured['structural_check_sql']} > 10"
                        )
        reference = groups["sqlite"]["executions"]
        if reference <= 0:
            raise AssertionError("SQLite SQL comparison denominator must be positive.")
        ratio = groups["oracle"]["executions"] / reference
        result[phase] = dict(groups, sql_execution_ratio=ratio, maximum_sql_execution_ratio=1.6)
        if ratio > 1.6:
            failures.append(f"{phase}: Oracle/SQLite total SQL {ratio:.3f} > 1.6")
    return result, failures
