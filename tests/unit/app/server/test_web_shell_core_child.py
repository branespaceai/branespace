from __future__ import annotations

import asyncio
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.web_shell.processes import _pipe_argument, _popen
from branespace.app.server.application.main import (
    SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
)
from branespace.app.server.application.web_shell_core_child import (
    MANAGED_RUNTIME_REQUEST_DRAIN_TIMEOUT_SECONDS,
    SupervisedRuntimeRolloverLatch,
    WebShellCoreChildError,
    serve_web_shell_core_child,
)


class WebShellCoreChildServerTests(unittest.TestCase):
    def test_runtime_rollover_latch_is_single_flight_under_concurrency(self) -> None:
        latch = SupervisedRuntimeRolloverLatch()
        barrier = threading.Barrier(8)
        result_lock = threading.Lock()
        results: list[bool] = []

        def request() -> None:
            barrier.wait(timeout=2)
            result = latch.request()
            with result_lock:
                results.append(result)

        threads = [threading.Thread(target=request) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)

        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(results.count(True), 1)
        self.assertEqual(results.count(False), 7)
        self.assertTrue(latch.armed)

    def test_real_uvicorn_delivers_rollover_response_drains_and_returns(self) -> None:
        self._exercise_real_shutdown(parent_loss=False)

    def test_real_uvicorn_parent_eof_settles_lifespan_without_planned_rollover(self) -> None:
        self._exercise_real_shutdown(parent_loss=True)

    def _exercise_real_shutdown(self, *, parent_loss: bool) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        death_r, death_w = os.pipe()
        self.addCleanup(os.close, death_r)
        death_writer = os.fdopen(death_w, "wb")
        self.addCleanup(death_writer.close)
        process = _popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                _REAL_UVICORN_ROLLOVER_CHILD,
                str(listener.fileno()),
                str(_pipe_argument(death_r)),
                "parent-loss" if parent_loss else "rollover",
            ],
            pass_fds=(death_r,),
            pass_sockets=(listener,),
            environment=dict(os.environ),
        )
        self.addCleanup(_stop_process, process)
        listener.close()

        response_status: int | None = None
        response_body: bytes | None = None
        deadline = time.monotonic() + 5.0
        last_connection_error: BaseException | None = None
        while response_status is None:
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
            try:
                connection.request("POST", "/runtime-rollover", body=b"")
                response = connection.getresponse()
                response_status = response.status
                response_body = response.read()
            except (ConnectionError, OSError, http.client.HTTPException) as exc:
                last_connection_error = exc
                if process.poll() is not None or time.monotonic() >= deadline:
                    stdout, stderr = process.communicate(timeout=1)
                    self.fail(
                        "real Uvicorn server did not accept the rollover request: "
                        f"{last_connection_error!r}\nstdout:\n{stdout}\nstderr:\n{stderr}"
                    )
                time.sleep(0.02)
            finally:
                connection.close()

        self.assertEqual(response_status, 200)
        self.assertEqual(response_body, b'{"ok":true}')
        if parent_loss:
            # The test's writer is the only live parent endpoint. Closing it
            # exercises the product watcher and real Uvicorn lifespan together.
            death_writer.close()
        try:
            stdout, stderr = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            self.fail("real Uvicorn server did not return after the rollover request")
        self.assertEqual(
            process.returncode,
            0,
            f"real Uvicorn child exited abnormally\nstdout:\n{stdout}\nstderr:\n{stderr}",
        )
        self.assertEqual(
            json.loads(stdout),
            {
                "body_sent": True,
                "drain": True,
                "lifespan_started": True,
                "lifespan_stopped": True,
                "request_results": [] if parent_loss else [True],
                "rollover_completed": not parent_loss,
                "parent_lost": parent_loss,
            },
        )

    def test_serves_reserved_listener_publishes_ready_and_requests_drain(self) -> None:
        _BaseServer.last_instance = None
        uvicorn = _fake_uvicorn_module(server_type=_StartedServer)
        listener = Mock()
        listener.getsockname.return_value = ("127.0.0.1", 49153)
        request_drain_signal = asyncio.Event()
        publish_ready = Mock()
        app = object()

        with patch.dict(sys.modules, {"uvicorn": uvicorn}):
            serve_web_shell_core_child(
                app=app,
                listener=listener,
                request_drain_signal=request_drain_signal,
                publish_ready=publish_ready,
            )

        server = _BaseServer.last_instance
        assert server is not None
        self.assertEqual(server.sockets, [listener])
        self.assertEqual(server.exit_signal, signal.SIGTERM)
        self.assertTrue(request_drain_signal.is_set())
        publish_ready.assert_called_once_with()
        self.assertIs(server.config.app, app)
        self.assertEqual(
            server.config.values,
            {
                "access_log": False,
                "host": "127.0.0.1",
                "port": 49153,
                "timeout_graceful_shutdown": SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
            },
        )

    def test_reserved_rollover_result_requires_internal_clean_shutdown(self) -> None:
        cases = (
            (_InternalRolloverServer, True, True),
            (_ExternalShutdownServer, False, False),
            (_ExternalDuringDrainServer, False, True),
            (_ForcedRolloverServer, False, False),
            (_FailedLifespanRolloverServer, False, True),
        )
        for server_type, expected, managed_drain in cases:
            with self.subTest(server_type=server_type.__name__):
                _BaseServer.last_instance = None
                uvicorn = _fake_uvicorn_module(server_type=server_type)
                listener = Mock()
                listener.getsockname.return_value = ("127.0.0.1", 49153)
                request_drain_signal = asyncio.Event()

                def fence_admission(drain=request_drain_signal):
                    server = _BaseServer.last_instance
                    self.assertTrue(drain.is_set())
                    self.assertIsNone(server.shutdown_timeout)

                begin_drain = Mock(side_effect=fence_admission)

                with patch.dict(sys.modules, {"uvicorn": uvicorn}):
                    completed = serve_web_shell_core_child(
                        app=object(),
                        listener=listener,
                        request_drain_signal=request_drain_signal,
                        publish_ready=Mock(),
                        runtime_rollover_requested=lambda: True,
                        begin_request_drain=begin_drain,
                    )

                self.assertIs(completed, expected)
                self.assertTrue(request_drain_signal.is_set())
                self.assertEqual(begin_drain.call_count, int(managed_drain))
                self.assertEqual(
                    _BaseServer.last_instance.shutdown_timeout,
                    MANAGED_RUNTIME_REQUEST_DRAIN_TIMEOUT_SECONDS
                    if managed_drain
                    else SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
                )

    def test_failed_admission_fence_does_not_start_managed_drain(self) -> None:
        uvicorn = _fake_uvicorn_module(server_type=_InternalRolloverServer)
        listener = Mock()
        listener.getsockname.return_value = ("127.0.0.1", 49153)
        with (
            patch.dict(sys.modules, {"uvicorn": uvicorn}),
            self.assertRaisesRegex(RuntimeError, "fence unavailable"),
        ):
            serve_web_shell_core_child(
                app=object(),
                listener=listener,
                request_drain_signal=asyncio.Event(),
                publish_ready=Mock(),
                runtime_rollover_requested=lambda: True,
                begin_request_drain=Mock(side_effect=RuntimeError("fence unavailable")),
            )
        self.assertIsNone(_BaseServer.last_instance.shutdown_timeout)

    def test_parent_loss_drains_without_signal_or_planned_rollover(self) -> None:
        for when in ("before_tick", "during_drain"):
            with self.subTest(when=when):
                lost = threading.Event()
                if when == "before_tick":
                    lost.set()
                uvicorn = _fake_uvicorn_module(server_type=_InternalRolloverServer)
                listener = Mock()
                listener.getsockname.return_value = ("127.0.0.1", 49153)
                drain = asyncio.Event()
                begin = Mock(side_effect=lost.set)
                with patch.dict(sys.modules, {"uvicorn": uvicorn}):
                    completed = serve_web_shell_core_child(
                        app=object(),
                        listener=listener,
                        request_drain_signal=drain,
                        publish_ready=Mock(),
                        runtime_rollover_requested=lambda: True,
                        parent_shutdown_requested=lost.is_set,
                        begin_request_drain=begin,
                    )
                server = _BaseServer.last_instance
                self.assertFalse(completed)
                self.assertTrue(drain.is_set())
                self.assertTrue(server.should_exit)
                self.assertFalse(server.force_exit)
                self.assertIsNone(server.exit_signal)
                self.assertEqual(begin.call_count, int(when == "during_drain"))

    def test_rejects_server_that_never_started_without_publishing_ready(self) -> None:
        uvicorn = _fake_uvicorn_module(server_type=_NotStartedServer)
        listener = Mock()
        listener.getsockname.return_value = ("127.0.0.1", 49153)
        publish_ready = Mock()

        with (
            patch.dict(sys.modules, {"uvicorn": uvicorn}),
            self.assertRaisesRegex(WebShellCoreChildError, "listener did not start"),
        ):
            serve_web_shell_core_child(
                app=object(),
                listener=listener,
                request_drain_signal=asyncio.Event(),
                publish_ready=publish_ready,
            )

        publish_ready.assert_not_called()

    def test_reports_missing_server_dependency_without_starting(self) -> None:
        publish_ready = Mock()

        with (
            patch.dict(sys.modules, {"uvicorn": None}),
            self.assertRaisesRegex(WebShellCoreChildError, "dependencies are unavailable"),
        ):
            serve_web_shell_core_child(
                app=object(),
                listener=Mock(),
                request_drain_signal=asyncio.Event(),
                publish_ready=publish_ready,
            )

        publish_ready.assert_not_called()


