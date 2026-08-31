from __future__ import annotations

import asyncio
import signal
import sys
import unittest
from types import ModuleType
from unittest.mock import Mock, patch

from branespace.app.server.application.main import (
    SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
)
from branespace.app.server.application.web_shell_core_child import (
    WebShellCoreChildError,
    serve_web_shell_core_child,
)


class WebShellCoreChildServerTests(unittest.TestCase):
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


class _BaseServer:
    last_instance: _BaseServer | None = None

    def __init__(self, *, config: _Config) -> None:
        _BaseServer.last_instance = self
        self.config = config
        self.started = False
        self.sockets: list[object] = []
        self.exit_signal: int | None = None

    async def startup(self, sockets: list[object] | None = None) -> None:
        self.started = True
        self.sockets = [] if sockets is None else sockets

    def handle_exit(self, sig: int, _frame: object) -> None:
        self.exit_signal = sig


class _StartedServer(_BaseServer):
    def run(self, *, sockets: list[object]) -> None:
        asyncio.run(self.startup(sockets=sockets))
        self.handle_exit(signal.SIGTERM, None)


class _NotStartedServer(_BaseServer):
    def run(self, *, sockets: list[object]) -> None:
        self.sockets = sockets


def _fake_uvicorn_module(*, server_type: type[_BaseServer]) -> ModuleType:
    module = ModuleType("uvicorn")
    module.Config = _Config
    module.Server = server_type
    return module


if __name__ == "__main__":
    unittest.main()
