"""Restore before each fresh-process run; print only synthetic timing facts."""

import json
import subprocess
import sys
from contextlib import ExitStack, closing
from hashlib import sha256
from pathlib import Path
from time import sleep

from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from tests.support.agents.performance.fixture import model_server
from tests.support.agents.performance.homes import FixedHomes
from tests.support.agents.performance.instrumentation import create_timer
from tests.support.agents.performance.plans import ReadPlans


def measurement_recipe_sha256():
    """Pin the same test implementation on both engines, outside timing."""
    digest = sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(path.name.encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def measure_child(
    root,
    *,
    scenario="fixed_basic",
    entrypoint="queued",
    catalog_state="fresh",
    role_set="tools",
    prompts=1,
    approval_delay=0,
    timer_mode="full",
):
    if prompts not in (1, 2) or approval_delay not in (0, 10):
        raise ValueError("Unknown fixed prompt recipe.")
    homes = FixedHomes(root)
    metadata = json.loads((homes.work / "case.json").read_text())
    if metadata["scenarios"].get("role_set", "tools") != role_set:
        raise ValueError("Restored Profile roles differ from the requested sample.")
    mcp_http = None
    with ExitStack() as stack:
        from tests.support.agents.performance.hosted import compose
        from tests.support.agents.performance.scenarios import gateway_http
        from tests.support.extensions.mcp_gateway import fault_server, reply, tool

        final = dict(
            schema_version=1,
            response_kind="assistant",
            assistant_text="READY",
            stop_reason="complete",
        )
        responses = {
            "/infer": [
                dict(
                    schema_version=1,
                    stop_reason="complete",
                    output=[dict(type="text", text="READY")],
                )
            ],
            "/tools": [final],
            "/route": [
                dict(
                    schema_version=1,
                    outcome="complete",
                    value_canonical_json=json.dumps(
                        dict(schema_version=1, outcome="selected", target_alias="agent"),
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                )
            ],
        }
        if scenario == "routed_mcp":
            responses["/tools"].insert(
                0,
                dict(
                    schema_version=1,
                    response_kind="tool_proposal",
                    proposal=dict(
                        tool_alias=metadata["scenarios"]["tool_alias"],
                        arguments_json='{"message":"synthetic metadata"}',
                    ),
                ),
            )
        responses = {path: values * prompts for path, values in responses.items()}
        server = stack.enter_context(model_server(metadata["model_port"], responses=responses))
        fixture = stack.enter_context(compose(homes.work, metadata, queued=entrypoint == "queued"))
        mcp_http = gateway_http(fixture.mounted)
        mcp_calls = stack.enter_context(
            fault_server(
                mcp_http,
                lambda body, _: reply(
                    body,
                    {"tools": [tool("metadata")]}
                    if body.get("method") == "tools/list"
                    else {"content": [{"type": "text", "text": "Synthetic metadata result."}]},
                ),
            )
        )
        # Absolute catalog expiry cannot be frozen by copying bytes. Perform
        # the same ordinary refresh after every restore, before timing, so an
        # aged fixture never silently changes a warm case into a refresh case.
        # No authority lifetime, production clock or permission is changed.
        if catalog_state == "fresh" and scenario in ("fixed_tools", "routed_mcp"):
            requirement = fixture.catalog._authority.inspect_saved(
                **metadata["scenarios"]["remote_catalog_query"]
            )
            refreshed = fixture.catalog.discover(
                authority_requirement_id=requirement.authority_requirement_id,
                command_origin="local.cli",
            )
            if refreshed.status != "observed" or [call[2]["method"] for call in mcp_calls] != [
                "tools/list"
            ]:
                raise RuntimeError("Synthetic catalog preflight did not complete its one refresh.")
        elif catalog_state not in ("fresh", "restored"):
            raise ValueError("Unknown catalog fixture state.")
        elif catalog_state == "restored" and scenario in ("fixed_tools", "routed_mcp"):
            from time import time_ns

            latest = fixture.catalog.inspect_latest(**metadata["scenarios"]["remote_catalog_query"])
            if (
                latest is None
                or latest.status != "observed"
                or latest.expires_at_epoch_ms >= time_ns() // 1_000_000
            ):
                raise RuntimeError("The restored synthetic catalog must already be expired.")
        mcp_calls.clear()
        if fixture.lifecycle is None:
            fixture.service.prepare_worker_inventory()

        results = []
        for ordinal in range(prompts):
            server.paths.clear()
            mcp_calls.clear()
            with ExitStack() as sample_stack:
                results.append(
                    _measure_turn(
                        homes,
                        metadata,
                        fixture,
                        server,
                        mcp_calls,
                        mcp_http,
                        sample_stack,
                        scenario=scenario,
                        entrypoint=entrypoint,
                        role_set=role_set,
                        catalog_state=catalog_state if ordinal == 0 else "fresh",
                        prompt_ordinal=ordinal,
                        approval_delay=approval_delay,
                        timer_mode=timer_mode,
                    )
                )
        return results[0] if prompts == 1 else {**results[0], "second_prompt": results[1]}


def _measure_turn(
    homes,
    metadata,
    fixture,
    server,
    mcp_calls,
    mcp_http,
    stack,
    *,
    scenario,
    entrypoint,
    role_set,
    catalog_state,
    prompt_ordinal,
    approval_delay,
    timer_mode,
):
    from tests.support.agents.performance.hosted import execute as execute_hosted

    home = fixture.home
    expected_paths = {
        "fixed_basic": ["/infer"],
        "fixed_tools": ["/tools"],
        "routed_plain": ["/route", "/infer"],
        "routed_mcp": ["/route", "/tools", "/tools"],
    }[scenario]
    if metadata.get("engine", "sqlite") == "oracle":
        from .oracle_homes import ledger

        before = ledger(home)
    else:
        with closing(connect_readonly_database(database_path(home))) as connection:
            before = connection.execute("SELECT COALESCE(MAX(sequence),0) FROM events").fetchone()[
                0
            ]
    network_counter = None
    if metadata.get("engine", "sqlite") == "oracle":
        from .oracle import NetworkRoundTrips

        network_counter = stack.enter_context(NetworkRoundTrips(metadata["oracle_container"]))
    plans = ReadPlans()
    timer = create_timer(
        model_port=metadata["model_port"],
        observe_statement=plans.observe,
        mcp_http=mcp_http,
        mode=timer_mode,
    )
    try:
        if network_counter is not None:
            network_counter.begin()
        with timer:
            timer.mark("send_preparation_started")
            execute_hosted(
                fixture,
                metadata,
                scenario=scenario,
                timer=timer,
                prompt_ordinal=prompt_ordinal,
                approval_delay=approval_delay,
            )
            # Let already-running owners finish their callbacks, without closing
            # the mounted runtime between the cold and warm prompt. The user-
            # visible final_answer marker precedes this diagnostic quiet point.
            timer.finish_when_idle()
    except BaseException:
        diagnostic = homes.root / "last-failed-timer.json"
        diagnostic.write_text(json.dumps(timer.snapshot(), indent=2))
        raise
    finally:
        if network_counter is not None:
            network_counter.finish()
    mcp_methods = [call[2]["method"] for call in mcp_calls]
    expected_mcp = (
        ["tools/list"]
        if catalog_state == "restored" and scenario in ("fixed_tools", "routed_mcp")
        else []
    ) + (["tools/call"] if scenario == "routed_mcp" else [])
    if server.paths != expected_paths or mcp_methods != expected_mcp:
        (homes.root / "last-request-sequence.json").write_text(
            json.dumps(
                dict(
                    model_paths=server.paths,
                    expected_model_paths=expected_paths,
                    mcp_methods=mcp_methods,
                    expected_mcp_methods=expected_mcp,
                )
            )
        )
        raise RuntimeError("The fixed case did not make its exact provider/MCP request sequence.")
    result = timer.snapshot(include_timeline=True)
    if (
        "provider_request_sent" not in result["markers_ms"]
        or "turn_completed" not in result["markers_ms"]
    ):
        raise RuntimeError("The timer did not observe the requested endpoints.")
    if metadata.get("engine", "sqlite") == "oracle":
        milestones, query_plans = ledger(home, after=before, plans=plans)
    else:
        with closing(connect_readonly_database(database_path(home))) as connection:
            # Content-free milestone metadata, keyed by the pre-run event cursor.
            milestones = [
                dict(
                    event_type=row["event_type"],
                    created_at=row["created_at"],
                    job_terminal=bool(row["job_terminal"]),
                )
                for row in connection.execute(
                    "SELECT event_type,created_at,CASE WHEN event_type='kernel.job.state_changed' "
                    "AND json_extract(payload_json,'$.to_state') IN ('completed','failed','cancelled') "
                    "THEN 1 ELSE 0 END AS job_terminal FROM events WHERE sequence>? ORDER BY sequence",
                    (before,),
                )
            ]
            query_plans = plans.explain(connection)
    result["windows"] = timer.windows(milestones)
    result["tool_cycles"] = timer.tool_cycles(milestones)
    result["approval_waits"] = timer.approval_waits()
    return dict(
        entrypoint="asgi_queued_submission" if entrypoint == "queued" else "asgi_submission",
        catalog_state=catalog_state,
        scenario=scenario,
        role_set=role_set,
        prompt_ordinal=prompt_ordinal,
        approval_delay_seconds=approval_delay,
        timer_mode=timer_mode,
        measurement_recipe_sha256=measurement_recipe_sha256(),
        send_preparation="shell_http_no_recent_ui_hint",
        profile_features=metadata["scenarios"]["profile_features"],
        timer=result,
        durable_milestones=milestones,
        model_requests=len(server.paths),
        mcp_requests=len(mcp_calls),
        mcp_methods=mcp_methods,
        state="completed",
        query_plans=query_plans,
        native_network=None if network_counter is None else network_counter.report(),
        native_network_window=(
            None
            if network_counter is None
            else "before Send preparation through diagnostic callback drain"
        ),
        statement_coverage=(
            "leased repository statements; Oracle cursor admission and cleanup "
            "also observed when the optional driver is installed"
        ),
        network_coverage="MCP resolver, connect and receive; socket send remains in remainder",
        fixture_preflight=(
            f"catalog {catalog_state}; ordinary worker inventory startup "
            f"after each byte restoration; concurrent workers {entrypoint == 'queued'}"
        ),
    )


def measure(
    root,
    *,
    scale,
    samples=1,
    scenario="fixed_basic",
    entrypoint="queued",
    catalog_state="fresh",
    role_set="tools",
    prompts=1,
    approval_delay=0,
    timer_mode="full",
):
    from branespace.app.runtime.storage.selection import admitted_provider

    homes = FixedHomes(root)
    results = []
    with homes.exclusive():
        artifact = homes.prepare_source(scale, scenarios=True, role_set=role_set)
        source_artifact = admitted_provider(engine="sqlite").artifact_digest
        for index in range(samples):
            restored = homes.restore(scale, artifact=artifact)
            await_catalog_expiry(homes.work, catalog_state)
            child = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tools.development.prompt_stage_rehearsal",
                    "child",
                    str(homes.root),
                    "--scenario",
                    scenario,
                    "--entrypoint",
                    entrypoint,
                    "--catalog-state",
                    catalog_state,
                    "--role-set",
                    role_set,
                    "--prompts",
                    str(prompts),
                    "--approval-delay",
                    str(approval_delay),
                    "--timer-mode",
                    timer_mode,
                ],
                capture_output=True,
                text=True,
                timeout=180,
            )
            if child.returncode:
                # Keep diagnostic detail in this synthetic fixture, not user-home logs.
                log = homes.root / f"failed-{scale}-{scenario}-{index}.txt"
                log.write_text(child.stdout + child.stderr)
                raise RuntimeError("Disposable timing failed; see " + str(log))
            results.append(
                dict(
                    sample=index,
                    source_artifact=source_artifact,
                    prepared_recipe_sha256=artifact,
                    seed_sha256=homes.identity(scale),
                    **restored,
                    **json.loads(child.stdout),
                )
            )
    return results