class _Config:
    def __init__(self, app: object, **values: object) -> None:
        self.app = app
        self.values = values
        self.timeout_graceful_shutdown = values["timeout_graceful_shutdown"]


class _BaseServer:
    last_instance: _BaseServer | None = None

    def __init__(self, *, config: _Config) -> None:
        _BaseServer.last_instance = self
        self.config = config
        self.started = False
        self.sockets: list[object] = []
        self.exit_signal: int | None = None
        self.should_exit = False
        self.force_exit = False
        self.shutdown_timeout = None
        self.lifespan = SimpleNamespace(
            error_occurred=False,
            startup_failed=False,
            shutdown_failed=False,
        )

    async def startup(self, sockets: list[object] | None = None) -> None:
        self.started = True
        self.sockets = [] if sockets is None else sockets

    def handle_exit(self, sig: int, _frame: object) -> None:
        self.exit_signal = sig
        if self.should_exit:
            self.force_exit = True
        else:
            self.should_exit = True

    async def on_tick(self, _counter: int) -> bool:
        return True

    async def shutdown(self, sockets: list[object] | None = None) -> None:
        del sockets
        self.shutdown_timeout = self.config.timeout_graceful_shutdown


class _StartedServer(_BaseServer):
    def run(self, *, sockets: list[object]) -> None:
        async def serve() -> None:
            await self.startup(sockets=sockets)
            self.handle_exit(signal.SIGTERM, None)
            await self.shutdown(sockets=sockets)

        asyncio.run(serve())


