from __future__ import annotations

import asyncio
import json
import multiprocessing
import os
import signal
import socket
import tempfile
import threading
import time
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from branespace.app.server.application.main import (
    SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
    _run_uvicorn,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionCorpusRevisionProjection,
)
from tests.support.http.fakes import StaticStatusService

_CORPUS_REVISION_PATH = "/api/v1/agent-sessions/corpus-revision"


class CorpusRevisionServerShutdownTests(unittest.TestCase):
    def test_sigint_drains_outstanding_long_poll_without_timeout_or_trace(self) -> None:
        context = multiprocessing.get_context("spawn")
        port = _reserve_loopback_port()
        outcomes: list[tuple[int, str | None, object]] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            entered_path = root / "corpus-revision-entered"
            log_path = root / "server.log"
            process = context.Process(
                target=_serve_corpus_revision_fixture,
                args=(port, entered_path, log_path),
            )
            process.start()
            request_thread: threading.Thread | None = None
            try:
                _wait_for_http_ready(port=port, process=process)

                def issue_long_poll() -> None:
                    request = urllib.request.Request(
                        (
                            f"http://127.0.0.1:{port}{_CORPUS_REVISION_PATH}"
                            "?after_revision=0&wait_ms=15000"
                        ),
                        headers={"Authorization": "Bearer local-secret"},
                    )
                    with urllib.request.urlopen(request, timeout=5.0) as response:
                        outcomes.append(
                            (
                                response.status,
                                response.headers.get("Cache-Control"),
                                json.loads(response.read().decode("utf-8")),
                            )
                        )

                request_thread = threading.Thread(
                    target=issue_long_poll,
                    name="test-corpus-revision-long-poll",
                    daemon=True,
                )
                request_thread.start()
                _wait_for_path(path=entered_path, process=process)

                signal_started = time.monotonic()
                os.kill(process.pid, signal.SIGINT)
                process.join(timeout=3.0)
                signal_elapsed = time.monotonic() - signal_started
                request_thread.join(timeout=1.0)
                log = log_path.read_text(encoding="utf-8")

                self.assertFalse(process.is_alive(), log)
                self.assertEqual(process.exitcode, 0, log)
                self.assertFalse(request_thread.is_alive(), log)
                self.assertTrue(entered_path.with_suffix(".closed").exists(), log)
                self.assertEqual(
                    outcomes,
                    [(200, "no-store", {"revision": 0, "changed": False, "feedback_only": False})],
                )
                self.assertLess(
                    signal_elapsed,
                    SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
                    log,
                )
                self.assertNotIn("timeout graceful shutdown exceeded", log)
                self.assertNotIn("Exception in ASGI application", log)
                self.assertNotIn("CancelledError", log)
            finally:
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=1.0)
                if process.is_alive():
                    process.kill()
                    process.join(timeout=1.0)
                if request_thread is not None:
                    request_thread.join(timeout=1.0)


def _serve_corpus_revision_fixture(
    port: int,
    entered_path: Path,
    log_path: Path,
) -> None:
    import uvicorn

    request_drain_signal = asyncio.Event()
    app = create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
                )
            ),
            request_drain_signal=request_drain_signal,
            local_http_command_authority_verifier=_Verifier(),
            agent_session_endpoint=_CorpusRevisionEndpoint(entered_path),
        )
    )
    with (
        log_path.open("w", encoding="utf-8") as log,
        redirect_stdout(log),
        redirect_stderr(log),
    ):
        _run_uvicorn(
            app=app,
            uvicorn=uvicorn,
            host="127.0.0.1",
            port=port,
            request_drain_signal=request_drain_signal,
            timeout_graceful_shutdown=SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
        )


class _CorpusRevisionEndpoint:
    def __init__(self, entered_path: Path) -> None:
        self._entered_path = entered_path

    def open_corpus_revision_wait(self):
        return self

    def changed(self) -> bool:
        return True

    def close(self) -> None:
        self._entered_path.with_suffix(".closed").touch()

    def corpus_revision(self) -> AgentSessionCorpusRevisionProjection:
        self._entered_path.touch()
        return AgentSessionCorpusRevisionProjection(revision=0)


class _Verifier:
    @property
    def authority_scope(self) -> str:
        return "test:agent-sessions"

    def verify(self, *, authorization_header: str | None) -> LocalHttpCommandAuthorityDecision:
        return LocalHttpCommandAuthorityDecision(
            allowed=authorization_header == "Bearer local-secret",
            reason="allowed",
            authority_scope=self.authority_scope,
        )

    def idempotency_key_collides_with_authority(self, *, idempotency_key: str) -> bool:
        return False


def _reserve_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as candidate:
        candidate.bind(("127.0.0.1", 0))
        return int(candidate.getsockname()[1])


def _wait_for_http_ready(*, port: int, process: multiprocessing.Process) -> None:
    # Allow cold imports in the spawned server before timing SIGINT separately.
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        if not process.is_alive():
            raise AssertionError(f"server exited before readiness: {process.exitcode}")
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/v1/status",
                timeout=0.2,
            ) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.02)
    raise AssertionError("server did not become ready")


def _wait_for_path(*, path: Path, process: multiprocessing.Process) -> None:
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if path.exists():
            return
        if not process.is_alive():
            raise AssertionError(f"server exited before long poll: {process.exitcode}")
        time.sleep(0.01)
    raise AssertionError("long poll did not enter corpus revision read")


if __name__ == "__main__":
    unittest.main()
