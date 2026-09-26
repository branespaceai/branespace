"""Bounded R&D admission/indexing measurement with disposable real plugin sources.

Run with ``python -m tools.development.concurrency_rehearsal --plugin-root PATH
--work-dir NEW_PATH --levels 1,4,8,16 --turns 64 --history-turns 100``.

Each level gets a fresh home and one persistent ASGI event loop. Only the
embedding model is a deterministic fixture; no Agent inference, real model
network call, live home, or server is used. This is not release qualification.
The parent bounds each child process to four minutes and retains safe JSON/logs.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import inspect
import json
import math
import os
import shutil
import subprocess
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event, Lock
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.relevance.maintenance import worker_protocol
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    SQLiteMessageRelevanceSource,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.support.agents.runs.session_service import configured_service
from tests.support.models import embedding_provider as ef
from tests.support.plugins.lifecycle import install_enable_activate_plugin

ROOT = Path(__file__).resolve().parents[2]
VECTOR = "ai.branespace.relevance.local_vector"
CRM = "ai.branespace.crm.simple"
MESSAGES = "ai.branespace.core.conversations"
API = "/api/v1/relevance-federations"


def error_code(error):
    for _ in range(6):
        if error is None:
            return "none"
        code = getattr(error, "sqlite_errorname", None)
        if isinstance(code, str):
            return code
        cause = error.__cause__ or error.__context__
        if cause is None:
            return type(error).__name__
        error = cause
    return "unclassified"


def stats(values):
    values = sorted(values)
    if not values:
        return {"count": 0}

    def q(p):
        return round(values[max(0, math.ceil(p * len(values)) - 1)] * 1000, 3)

    result = {
        "count": len(values),
        "p50_ms": q(0.5),
        "p95_ms": q(0.95) if len(values) >= 20 else None,
        "max_ms": q(1),
        "sum_ms": round(sum(values) * 1000, 3),
    }
    if len(values) >= 100:
        result["p99_ms"] = q(0.99)
    return result


class Metrics:
    def __init__(self):
        self.lock = Lock()
        self.http = []
        self.uow = []
        self.heartbeat = []
        self.maintenance = []
        self.model = []
        self.embedding_started = Event()
        self.writer_release = Event()
        self.write_inflight = 0
        self.write_peak = 0
        self.handler_delays = []
        self.released_at = None
        self.handler_seen = set()

    def record(self, name, value):
        with self.lock:
            getattr(self, name).append(value)

    def summary(self):
        http = defaultdict(list)
        statuses = Counter()
        for label, elapsed, status in self.http:
            http[label].append(elapsed)
            statuses[f"{label}:{status}"] += 1
        owners = defaultdict(list)
        for owner, wait, hold, code in self.uow:
            owners[owner].append((wait, hold, code))
        return {
            "http": {label: stats(values) for label, values in http.items()},
            "http_statuses": dict(statuses),
            "uow_acquisition": stats([v[1] for v in self.uow]),
            "uow_hold": stats([v[2] for v in self.uow]),
            "uow_errors": dict(Counter(v[3] for v in self.uow if v[3] != "none")),
            "uow_owners": {
                owner: {
                    "wait": stats([v[0] for v in values]),
                    "hold": stats([v[1] for v in values]),
                    "errors": dict(Counter(v[2] for v in values if v[2] != "none")),
                }
                for owner, values in sorted(
                    owners.items(), key=lambda p: max(v[1] for v in p[1]), reverse=True
                )[:15]
            },
            "event_loop_lag": stats(self.heartbeat),
            "maintenance": dict(Counter(self.maintenance)),
            "embedding_latency": stats(self.model),
            "max_simultaneous_write_handlers": self.write_peak,
            "writer_handler_entry_after_barrier": stats(self.handler_delays),
        }


@contextmanager
def instrument(metrics):
    original = SQLiteUnitOfWork.transaction
    original_embed = worker_protocol._invoke_presealed_model_embedding

    @contextmanager
    def transaction(owner):
        caller = "unavailable"
        frame = inspect.currentframe().f_back
        while frame:
            filename = frame.f_code.co_filename
            if "/branespace/" in filename and not filename.endswith("unit_of_work.py"):
                caller = filename.split("/branespace/", 1)[1] + ":" + str(frame.f_lineno)
                break
            frame = frame.f_back
        start = time.perf_counter()
        acquired = None
        code = "none"
        try:
            with original(owner) as scope:
                acquired = time.perf_counter()
                yield scope
        except BaseException as error:
            code = error_code(error)
            raise
        finally:
            end = time.perf_counter()
            metrics.record(
                "uow",
                (
                    caller,
                    (end if acquired is None else acquired) - start,
                    0 if acquired is None else end - acquired,
                    code,
                ),
            )

    def embed(**kwargs):
        start = time.perf_counter()
        try:
            metrics.embedding_started.set()
            if not metrics.writer_release.wait(20):
                raise TimeoutError("probe writers did not release")
            time.sleep(0.1)
            return original_embed(**kwargs)
        finally:
            metrics.record("model", time.perf_counter() - start)

    with (
        patch.object(SQLiteUnitOfWork, "transaction", transaction),
        patch.object(worker_protocol, "_invoke_presealed_model_embedding", embed),
    ):
        yield


def setup(root, plugin_root):
    original = ef._provider_runtime_source

    def source(**kwargs):
        return original(**kwargs).replace(
            'values = (float(index + 1), float(len(block["text"])), purpose_value, 1.0)',
            "values = (1.0, 0.0, 0.0, 0.0)",
        )

    with (
        patch.object(ef, "FIXTURE_NORMALIZATION", "unit_l2"),
        patch.object(ef, "_provider_runtime_source", source),
    ):
        fixture = ef.build_model_embedding_fixture(root)
    home, catalog = fixture.app_home, fixture.plugin_source_root
    for item in (ROOT / "plugins").iterdir():
        if item.is_dir() and not (catalog / item.name).exists():
            shutil.copytree(item, catalog / item.name)
    for name in ("relevance.local_vector", "crm.simple"):
        shutil.copytree(
            plugin_root / name,
            catalog / name,
            ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "node_modules"),
        )
    for plugin in (VECTOR, CRM, MESSAGES):
        install_enable_activate_plugin(home, plugin, catalog)
    for plugin, settings in (
        (
            VECTOR,
            {
                "embedding_target": {
                    "provider_id": ef.FIXTURE_PROVIDER_ID,
                    "model_id": ef.FIXTURE_MODEL_ID,
                }
            },
        ),
        (CRM, {"storage_mode": "local"}),
    ):
        replace_plugin_settings(
            home=home,
            plugin_source_roots=(catalog,),
            plugin_id=plugin,
            settings=settings,
            expected_revision=None,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    sessions, preset_id, preset_revision = configured_service(root)
    token = str(uuid4()) + str(uuid4())
    with patch(
        "branespace.app.server.application.main._generate_http_command_authority_secret",
        return_value=token,
    ):
        app = create_server_app(app_home=home, plugin_source_roots=(catalog,))
    maintenance = app.state.services.relevance_federation_endpoint._maintenance_runtime
    services = replace(
        app.state.services,
        lifespan_startup_service=None,
        agent_session_endpoint=AppAgentSessionEndpoint(service=sessions, worker=None),
    )
    app = create_asgi_app(services=services)

    @app.middleware("http")
    async def probe_entry(request, call_next):
        metrics = getattr(app.state, "probe_metrics", None)
        is_write = (
            metrics is not None
            and request.method == "POST"
            and request.url.path.startswith("/api/v1/agent-sessions")
        )
        if is_write:
            with metrics.lock:
                metrics.write_inflight += 1
                metrics.write_peak = max(metrics.write_peak, metrics.write_inflight)
                worker = request.headers.get("X-Probe-Worker")
                if (
                    worker is not None
                    and worker not in metrics.handler_seen
                    and metrics.released_at is not None
                ):
                    metrics.handler_seen.add(worker)
                    metrics.handler_delays.append(time.perf_counter() - metrics.released_at)
        try:
            return await call_next(request)
        finally:
            if is_write:
                with metrics.lock:
                    metrics.write_inflight -= 1

    @app.get("/__probe/ping")
    async def ping():
        return {"ready": True}

    return fixture, app, maintenance, token, preset_id, preset_revision


def request(client, method, path, **kwargs):
    response = getattr(client, method)(path, **kwargs)
    assert response.status_code < 300, (path, response.status_code)
    return response.json()


def authorize(client):
    def routes():
        return request(client, "get", API + "/maintenance-authorizations")["routes"]

    for source in [item["source_plugin_id"] for item in routes()]:
        route = next(item for item in routes() if item["source_plugin_id"] == source)
        missing = route.get("embedding_permission")
        if missing:
            request(
                client,
                "post",
                API + "/embedding-authorizations/grant",
                json={
                    "source_plugin_id": source,
                    "authority_scope_digest": missing["authority_scope_digest"],
                    "embedding_binding_digest": missing["binding_digest"],
                    "authorize_exact_scope": True,
                },
            )
    for route in routes():
        request(
            client,
            "post",
            API + "/maintenance-authorizations/grant",
            json={
                "source_plugin_id": route["source_plugin_id"],
                "authority_scope_digest": route["authority_scope_digest"],
                "authorize_exact_scope": True,
            },
        )


def source_counts(home):
    connection = connect_readonly_database(database_path(home))
    try:
        return {
            "events": len(SQLiteEventStore(connection).list_events()),
            "source_messages": SQLiteMessageRelevanceSource(connection).count(),
            "source_revision": SQLiteMessageRelevanceSource(connection).current_revision()[0],
        }
    finally:
        connection.close()


def add_turn(client, preset_id, revision, text):
    session = request(
        client, "post", "/api/v1/agent-sessions", headers={"Idempotency-Key": str(uuid4())}, json={}
    )["session"]["session_id"]
    return request(
        client,
        "post",
        f"/api/v1/agent-sessions/{session}/turns",
        headers={"Idempotency-Key": str(uuid4())},
        json={
            "preset_id": preset_id,
            "preset_revision": revision,
            "goal": [{"type": "text", "text": text}],
        },
    )


def level(client, app, maintenance, home, preset_id, revision, concurrency, turns):
    metrics = Metrics()
    done = Event()
    barrier = Barrier(concurrency + 1)
    errors = []
    add_turn(client, preset_id, revision, "Pending background vectorization for measured overlap")
    before_events = source_counts(home)

    def measured(label, method, path, **kwargs):
        start = time.perf_counter()
        try:
            response = getattr(client, method)(path, **kwargs)
            metrics.record("http", (label, time.perf_counter() - start, response.status_code))
            return response
        except BaseException as error:
            metrics.record("http", (label, time.perf_counter() - start, error_code(error)))
            raise

    def writer(index):
        barrier.wait(timeout=20)
        for ordinal in range(index, turns, concurrency):
            response = measured(
                "create_session",
                "post",
                "/api/v1/agent-sessions",
                headers={"Idempotency-Key": str(uuid4()), "X-Probe-Worker": str(index)},
                json={},
            )
            if response.status_code >= 300:
                continue
            session_id = response.json()["session"]["session_id"]
            measured(
                "submit_turn",
                "post",
                f"/api/v1/agent-sessions/{session_id}/turns",
                headers={"Idempotency-Key": str(uuid4())},
                json={
                    "preset_id": preset_id,
                    "preset_revision": revision,
                    "goal": [
                        {
                            "type": "text",
                            "text": f"Disposable concurrency request {concurrency}/{ordinal}",
                        }
                    ],
                },
            )

    def read(label, path):
        while not done.is_set():
            measured(label, "get", path)
            done.wait(0.1)

    def maintain():
        while not done.is_set():
            maintenance.reconcile()
            attempt = maintenance.run_once()
            metrics.record("maintenance", attempt.reason_code)
            done.wait(0.01 if attempt.more_work else 0.05)

    async def heartbeat():
        deadline = time.perf_counter() + 0.025
        while not done.is_set():
            await asyncio.sleep(max(0, deadline - time.perf_counter()))
            now = time.perf_counter()
            metrics.record("heartbeat", max(0, now - deadline))
            deadline += 0.025

    started = time.perf_counter()
    app.state.probe_metrics = metrics
    with instrument(metrics), ThreadPoolExecutor(max_workers=concurrency + 5) as pool:
        reader_futures = [
            pool.submit(read, label, path)
            for label, path in [
                ("status", "/api/v1/operational-status"),
                ("profiles", "/api/v1/agent-run-composition-presets"),
                ("permissions", "/api/v1/permission-grants"),
                ("ping", "/__probe/ping"),
            ]
        ]
        worker = pool.submit(maintain)
        ticker = client.portal.start_task_soon(heartbeat)
        writers = [pool.submit(writer, index) for index in range(concurrency)]
        if not metrics.embedding_started.wait(20):
            errors.append("no_background_embedding_overlap")
        metrics.released_at = time.perf_counter()
        barrier.wait(timeout=20)
        metrics.writer_release.set()
        try:
            for future in writers:
                try:
                    future.result(timeout=180)
                except BaseException as error:
                    errors.append(error_code(error))
        finally:
            writers_finished = time.perf_counter()
            done.set()
            for future in [*reader_futures, worker, ticker]:
                try:
                    future.result(timeout=30)
                except BaseException as error:
                    errors.append(error_code(error))
    app.state.probe_metrics = None
    elapsed = time.perf_counter() - started
    drain = []
    for _ in range(40):
        maintenance.reconcile()
        attempt = maintenance.run_once()
        drain.append(attempt.reason_code)
        if str(attempt.state) == "idle":
            break
    else:
        errors.append("drain_limit")
    status = request(client, "get", "/api/v1/operational-status")
    indexes = request(client, "get", API + "/indexes")["indexes"]
    return {
        "concurrent_request_workers": concurrency,
        "requested_turns": turns,
        "create_attempts": sum(v[0] == "create_session" for v in metrics.http),
        "accepted_turns": sum(v[0] == "submit_turn" and v[2] == 202 for v in metrics.http),
        "elapsed_seconds": round(elapsed, 3),
        "writer_burst_seconds": round(writers_finished - metrics.released_at, 3),
        "counts_before": before_events,
        "counts_after": source_counts(home),
        "errors": errors,
        "unresolved_failures": status["unresolved_count"],
        "indexes": [{"state": item["state"]} for item in indexes],
        "drain": dict(Counter(drain)),
        **metrics.summary(),
    }


def _child(args):
    args.work_dir.mkdir(parents=True, exist_ok=False)
    begin = time.perf_counter()
    fixture, app, maintenance, token, preset_id, revision = setup(args.work_dir, args.plugin_root)
    with TestClient(app, headers={"Authorization": "Bearer " + token}) as client:
        authorize(client)
        for number in range(args.history_turns):
            add_turn(client, preset_id, revision, f"Synthetic historic request {number}")
        maintenance.reconcile()
        for _ in range(30):
            if str(maintenance.run_once().state) == "idle":
                break
        else:
            raise AssertionError("initial maintenance did not settle")
        warmup = {}
        for label, path in [
            ("status", "/api/v1/operational-status"),
            ("profiles", "/api/v1/agent-run-composition-presets"),
            ("permissions", "/api/v1/permission-grants"),
            ("ping", "/__probe/ping"),
        ]:
            start = time.perf_counter()
            request(client, "get", path)
            warmup[label] = round((time.perf_counter() - start) * 1000, 3)
        source_coordinates = {
            "head": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
            ).strip(),
            "dirty_diff_sha256": hashlib.sha256(
                subprocess.check_output(["git", "diff", "HEAD"], cwd=ROOT)
            ).hexdigest(),
            "probe_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        }
        source_coordinates["untracked_python_sha256"] = {
            name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            for name in subprocess.check_output(
                ["git", "ls-files", "--others", "--exclude-standard", "branespace"],
                cwd=ROOT,
                text=True,
            ).splitlines()
            if name.endswith(".py")
        }
        report = {
            "source_coordinates": source_coordinates,
            "transport": "in-process ASGI; one persistent event loop; no TCP listener",
            "history_turns": args.history_turns,
            "first_read_ms": warmup,
            "scope": "concurrent HTTP turn admission and real-plugin indexing; no active Agent inference",
            "setup_seconds": round(time.perf_counter() - begin, 3),
            "cpu_count": os.cpu_count(),
            "initial_loadavg": os.getloadavg(),
            "levels": [],
        }
        print(json.dumps({"setup_seconds": report["setup_seconds"], "ready": True}), flush=True)
        concurrency = args.child_level
        result = level(
            client,
            app,
            maintenance,
            fixture.app_home,
            preset_id,
            revision,
            concurrency,
            args.turns,
        )
        result["passed"] = _passed(result)
        report["levels"].append(result)
        (args.work_dir / "results.json").write_text(json.dumps(report, indent=2))
        print(
            json.dumps(
                {
                    "concurrency": concurrency,
                    "elapsed": result["elapsed_seconds"],
                    "errors": result["errors"],
                    "http": result["http"],
                    "uow_wait": result["uow_acquisition"],
                    "uow_hold": result["uow_hold"],
                    "heartbeat": result["event_loop_lag"],
                    "unresolved": result["unresolved_failures"],
                }
            ),
            flush=True,
        )
    print("CLEANUP complete: probe clients, executors, connections closed", flush=True)
    return 0 if result["passed"] else 1


def _passed(result):
    return (
        not result["errors"]
        and result["accepted_turns"] == result["requested_turns"]
        and result["create_attempts"] == result["requested_turns"]
        and result["max_simultaneous_write_handlers"] >= result["concurrent_request_workers"]
        and result["unresolved_failures"] == 0
        and len(result["indexes"]) == 2
        and all(item["state"] == "ready" for item in result["indexes"])
        and result["embedding_latency"]["count"] > 0
        and all(
            int(key.rsplit(":", 1)[1]) < 300
            for key in result["http_statuses"]
            if key.rsplit(":", 1)[1].isdigit()
        )
        and all(key.rsplit(":", 1)[1].isdigit() for key in result["http_statuses"])
        and result["counts_after"]["source_messages"] - result["counts_before"]["source_messages"]
        == result["requested_turns"]
    )


def _run_matrix(args, levels):
    args.work_dir.mkdir(parents=True, exist_ok=False)
    summary = {
        "scope": "R&D HTTP admission with concurrent real-plugin indexing; no active Agent inference",
        "levels": [],
    }
    failed = False
    for concurrency in levels:
        work_dir = args.work_dir / f"level-{concurrency}"
        command = [
            sys.executable,
            "-u",
            "-m",
            "tools.development.concurrency_rehearsal",
            "--plugin-root",
            str(args.plugin_root.resolve()),
            "--work-dir",
            str(work_dir),
            "--child-level",
            str(concurrency),
            "--turns",
            str(args.turns),
            "--history-turns",
            str(args.history_turns),
        ]
        print(f"Starting {concurrency} simultaneous admission workers in a fresh home.", flush=True)
        log_path = args.work_dir / f"level-{concurrency}.log"
        try:
            with log_path.open("w") as log:
                process = subprocess.run(
                    command,
                    cwd=ROOT,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=240,
                    check=False,
                )
            code = process.returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
        result_path = work_dir / "results.json"
        try:
            result = json.loads(result_path.read_text()) if result_path.exists() else None
        except json.JSONDecodeError:
            result = None
            code = "invalid_result_json"
        if code == 0 and result is None:
            code = "missing_result_json"
        entry = {
            "concurrency": concurrency,
            "exit_code": code,
            "log": str(log_path),
            "result": result,
        }
        summary["levels"].append(entry)
        (args.work_dir / "results.json").write_text(json.dumps(summary, indent=2))
        print(
            json.dumps(
                {"concurrency": concurrency, "exit_code": code, "result_path": str(result_path)}
            ),
            flush=True,
        )
        if code != 0:
            failed = True
            break
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--work-dir",
        type=Path,
        required=True,
        help="New disposable evidence directory; existing paths are rejected.",
    )
    parser.add_argument(
        "--plugin-root",
        type=Path,
        required=True,
        help="Explicit source root containing relevance.local_vector and crm.simple.",
    )
    parser.add_argument(
        "--levels",
        default="1,4,8,16",
        help="Unique comma-separated concurrent request counts, each between 1 and 16.",
    )
    parser.add_argument(
        "--turns", type=int, default=64, help="Total new submitted turns per level (1–256)."
    )
    parser.add_argument(
        "--history-turns",
        type=int,
        default=100,
        help="Equal synthetic historical turns in every fresh home (0–256).",
    )
    parser.add_argument("--child-level", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        levels = (
            [args.child_level]
            if args.child_level is not None
            else [int(value) for value in args.levels.split(",")]
        )
    except ValueError:
        parser.error("--levels requires comma-separated integers")
    if (
        not levels
        or len(set(levels)) != len(levels)
        or any(not 1 <= value <= 16 for value in levels)
    ):
        parser.error("Each level must be unique and between 1 and 16.")
    if not max(levels) <= args.turns <= 256:
        parser.error("--turns must cover every concurrent worker and be at most 256.")
    if not 0 <= args.history_turns <= 256:
        parser.error("--history-turns must be between 0 and 256.")
    args.work_dir = args.work_dir.resolve()
    return _child(args) if args.child_level is not None else _run_matrix(args, levels)


if __name__ == "__main__":
    raise SystemExit(main())