def await_catalog_expiry(work, catalog_state):
    """Age the immutable OAuth fixture before starting the measured process."""
    from time import time_ns

    if catalog_state != "restored":
        return
    expiry = json.loads((work / "case.json").read_text()).get(
        "catalog_fixture_expires_at_epoch_ms", 0
    )
    if type(expiry) is not int or expiry > time_ns() // 1_000_000 + 301_000:
        raise RuntimeError("Catalog fixture age exceeds its five-minute evidence lifetime.")
    while (remaining := (expiry + 1 - time_ns() // 1_000_000) / 1000) > 0:
        sleep(min(remaining, 30))


def measure_matrix(root, output):
    """One complete three-home/four-scenario pass; never accept missing samples."""
    from pathlib import Path

    from .budgets import SCENARIOS, require_matrix_budget

    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    matrix, failures = {}, []
    for scale in ("small", "large", "short"):
        for scenario in SCENARIOS:
            key = f"{scale}-{scenario}"
            try:
                samples = measure(
                    root,
                    scale=scale,
                    samples=3,
                    scenario=scenario,
                    entrypoint="queued",
                    catalog_state="restored"
                    if scenario in ("fixed_tools", "routed_mcp")
                    else "fresh",
                    role_set="full",
                    prompts=2,
                )
                matrix[key] = samples
                (output / (key + ".json")).write_text(json.dumps(samples, indent=2) + "\n")
            except Exception as error:
                failures.append(f"{key}: {type(error).__name__}: {error}")
    measured, budgets = require_matrix_budget(matrix)
    result = dict(measured=measured, failures=failures + budgets)
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def measure_oracle_reference(root, output):
    """Small-home same-build references for one later Oracle-first pass.

    A restored/expired first tool prompt and its warm second prompt share one
    process. Every three-sample pair starts from the exact frozen home bytes.
    Existing broad acceptance gates remain separate and unchanged.
    """
    from .budgets import SCENARIOS

    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    failures, completed = [], []
    for scenario in SCENARIOS:
        key = "small-" + scenario
        try:
            samples = measure(
                root,
                scale="small",
                samples=3,
                scenario=scenario,
                entrypoint="queued",
                role_set="full",
                prompts=2,
                catalog_state="restored" if scenario in {"fixed_tools", "routed_mcp"} else "fresh",
            )
            (output / (key + ".json")).write_text(json.dumps(samples, indent=2) + "\n")
            completed.append(key)
        except Exception as error:
            failures.append(f"{key}: {type(error).__name__}: {error}")
    result = dict(
        completed=completed,
        failures=failures,
        scope="same-build SQLite references; not acceptance by themselves",
    )
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
