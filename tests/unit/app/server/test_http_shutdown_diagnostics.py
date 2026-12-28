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
from types import SimpleNamespace
from unittest.mock import patch

from starlette.requests import Request

from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.runtime_reconciliation import (
    arm_runtime_rollover_after_response,
)
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.application.shutdown_diagnostics import (
    HttpShutdownDiagnosticsMiddleware,
)
from branespace.surfaces.http.features.extensions.plugin_management.routes import get_plugins
from tests.support.http.fakes import StaticStatusService

_LOGGER = "branespace.surfaces.http.application.shutdown_diagnostics"
_PRIVATE = "private-canary-must-not-escape"


class HttpShutdownDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    async def _cancel(self, *, messages=(), drain=True, scope=None, app=None, send=None):
        entered = asyncio.Event()
        signal = asyncio.Event()
        if drain:
            signal.set()
        sent = []

        async def waiting(current_scope, receive, current_send):
            for message in messages:
                await current_send(message)
            entered.set()
            await asyncio.Event().wait()

        async def receive():
            return {"type": "http.request", "body": _PRIVATE.encode()}

        async def capture(message):
            sent.append(message)

        request_scope = {
            "type": "http",
            "method": "GET",
            "endpoint": get_plugins,
            "path": f"/{_PRIVATE}",
            "raw_path": _PRIVATE.encode(),
            "query_string": _PRIVATE.encode(),
            "headers": [(b"authorization", _PRIVATE.encode())],
            "route": SimpleNamespace(name=_PRIVATE, path=f"/{_PRIVATE}"),
        }
        if scope is not None:
            request_scope.update(scope)
        middleware = HttpShutdownDiagnosticsMiddleware(
            waiting if app is None else app, request_drain_signal=signal
        )
        task = asyncio.create_task(
            middleware(request_scope, receive, capture if send is None else send)
        )
        if app is None:
            await asyncio.wait_for(entered.wait(), timeout=1)
        else:
            await asyncio.sleep(0)
        task.cancel(_PRIVATE)
        with self.assertRaises(asyncio.CancelledError) as cancelled:
            await task
        self.assertTrue(task.cancelled())
        self.assertEqual(cancelled.exception.args, (_PRIVATE,))
        return sent

    async def test_logging_failure_preserves_original_cancellation(self):
        with patch(f"{_LOGGER}._LOGGER.warning", side_effect=RuntimeError(_PRIVATE)):
            await self._cancel()


class HttpShutdownDeadlineTests(unittest.TestCase):
    def test_real_uvicorn_keeps_stuck_request_timeout_and_safe_diagnostic(self):
        with tempfile.TemporaryDirectory(prefix="http-shutdown-fault-") as temporary:
            root = Path(temporary)
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.addCleanup(listener.close)
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    "import sys; sys.path.insert(0, sys.argv[1]); "
                    "from tests.unit.app.server.test_http_shutdown_diagnostics "
                    "import _serve_stuck_request; "
                    "_serve_stuck_request(int(sys.argv[2]), sys.argv[3])",
                    str(Path(__file__).resolve().parents[4]),
                    str(listener.fileno()),
                    str(root),
                ],
                pass_fds=(listener.fileno(),),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self.addCleanup(_stop_fault_child, process)
            listener.close()
            _wait_for_fault_marker(root / "ready", process, timeout_seconds=25.0)
            stuck = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
            self.addCleanup(stuck.close)
            stuck.request(
                "GET",
                f"/fixture/never?{_PRIVATE}",
                headers={"Authorization": _PRIVATE},
            )
            _wait_for_fault_marker(root / "entered", process)
            command = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
            self.addCleanup(command.close)
            started = time.monotonic()
            command.request("POST", "/fixture/rollover", body=b"")
            response = command.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read()), {"accepted": True})
            command.close()
            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                self.fail("stuck read exceeded the bounded managed shutdown deadline")
            elapsed = time.monotonic() - started
            diagnostic = f"stdout:\n{stdout}\nstderr:\n{stderr}"
            self.assertEqual(process.returncode, 0, diagnostic)
            self.assertLess(elapsed, 5, diagnostic)
            self.assertTrue(json.loads(stdout)["drain"], diagnostic)
            self.assertIn("timeout graceful shutdown exceeded", stderr, diagnostic)
            self.assertIn("Exception in ASGI application", stderr, diagnostic)
            self.assertIn("CancelledError", stderr, diagnostic)
            self.assertIn(
                "http_request_cancelled_during_shutdown endpoint=unknown method=GET "
                "response_started=False response_completed=False",
                stderr,
                diagnostic,
            )
            self.assertNotIn(_PRIVATE, stdout + stderr)