class _InternalRolloverServer(_BaseServer):
    def run(self, *, sockets: list[object]) -> None:
        async def serve() -> None:
            await self.startup(sockets=sockets)
            await self.on_tick(0)
            await self.shutdown(sockets=sockets)

        asyncio.run(serve())


class _ExternalShutdownServer(_StartedServer):
    pass


class _ExternalDuringDrainServer(_InternalRolloverServer):
    async def shutdown(self, sockets: list[object] | None = None) -> None:
        await super().shutdown(sockets=sockets)
        self.handle_exit(signal.SIGTERM, None)


class _ForcedRolloverServer(_BaseServer):
    def run(self, *, sockets: list[object]) -> None:
        async def serve() -> None:
            await self.startup(sockets=sockets)
            await self.on_tick(0)
            self.handle_exit(signal.SIGTERM, None)
            await self.shutdown(sockets=sockets)

        asyncio.run(serve())


class _FailedLifespanRolloverServer(_BaseServer):
    def run(self, *, sockets: list[object]) -> None:
        async def serve() -> None:
            await self.startup(sockets=sockets)
            await self.on_tick(0)
            self.lifespan.shutdown_failed = True
            await self.shutdown(sockets=sockets)

        asyncio.run(serve())


class _NotStartedServer(_BaseServer):
    def run(self, *, sockets: list[object]) -> None:
        self.sockets = sockets


def _fake_uvicorn_module(*, server_type: type[_BaseServer]) -> ModuleType:
    module = ModuleType("uvicorn")
    module.Config = _Config
    module.Server = server_type
    return module


def _stop_process(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)


_REAL_UVICORN_ROLLOVER_CHILD = r"""
import asyncio
import json
import os
import socket
import sys
import threading

from branespace.app.runtime.web_shell.protocol import start_parent_death_watcher

from branespace.app.server.application.web_shell_core_child import (
    SupervisedRuntimeRolloverLatch,
    serve_web_shell_core_child,
)

listener = socket.socket(fileno=int(sys.argv[1]))
death = int(sys.argv[2])
if os.name == "nt":
    import msvcrt
    death = msvcrt.open_osfhandle(death, os.O_RDONLY | os.O_BINARY)
parent_loss_mode = sys.argv[3] == "parent-loss"
parent_lost = threading.Event()
start_parent_death_watcher(death, request_shutdown=parent_lost.set, thread_name="fixture-parent")
request_drain_signal = asyncio.Event()
rollover_latch = SupervisedRuntimeRolloverLatch()
state = {
    "body_sent": False,
    "lifespan_started": False,
    "lifespan_stopped": False,
    "request_results": [],
    "rollover_completed": False,
}
response_body = b'{"ok":true}'


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        startup = await receive()
        if startup["type"] != "lifespan.startup":
            raise RuntimeError("unexpected lifespan startup message")
        state["lifespan_started"] = True
        await send({"type": "lifespan.startup.complete"})
        shutdown = await receive()
        if shutdown["type"] != "lifespan.shutdown":
            raise RuntimeError("unexpected lifespan shutdown message")
        state["lifespan_stopped"] = True
        await send({"type": "lifespan.shutdown.complete"})
        return
    if scope["type"] != "http":
        raise RuntimeError("unexpected ASGI scope")
    request = await receive()
    while request.get("more_body", False):
        request = await receive()
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(response_body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": response_body})
    state["body_sent"] = True
    if not parent_loss_mode:
        state["request_results"].append(rollover_latch.request())


try:
    state["rollover_completed"] = serve_web_shell_core_child(
        app=app,
        listener=listener,
        request_drain_signal=request_drain_signal,
        publish_ready=lambda: None,
        runtime_rollover_requested=lambda: rollover_latch.armed,
        parent_shutdown_requested=parent_lost.is_set,
    )
finally:
    listener.close()
state["drain"] = request_drain_signal.is_set()
state["parent_lost"] = parent_lost.is_set()
print(json.dumps(state, sort_keys=True), flush=True)
"""


if __name__ == "__main__":
    unittest.main()
