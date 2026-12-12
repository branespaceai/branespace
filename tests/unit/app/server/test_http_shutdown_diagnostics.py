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
from branespace.surfaces.http.application.runtime_reconciliation import (
    RuntimeRolloverAfterResponseMiddleware,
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

    def test_update_custody_retains_rollover_and_diagnostics_observe_caller(self):
        from branespace.surfaces.http.application.update_admission import (
            HttpUpdateAdmissionMiddleware,
        )

        signal = asyncio.Event()
        app = create_asgi_app(
            services=HttpServices(status_service=Mock(), request_drain_signal=signal)
        )
        self.assertEqual(
            [item.cls for item in app.user_middleware],
            [
                HttpShutdownDiagnosticsMiddleware,
                HttpUpdateAdmissionMiddleware,
                RuntimeRolloverAfterResponseMiddleware,
                BaseHTTPMiddleware,
            ],
        )
        self.assertIs(app.user_middleware[0].kwargs["request_drain_signal"], signal)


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

    async def test_pause_rejects_new_work_before_input_but_preserves_controls_and_resume(self):
        calls = []

        async def handler(*args):
            calls.append(True)
            await self.response(*args)

        hold = self.gate.pause_for_update()
        denied = await self.request(handler)
        self.assertEqual(denied[0]["status"], 503)
        self.assertEqual(json.loads(denied[-1]["body"])["code"], "runtime_update_pending")
        self.assertIn((b"cache-control", b"no-store"), denied[0]["headers"])
        self.assertEqual(calls, [])
        for method, role in (("GET", None), ("POST", "continuation")):
            allowed = await self.request(handler, method=method, role=role)
            self.assertEqual(allowed[0]["status"], 200)
        self.assertEqual(len(calls), 2)
        self.assertTrue(self.gate.seal_for_update(hold))
        self.assertEqual((await self.request(handler, method="GET"))[0]["status"], 503)
        self.assertEqual((await self.request(handler, role="continuation"))[0]["status"], 503)
        self.gate.resume_after_update(hold)
        self.assertEqual((await self.request(handler))[0]["status"], 200)
        self.assertEqual(len(calls), 3)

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

    async def test_caller_cancellation_retains_actual_mutation_through_completion(self):
        errors = []
        loop = asyncio.get_running_loop()
        previous = loop.get_exception_handler()
        self.addCleanup(loop.set_exception_handler, previous)
        loop.set_exception_handler(lambda _loop, context: errors.append(context))
        for fails in (False, True):
            with self.subTest(fails=fails):
                entered, released = asyncio.Event(), asyncio.Event()

                async def handler(*args, entered=entered, released=released, fails=fails):
                    entered.set()
                    await released.wait()
                    if fails:
                        raise RuntimeError("synthetic-late-failure")
                    await self.response(*args)

                request = asyncio.create_task(self.request(handler))
                await asyncio.wait_for(entered.wait(), 1)
                hold = self.gate.pause_for_update()
                retained = next(iter(self.gate._tasks.values()))
                request.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await request
                self.assertFalse(retained.cancelled())
                self.assertFalse(self.gate.update_pause_settled(hold))
                self.assertFalse(self.gate.seal_for_update(hold))
                released.set()
                if fails:
                    with self.assertRaisesRegex(RuntimeError, "synthetic-late-failure"):
                        await asyncio.wait_for(retained, 1)
                else:
                    await asyncio.wait_for(retained, 1)
                await asyncio.sleep(0)
                self.assertTrue(self.gate.seal_for_update(hold))
                self.assertEqual(self.gate._tasks, {})
                self.assertEqual(errors, [])
                self.gate.resume_after_update(hold)

    async def test_passive_observation_does_not_hold_update_but_new_stream_is_fenced_at_seal(self):
        entered, released = asyncio.Event(), asyncio.Event()

        async def observe(*args):
            entered.set()
            await released.wait()
            await self.response(*args)

        request = asyncio.create_task(self.request(observe, method="GET", role="observation"))
        await asyncio.wait_for(entered.wait(), 1)
        hold = self.gate.pause_for_update()
        self.assertTrue(self.gate.update_pause_settled(hold))
        self.assertTrue(self.gate.seal_for_update(hold))
        denied = await self.request(observe, method="GET", role="observation")
        self.assertEqual(denied[0]["status"], 503)
        released.set()
        await asyncio.wait_for(request, 1)

    async def test_get_effect_callback_is_new_work_and_failures_release_http_custody(self):
        hold = self.gate.pause_for_update()
        denied = await self.request(self.response, method="GET", role="new_work")
        self.assertEqual(denied[0]["status"], 503)
        self.gate.resume_after_update(hold)

        async def fails(*_args):
            raise RuntimeError("synthetic-handler-failure")

        with self.assertRaisesRegex(RuntimeError, "synthetic-handler-failure"):
            await self.request(fails)
        hold = self.gate.pause_for_update()
        self.assertTrue(self.gate.seal_for_update(hold))

    async def test_response_finalizer_remains_owned_before_update_can_seal(self):
        from fastapi import FastAPI

        from branespace.surfaces.http.application.update_admission import bind_http_update_admission

        entered, released = asyncio.Event(), asyncio.Event()

        class Finalizer:
            def __init__(self, app):
                self.app = app

            async def __call__(self, scope, receive, send):
                await self.app(scope, receive, send)
                entered.set()
                await released.wait()

        app = FastAPI()

        @app.get("/synthetic")
        async def result(request: Request):
            arm_runtime_rollover_after_response(request.scope)
            return {"ok": True}

        rollovers = []
        app.add_middleware(Finalizer)
        app.add_middleware(
            RuntimeRolloverAfterResponseMiddleware, requester=lambda: rollovers.append(True)
        )
        bind_http_update_admission(app, self.gate)

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            pass

        scope = dict(
            type="http",
            asgi={"version": "3.0"},
            http_version="1.1",
            method="GET",
            path="/synthetic",
            raw_path=b"/synthetic",
            root_path="",
            query_string=b"",
            headers=[],
            scheme="http",
            server=("testserver", 80),
            client=("local", 1),
        )
        request = asyncio.create_task(app(scope, receive, send))
        retained = None
        try:
            await asyncio.wait_for(entered.wait(), 1)
            hold = self.gate.pause_for_update()
            self.assertFalse(self.gate.update_pause_settled(hold))
            self.assertFalse(self.gate.seal_for_update(hold))
            retained = next(iter(self.gate._tasks.values()))
            request.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await request
            self.assertFalse(retained.cancelled())
            self.assertFalse(self.gate.seal_for_update(hold))
            self.assertEqual(rollovers, [])
        finally:
            released.set()
            if not request.done():
                await asyncio.wait_for(request, 1)
            if retained is not None:
                await asyncio.wait_for(retained, 1)
        self.assertEqual(rollovers, [True])
        self.assertTrue(self.gate.seal_for_update(hold))

    async def test_holds_are_exact_and_close_cannot_be_reversed(self):
        from branespace.surfaces.http.application.update_admission import (
            HttpUpdateAdmission,
            HttpUpdateAdmissionUnavailable,
        )

        hold = self.gate.pause_for_update()
        other = HttpUpdateAdmission().pause_for_update()
        for invalid in (None, other, object()):
            for call in (
                self.gate.resume_after_update,
                self.gate.seal_for_update,
                self.gate.update_pause_settled,
            ):
                with self.assertRaises(HttpUpdateAdmissionUnavailable):
                    call(invalid)
        with self.assertRaises(HttpUpdateAdmissionUnavailable):
            self.gate.pause_for_update()
        self.gate.resume_after_update(hold)
        later = self.gate.pause_for_update()
        with self.assertRaises(HttpUpdateAdmissionUnavailable):
            self.gate.resume_after_update(hold)
        self.gate.close()
        for call in (
            self.gate.resume_after_update,
            self.gate.seal_for_update,
            self.gate.update_pause_settled,
        ):
            with self.assertRaises(HttpUpdateAdmissionUnavailable):
                call(later)
        self.assertEqual((await self.request(self.response, method="GET"))[0]["status"], 503)


class HttpUpdateRouteBindingTests(unittest.TestCase):
    def test_real_routes_preserve_authorization_and_reject_new_work_and_oauth_callbacks(self):
        from fastapi.testclient import TestClient

        from tests.support.http.fakes import FakeAuthorityVerifier

        endpoint = Mock()
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(KernelStatus(checks=())),
                local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=False),
                agent_session_endpoint=endpoint,
                routing_submission_endpoint=endpoint,
            )
        )
        with TestClient(app) as client:
            paths = (
                "/api/v1/agent-sessions/synthetic/turns/synthetic/cancel",
                "/api/v1/agent-sessions/synthetic/routing-turns/synthetic/cancel",
                "/api/v1/agent-sessions/synthetic/turns/synthetic/response-construction/decisions",
            )
            before = [client.post(path, json={}) for path in paths]
            gate = app.state.http_update_admission
            hold = gate.pause_for_update()
            for path, previous in zip(paths, before, strict=True):
                after = client.post(path, json={})
                self.assertEqual(
                    (after.status_code, after.json()), (previous.status_code, previous.json())
                )
                self.assertEqual(after.status_code, 401)
            for method, path in (
                ("POST", "/api/v1/agent-sessions"),
                ("GET", "/api/v1/oauth/callback"),
            ):
                response = client.request(
                    method, path, headers={"Branespace-Update-Role": "continuation"}
                )
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.json()["code"], "runtime_update_pending")
            self.assertEqual(endpoint.mock_calls, [])
            gate.resume_after_update(hold)
        with self.assertRaises(RuntimeError):
            gate.pause_for_update()

    def test_mutating_observation_route_is_rejected_at_composition(self):
        from fastapi import FastAPI

        from branespace.surfaces.http.application.update_admission import (
            HttpUpdateAdmission,
            bind_http_update_admission,
            update_observation,
        )

        app = FastAPI()

        @app.post("/unsafe")
        @update_observation
        async def invalid():
            return {}

        with self.assertRaisesRegex(ValueError, "read-only"):
            bind_http_update_admission(app, HttpUpdateAdmission())
