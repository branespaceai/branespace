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
    if (stage is not None and type(stage) is not str
            or type(source_sites) is not tuple
            or any(type(site) is not str or site.count(":") != 1 for site in source_sites)):
        raise ValueError("Select a stage and/or module:function source sites.")
    required = set(source_sites)
    return sum(
        row["executions"] for row in snapshot["statement_callsites"]
        if (stage is None or row["stage"] == stage)
        and required <= {site.rsplit(":", 1)[0] for site in row["source_sites"]}
    )


def require_diagnostic_counts(sample, scenario):
    """Reject one complete queued sample; this is never median acceptance.

    Use the unchanged count ceilings to stop a bad candidate before the full
    matrix. Wall time is returned for investigation, not judged from one run.
    """
    if (scenario not in SCENARIOS or sample.get("scenario") != scenario
            or sample.get("state") != "completed"
            or sample.get("timer_mode") != "full"
            or sample.get("entrypoint") != "asgi_queued_submission"):
        raise AssertionError("Diagnostic counts require one completed full queued sample.")
    markers = sample["timer"]["timeline"]["markers_ns"]
    if not {"send_preparation_started", "request_received", "provider_request_sent",
            "turn_completed", "final_answer"} <= markers.keys():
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