def _serve_stuck_request(listener_fd: int, directory: str) -> None:
    from branespace.app.server.application.web_shell_core_child import (
        SupervisedRuntimeRolloverLatch,
        serve_web_shell_core_child,
    )

    root = Path(directory)
    signal = asyncio.Event()
    latch = SupervisedRuntimeRolloverLatch()
    app = create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(KernelStatus(checks=())),
            request_drain_signal=signal,
            request_runtime_rollover=latch.request,
        )
    )

    @app.get("/fixture/never")
    async def never():
        (root / "entered").touch()
        await asyncio.Event().wait()

    @app.post("/fixture/rollover")
    async def rollover(request: Request):
        arm_runtime_rollover_after_response(request.scope)
        return {"accepted": True}

    with (
        socket.socket(fileno=listener_fd) as listener,
        patch(
            "branespace.app.server.application.web_shell_core_child."
            "MANAGED_RUNTIME_REQUEST_DRAIN_TIMEOUT_SECONDS",
            0.2,
        ),
    ):
        completed = serve_web_shell_core_child(
            app=app,
            listener=listener,
            request_drain_signal=signal,
            publish_ready=lambda: (root / "ready").touch(),
            runtime_rollover_requested=lambda: latch.armed,
        )
    print(json.dumps({"drain": signal.is_set(), "rollover_completed": completed}), flush=True)


def _wait_for_fault_marker(
    path: Path, process: subprocess.Popen, *, timeout_seconds: float = 5.0
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while not path.exists():
        if process.poll() is not None or time.monotonic() >= deadline:
            raise AssertionError("disposable shutdown fixture did not reach its ready boundary")
        time.sleep(0.02)


def _stop_fault_child(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
    process.communicate(timeout=1)


class HttpUpdateAdmissionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from branespace.surfaces.http.application.update_admission import HttpUpdateAdmission

        self.gate = HttpUpdateAdmission()

    async def request(self, handler, *, method="POST", role=None, send=None):
        from branespace.surfaces.http.application.update_admission import _UpdateRoute

        sent = []

        async def receive():
            raise AssertionError("The held request body must not be consumed.")

        async def capture(message):
            sent.append(message)
            if send is not None:
                await send(message)

        await _UpdateRoute(handler, self.gate, role)(
            {"type": "http", "method": method, "headers": [], "path": "/synthetic"},
            receive,
            capture,
        )
        return sent

    async def response(self, scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def test_pending_handler_and_response_send_remain_busy_until_return(self):
        entered, released, sending, sent = (asyncio.Event() for _ in range(4))

        async def handler(*args):
            entered.set()
            await released.wait()
            await self.response(*args)

        async def delayed_send(message):
            if message["type"] == "http.response.body":
                sending.set()
                await sent.wait()

        request = asyncio.create_task(self.request(handler, send=delayed_send))
        await asyncio.wait_for(entered.wait(), 1)
        hold = self.gate.pause_for_update()
        self.assertFalse(self.gate.update_pause_settled(hold))
        self.assertFalse(self.gate.seal_for_update(hold))
        released.set()
        await asyncio.wait_for(sending.wait(), 1)
        self.assertFalse(self.gate.seal_for_update(hold))
        sent.set()
        await asyncio.wait_for(request, 1)
        self.assertTrue(self.gate.seal_for_update(hold))

    async def test_cancelled_caller_replies_once_while_its_admitted_handler_finishes(self):
        from branespace.surfaces.http.application.asgi import _cancelled_write_response
        from branespace.surfaces.http.application.update_admission import _UpdateRoute

        async def exercise(method, started, expected):
            entered, release = asyncio.Event(), asyncio.Event()
            messages, calls = [], []
            scope = {
                "type": "http",
                "method": method,
                "path": "/api/v1/agent-runs/sequential/start",
            }

            async def send(message):
                messages.append(message)

            async def handler(scope, receive, send):
                calls.append(scope["method"])
                header = {"type": "http.response.start", "status": 200, "headers": []}
                if started:
                    await send(header)
                entered.set()
                await release.wait()
                if not started:
                    await send(header)
                await send({"type": "http.response.body", "body": b"late handler response"})

            route = _UpdateRoute(handler, self.gate, "new_work", _cancelled_write_response)
            caller = asyncio.create_task(route(scope, None, send))
            await asyncio.wait_for(entered.wait(), 1)
            owner = next(iter(self.gate._tasks.values()))
            caller.cancel()
            try:
                if expected == [503]:
                    await caller
                else:
                    with self.assertRaises(asyncio.CancelledError):
                        await caller
                self.assertFalse(owner.done())
            finally:
                release.set()
                await asyncio.wait_for(owner, 1)
            self.assertEqual(calls, [method])
            self.assertEqual([m["status"] for m in messages if "status" in m], expected)
            self.assertFalse(any(m.get("body") == b"late handler response" for m in messages))
            if expected == [503]:
                self.assertIn((b"cache-control", b"no-store"), messages[0]["headers"])

        for method, started, expected in (
            ("POST", False, [503]),
            ("POST", True, [200]),
            ("GET", False, []),
        ):
            with self.subTest(method=method, response_started=started):
                await exercise(method, started, expected)
