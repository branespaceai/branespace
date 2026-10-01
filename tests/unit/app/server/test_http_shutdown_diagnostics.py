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
from types import FunctionType, SimpleNamespace
from unittest.mock import Mock, patch

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.application.shutdown_diagnostics import (
    HttpShutdownDiagnosticsMiddleware,
)
from branespace.surfaces.http.features.extensions.plugin_management.routes import get_plugins
from branespace.surfaces.http.features.extensions.plugin_management.runtime_reconciliation import (
    RuntimeRolloverAfterResponseMiddleware,
    arm_runtime_rollover_after_response,
)
from tests.support.http.fakes import StaticStatusService

_LOGGER = "branespace.surfaces.http.application.shutdown_diagnostics"
_PRIVATE = "private-canary-must-not-escape"
_HOST = f"{get_plugins.__module__}.{get_plugins.__name__}"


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

    async def test_real_cancellation_logs_only_verified_endpoint_and_response_progress(self):
        for messages, started, completed in (
            ((), False, False),
            (({"type": "http.response.start", "status": 200},), True, False),
            (
                (
                    {"type": "http.response.start", "status": 200},
                    {"type": "http.response.body", "body": _PRIVATE.encode(), "more_body": True},
                ),
                True,
                False,
            ),
            (
                (
                    {"type": "http.response.start", "status": 200},
                    {"type": "http.response.body", "body": _PRIVATE.encode()},
                ),
                True,
                True,
            ),
            (
                (
                    {"type": "http.response.start", "status": 200},
                    {"type": "http.response.pathsend", "path": _PRIVATE},
                ),
                True,
                True,
            ),
        ):
            with self.subTest(started=started, completed=completed, messages=len(messages)):
                with self.assertLogs(_LOGGER, level="WARNING") as logged:
                    sent = await self._cancel(messages=messages)
                self.assertEqual(sent, list(messages))
                self.assertEqual(len(logged.records), 1)
                self.assertEqual(
                    logged.records[0].getMessage(),
                    f"http_request_cancelled_during_shutdown endpoint={_HOST} method=GET "
                    f"response_started={started} response_completed={completed}",
                )
                self.assertNotIn(_PRIVATE, str(vars(logged.records[0])))
                self.assertIsNone(logged.records[0].exc_info)

    async def test_non_drain_cancellation_and_non_http_cancellation_are_silent(self):
        with self.assertNoLogs(_LOGGER):
            await self._cancel(drain=False)
            await self._cancel(scope={"type": "websocket"})

    async def test_direct_cancelled_error_without_task_cancellation_is_silent(self):
        async def app(scope, receive, send):
            raise asyncio.CancelledError(_PRIVATE)

        signal = asyncio.Event()
        signal.set()
        middleware = HttpShutdownDiagnosticsMiddleware(app, request_drain_signal=signal)
        with self.assertNoLogs(_LOGGER), self.assertRaises(asyncio.CancelledError):
            await middleware({"type": "http", "endpoint": get_plugins}, None, None)

    async def test_custom_endpoint_names_and_forged_host_metadata_are_not_logged(self):
        def custom():
            pass

        custom.__name__ = _PRIVATE
        forged = FunctionType(get_plugins.__code__, get_plugins.__globals__, get_plugins.__name__)
        forged.__module__ = get_plugins.__module__

        class UntrustedCallable:
            def __getattribute__(self, name):
                raise AssertionError("untrusted attributes must not be inspected")

        for endpoint in (custom, forged, UntrustedCallable(), None):
            with self.subTest(endpoint_type=type(endpoint).__name__):
                with self.assertLogs(_LOGGER, level="WARNING") as logged:
                    await self._cancel(scope={"endpoint": endpoint, "method": _PRIVATE})
                self.assertEqual(
                    logged.records[0].getMessage(),
                    "http_request_cancelled_during_shutdown endpoint=unknown method=unknown "
                    "response_started=False response_completed=False",
                )
                self.assertNotIn(_PRIVATE, str(vars(logged.records[0])))

    async def test_logging_failure_preserves_original_cancellation(self):
        with patch(f"{_LOGGER}._LOGGER.warning", side_effect=RuntimeError(_PRIVATE)):
            await self._cancel()

    async def test_real_application_identifies_host_route_when_response_send_is_cancelled(self):
        signal, body_started = asyncio.Event(), asyncio.Event()
        signal.set()
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(KernelStatus(checks=())),
                request_drain_signal=signal,
            )
        )

        async def receive():
            await asyncio.Event().wait()

        async def send(message):
            if message["type"] == "http.response.body":
                body_started.set()
                await asyncio.Event().wait()

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "scheme": "http",
            "method": "GET",
            "path": "/api/v1/status",
            "root_path": "",
            "query_string": _PRIVATE.encode(),
            "headers": [(b"authorization", _PRIVATE.encode())],
            "client": ("127.0.0.1", 1234),
            "server": ("127.0.0.1", 5678),
        }
        task = asyncio.create_task(app(scope, receive, send))
        await asyncio.wait_for(body_started.wait(), timeout=1)
        with self.assertLogs(_LOGGER, level="WARNING") as logged:
            task.cancel(_PRIVATE)
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(
            logged.records[0].getMessage(),
            "http_request_cancelled_during_shutdown "
            "endpoint=branespace.surfaces.http.features.substrate_inspection.routes.get_status "
            "method=GET response_started=True response_completed=False",
        )
        self.assertNotIn(_PRIVATE, str(vars(logged.records[0])))

    async def test_failed_send_is_not_recorded_as_completed(self):
        entered = asyncio.Event()

        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200})
            entered.set()
            await send({"type": "http.response.body", "body": _PRIVATE.encode()})

        async def send(message):
            if message["type"] == "http.response.body":
                await asyncio.Event().wait()

        with self.assertLogs(_LOGGER, level="WARNING") as logged:
            await self._cancel(app=app, send=send)
        self.assertTrue(entered.is_set())
        self.assertIn("response_started=True response_completed=False", logged.output[0])

    def test_diagnostics_wrap_response_middleware_inside_runtime_rollover(self):
        signal = asyncio.Event()
        app = create_asgi_app(
            services=HttpServices(status_service=Mock(), request_drain_signal=signal)
        )
        self.assertEqual(
            [item.cls for item in app.user_middleware],
            [
                RuntimeRolloverAfterResponseMiddleware,
                HttpShutdownDiagnosticsMiddleware,
                BaseHTTPMiddleware,
            ],
        )
        self.assertIs(app.user_middleware[1].kwargs["request_drain_signal"], signal)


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
            _wait_for_fault_marker(root / "ready", process)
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


def _wait_for_fault_marker(path: Path, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + 5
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
