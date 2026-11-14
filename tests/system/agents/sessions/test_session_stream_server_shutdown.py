"""Actual Uvicorn rollover with a still-active read-only session SSE observer."""

from __future__ import annotations

import asyncio
import http.client
import json
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from starlette.requests import Request
from starlette.responses import Response

from branespace.app.server.application.web_shell_core_child import (
    SupervisedRuntimeRolloverLatch,
    serve_web_shell_core_child,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.runtime_reconciliation import (
    arm_runtime_rollover_after_response,
)
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionProjection,
    AgentSessionSummaryProjection,
)
from tests.integration.agents.sessions.http_session_fixtures import (
    AUTHORIZATION,
    route_services,
)

_SESSION_ID = "00000000-0000-4000-8000-000000000011"
_TURN_ID = "00000000-0000-4000-8000-000000000012"
_RESPONSE_BODY = b'{"runtime_change_committed":true}'


class SessionStreamServerShutdownTests(unittest.TestCase):
    def test_managed_rollover_closes_active_session_stream_without_shutdown_timeout(self):
        with tempfile.TemporaryDirectory(prefix="session-stream-rollover-") as temporary:
            result_path = Path(temporary) / "child-result.json"
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.addCleanup(listener.close)
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    "import sys; sys.path.insert(0, sys.argv[1]); "
                    "from tests.system.agents.sessions.test_session_stream_server_shutdown "
                    "import _serve_child; _serve_child(int(sys.argv[2]), sys.argv[3])",
                    str(Path(__file__).resolve().parents[4]),
                    str(listener.fileno()),
                    str(result_path),
                ],
                pass_fds=(listener.fileno(),),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self.addCleanup(_stop_child, child)
            listener.close()
            _wait_until_ready(port, child)
            stream_connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            self.addCleanup(stream_connection.close)
            stream_connection.request(
                "GET", f"/api/v1/agent-sessions/{_SESSION_ID}/stream", headers=AUTHORIZATION
            )
            stream = stream_connection.getresponse()
            self.assertEqual(stream.status, 200)
            self.assertEqual(stream.headers["Cache-Control"], "no-store")
            initial = bytearray()
            while not initial.endswith(b"\n\n"):
                line = stream.readline()
                self.assertTrue(line, "session stream ended before its active snapshot")
                initial.extend(line)
            snapshot = json.loads(
                next(line[6:] for line in initial.splitlines() if line.startswith(b"data: "))
            )
            self.assertEqual(snapshot["session"]["active_turn_state"], "running")
            command = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            self.addCleanup(command.close)
            command.request("POST", "/fixture/runtime-rollover", body=b"apply-once")
            accepted = command.getresponse()
            self.assertEqual(accepted.status, 200)
            self.assertEqual(accepted.read(), _RESPONSE_BODY)
            command.close()
            stream_error = None
            try:
                trailing = stream.read()
            except (OSError, http.client.HTTPException) as error:
                trailing = b""
                stream_error = type(error).__name__
            stream_connection.close()
            try:
                stdout, stderr = child.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                self.fail("supervised child did not return after the rollover request")
            diagnostic = f"stdout:\n{stdout}\nstderr:\n{stderr}"
            self.assertEqual(child.returncode, 0, diagnostic)
            state = json.loads(result_path.read_text())
            self.assertEqual(
                {
                    key: state[key]
                    for key in (
                        "command_bodies",
                        "rollover_requests",
                        "lifespan_started",
                        "lifespan_stopped",
                        "rollover_completed",
                        "drain",
                    )
                },
                {
                    "command_bodies": ["apply-once"],
                    "rollover_requests": [True],
                    "lifespan_started": True,
                    "lifespan_stopped": True,
                    "rollover_completed": True,
                    "drain": True,
                },
                diagnostic,
            )
            self.assertGreaterEqual(state["activity_reads"], 1)
            self.assertIsNone(stream_error, diagnostic)
            self.assertEqual(trailing, b"", diagnostic)
            self.assertNotIn(b"event: unavailable", initial + trailing)
            self.assertEqual((initial + trailing).count(b"event: "), 1)
            for forbidden in (
                "timeout graceful shutdown exceeded",
                "Exception in ASGI application",
                "CancelledError",
                "Cancel 1 running task",
            ):
                self.assertNotIn(forbidden, stderr, diagnostic)


def _serve_child(listener_fd: int, result_path: str) -> None:
    from dataclasses import replace

    state = {
        "command_bodies": [],
        "rollover_requests": [],
        "lifespan_started": False,
        "lifespan_stopped": False,
        "rollover_completed": False,
        "activity_reads": 0,
    }
    drain = asyncio.Event()
    latch = SupervisedRuntimeRolloverLatch()

    def request_rollover():
        result = latch.request()
        state["rollover_requests"].append(result)
        return result

    app = create_asgi_app(
        services=replace(
            route_services(_ActiveSessionEndpoint(state), request_drain_signal=drain),
            lifespan_startup_service=_Lifespan(state),
            request_runtime_rollover=request_rollover,
        )
    )

    @app.post("/fixture/runtime-rollover")
    async def rollover(request: Request):
        state["command_bodies"].append((await request.body()).decode("ascii"))
        arm_runtime_rollover_after_response(request.scope)
        return Response(_RESPONSE_BODY, media_type="application/json")

    with socket.socket(fileno=listener_fd) as listener:
        state["rollover_completed"] = serve_web_shell_core_child(
            app=app,
            listener=listener,
            request_drain_signal=drain,
            publish_ready=lambda: None,
            runtime_rollover_requested=lambda: latch.armed,
        )
    state["drain"] = drain.is_set()
    Path(result_path).write_text(json.dumps(state))


class _Lifespan:
    def __init__(self, state):
        self.state = state

    async def start(self):
        self.state["lifespan_started"] = True

    async def stop(self):
        self.state["lifespan_stopped"] = True


class _ActiveSessionEndpoint:
    def __init__(self, state):
        self.state = state
        # A stale active observation keeps the read-only stream open without
        # introducing a real Run or any effect into the rollover rehearsal.
        self.projection = AgentSessionProjection(
            summary=AgentSessionSummaryProjection(
                session_id=_SESSION_ID,
                title="Read-only active snapshot",
                created_at="2026-09-27T12:00:00Z",
                updated_at="2026-09-27T12:00:00Z",
                turn_count=0,
                latest_turn_id=None,
                latest_turn_state=None,
                active_turn_id=_TURN_ID,
                active_turn_state="running",
                archived=False,
                revision=1,
            ),
            turns=(),
            has_more=False,
            next_cursor=None,
        )

    def get(self, *, session_id, limit, after_sequence):
        assert session_id == _SESSION_ID and after_sequence is None
        return self.projection

    def activity_snapshot(self, *, session_id, after_by_turn):
        assert session_id == _SESSION_ID
        self.state["activity_reads"] += 1
        return ()

    def open_corpus_revision_wait(self):
        return self

    def changed(self):
        return False

    def close(self):
        self.state["wait_closed"] = True


def _wait_until_ready(port, process):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=0.2)
        try:
            connection.request("GET", "/api/v1/status")
            response = connection.getresponse()
            if response.status == 200:
                response.read()
                return
        except OSError, http.client.HTTPException:
            if process.poll() is not None:
                stdout, stderr = process.communicate(timeout=1)
                raise AssertionError(f"child exited before readiness: {stdout}\n{stderr}") from None
            time.sleep(0.02)
        finally:
            connection.close()
    raise AssertionError("child did not become ready")


def _stop_child(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
    if process.stdout is not None:
        process.stdout.close()
    if process.stderr is not None:
        process.stderr.close()
