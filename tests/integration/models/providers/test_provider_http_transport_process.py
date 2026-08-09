from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from types import ModuleType
from unittest.mock import patch

from tests.support.connections.fixtures import PLUGIN_SOURCE_ROOTS
from tests.support.http.raw_stall_server import (
    RawHTTPStallScenario,
    RawHTTPStallServer,
)

_OLLAMA_TRANSPORT_PATH = (
    PLUGIN_SOURCE_ROOTS[0] / "provider.ollama" / "branespace_ollama_http_transport.py"
)
_OPENAI_TRANSPORT_PATH = (
    PLUGIN_SOURCE_ROOTS[0] / "provider.openai" / "branespace_openai_http_transport.py"
)
_OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
_PROCESS_TIMEOUT_SECONDS = 0.6
_PROCESS_TIMEOUT_MAX_ELAPSED_SECONDS = 1.4
_SECRET_MARKER = "transport-secret-marker"
_STALL_SCENARIOS: tuple[RawHTTPStallScenario, ...] = (
    "accepted_no_headers",
    "slow_headers",
    "slow_body",
    "accepted_no_headers",
)


def _provider_source_bytecode_inventory() -> tuple[str, ...]:
    return tuple(
        sorted(
            path.relative_to(PLUGIN_SOURCE_ROOTS[0]).as_posix()
            for source_root in (_OLLAMA_TRANSPORT_PATH.parent, _OPENAI_TRANSPORT_PATH.parent)
            for path in source_root.rglob("*")
            if path.name == "__pycache__" or path.suffix == ".pyc"
        )
    )


def _load_transport_module(*, path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"transport module spec is unavailable: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ollama_request(url: str) -> urllib.request.Request:
    return urllib.request.Request(
        url,
        data=b'{"prompt":"deadline probe"}',
        headers={"Content-Type": "application/json", "X-Test-Marker": _SECRET_MARKER},
        method="POST",
    )


def _openai_request(url: str) -> urllib.request.Request:
    return urllib.request.Request(
        url,
        data=b'{"input":"deadline probe","model":"test"}',
        headers={
            "Authorization": f"Bearer {_SECRET_MARKER}",
            "Content-Type": "application/json",
        },
        method="POST",
    )


@contextmanager
def _openai_loopback_program(module: ModuleType, url: str) -> Iterator[None]:
    child_program = module._HTTP_TRANSPORT_CHILD_PROGRAM
    if child_program.count(_OPENAI_RESPONSES_URL) != 1:
        raise AssertionError("OpenAI child program URL pin changed unexpectedly")
    test_child_program = child_program.replace(_OPENAI_RESPONSES_URL, url)
    with (
        patch.object(module, "_ALLOWED_URLS", frozenset((url,))),
        patch.object(module, "_HTTP_TRANSPORT_CHILD_PROGRAM", test_child_program),
    ):
        yield


@contextmanager
def _capture_transport_processes(module: ModuleType) -> Iterator[list[subprocess.Popen[bytes]]]:
    processes: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen

    def launch(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        processes.append(process)
        return process

    with patch.object(module.subprocess, "Popen", new=launch):
        yield processes


def _open_file_descriptor_count() -> int | None:
    for directory in (Path("/dev/fd"), Path("/proc/self/fd")):
        try:
            return len(tuple(directory.iterdir()))
        except OSError:
            continue
    return None


class ProviderHTTPTransportAbsoluteDeadlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ollama = _load_transport_module(
            path=_OLLAMA_TRANSPORT_PATH,
            name="branespace_test_ollama_http_transport_process",
        )
        cls.openai = _load_transport_module(
            path=_OPENAI_TRANSPORT_PATH,
            name="branespace_test_openai_http_transport_process",
        )

    def test_ollama_transport_enforces_one_deadline_and_reaps_every_child(self) -> None:
        before_fds = _open_file_descriptor_count()
        with _capture_transport_processes(self.ollama) as processes:
            for scenario in _STALL_SCENARIOS:
                with self.subTest(scenario=scenario):
                    server = RawHTTPStallServer(scenario)
                    with server:
                        self._assert_transport_timeout(
                            runner=self.ollama.run_ollama_http_transport_process,
                            error_type=self.ollama.OllamaHttpTransportError,
                            request=_ollama_request(server.url("/api/generate")),
                            server=server,
                        )
                    server.assert_clean()

        self.assertEqual(len(processes), len(_STALL_SCENARIOS))
        self.assertEqual(
            [process.args[:4] for process in processes],
            [(sys.executable, "-I", "-B", "-c")] * len(_STALL_SCENARIOS),
        )
        self.assertTrue(all(process.poll() is not None for process in processes))
        after_fds = _open_file_descriptor_count()
        if before_fds is not None and after_fds is not None:
            self.assertLessEqual(after_fds, before_fds)

    def test_openai_transport_enforces_one_deadline_and_reaps_every_child(self) -> None:
        before_fds = _open_file_descriptor_count()
        with _capture_transport_processes(self.openai) as processes:
            for scenario in _STALL_SCENARIOS:
                with self.subTest(scenario=scenario):
                    server = RawHTTPStallServer(scenario)
                    with server:
                        url = server.url("/v1/responses")
                        with _openai_loopback_program(self.openai, url):
                            self._assert_transport_timeout(
                                runner=self.openai.run_openai_http_transport_process,
                                error_type=self.openai.OpenAIHttpTransportError,
                                request=_openai_request(url),
                                server=server,
                            )
                    server.assert_clean()

        self.assertEqual(len(processes), len(_STALL_SCENARIOS))
        self.assertEqual(
            [process.args[:4] for process in processes],
            [(sys.executable, "-I", "-B", "-c")] * len(_STALL_SCENARIOS),
        )
        self.assertTrue(all(process.poll() is not None for process in processes))
        after_fds = _open_file_descriptor_count()
        if before_fds is not None and after_fds is not None:
            self.assertLessEqual(after_fds, before_fds)

    def _assert_transport_timeout(
        self,
        *,
        runner,
        error_type: type[RuntimeError],
        request: urllib.request.Request,
        server: RawHTTPStallServer,
    ) -> None:
        started = monotonic()
        with self.assertRaises(error_type) as raised:
            runner(request, timeout=_PROCESS_TIMEOUT_SECONDS)
        elapsed = monotonic() - started

        self.assertEqual(str(raised.exception), "provider timeout")
        self.assertNotIn(_SECRET_MARKER, str(raised.exception))
        self.assertGreaterEqual(elapsed, _PROCESS_TIMEOUT_SECONDS * 0.75)
        self.assertLess(elapsed, _PROCESS_TIMEOUT_MAX_ELAPSED_SECONDS)
        self.assertTrue(server.wait_for_request(), "transport child never reached the peer")
        self.assertTrue(
            server.wait_for_peer_disconnect(),
            "timed-out transport child retained its peer socket",
        )


class _StaticOutputProcess:
    args = ("transport-child",)
    returncode = 0

    def __init__(self, output: bytes) -> None:
        self.output = output
        self.communicate_calls = 0

    def communicate(self, *, input=None, timeout=None):
        del input, timeout
        self.communicate_calls += 1
        return self.output, b""

    def poll(self) -> int:
        return 0


class _KillRaceProcess:
    args = ("transport-child",)
    returncode = 0

    def __init__(self) -> None:
        self.communicate_calls = 0
        self.poll_calls = 0
        self.kill_calls = 0

    def communicate(self, *, input=None, timeout=None):
        del input
        self.communicate_calls += 1
        if self.communicate_calls == 1:
            raise subprocess.TimeoutExpired(self.args, timeout)
        return b"", b""

    def poll(self) -> int | None:
        self.poll_calls += 1
        return None if self.poll_calls == 1 else 0

    def kill(self) -> None:
        self.kill_calls += 1
        raise ProcessLookupError


class _LateSpawnProcess:
    args = ("transport-child",)

    def __init__(self) -> None:
        self.returncode: int | None = None
        self.kill_calls = 0
        self.communicate_inputs: list[bytes | None] = []
        self.reaped = threading.Event()

    def poll(self) -> int | None:
        return self.returncode

    def kill(self) -> None:
        self.kill_calls += 1
        self.returncode = -9

    def communicate(self, *, input=None, timeout=None):
        del timeout
        self.communicate_inputs.append(input)
        self.reaped.set()
        return b"", b""

    def wait(self) -> int:
        self.reaped.set()
        return -9


class ProviderHTTPTransportParentValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ollama = _load_transport_module(
            path=_OLLAMA_TRANSPORT_PATH,
            name="branespace_test_ollama_http_transport_validation",
        )
        cls.openai = _load_transport_module(
            path=_OPENAI_TRANSPORT_PATH,
            name="branespace_test_openai_http_transport_validation",
        )

    def test_malformed_and_oversized_child_frames_are_sanitized(self) -> None:
        for module, runner, error_type, request in self._transport_cases():
            frame_header = module._HTTP_TRANSPORT_FRAME_HEADER
            malformed_outputs = (
                b"",
                frame_header.pack(module._HTTP_TRANSPORT_SUCCESS, 2) + b"x",
                frame_header.pack(b"?", 0),
            )
            for output in malformed_outputs:
                with self.subTest(module=module.__name__, output=output[:16]):
                    process = _StaticOutputProcess(output)
                    with (
                        patch.object(module.subprocess, "Popen", return_value=process),
                        self.assertRaises(error_type) as raised,
                    ):
                        runner(request, timeout=1)
                    self.assertEqual(str(raised.exception), "provider network failure")
                    self.assertNotIn(_SECRET_MARKER, str(raised.exception))
                    self.assertEqual(process.communicate_calls, 1)

            oversized_body = b"12345"
            oversized_output = (
                frame_header.pack(
                    module._HTTP_TRANSPORT_SUCCESS,
                    len(oversized_body),
                )
                + oversized_body
            )
            process = _StaticOutputProcess(oversized_output)
            with (
                patch.object(module, "HTTP_MAX_RESPONSE_BYTES", 4),
                patch.object(module.subprocess, "Popen", return_value=process),
                self.assertRaises(error_type) as raised,
            ):
                runner(request, timeout=1)
            self.assertEqual(str(raised.exception), "provider network failure")

    def test_spawn_failures_are_sanitized_and_do_not_leak_pipe_descriptors(self) -> None:
        for module, runner, error_type, request in self._transport_cases():
            with self.subTest(module=module.__name__):
                before_fds = _open_file_descriptor_count()
                with (
                    patch.object(
                        module.subprocess,
                        "Popen",
                        side_effect=OSError(f"spawn failed: {_SECRET_MARKER}"),
                    ),
                    self.assertRaises(error_type) as raised,
                ):
                    runner(request, timeout=1)
                self.assertEqual(str(raised.exception), "provider network failure")
                self.assertNotIn(_SECRET_MARKER, str(raised.exception))
                after_fds = _open_file_descriptor_count()
                if before_fds is not None and after_fds is not None:
                    self.assertLessEqual(after_fds, before_fds)

    def test_stalled_spawn_times_out_without_request_and_late_child_is_reaped(self) -> None:
        for module, runner, error_type, request in self._transport_cases():
            with self.subTest(module=module.__name__):
                entered = threading.Event()
                release = threading.Event()
                captured_read_fds: list[int] = []
                process = _LateSpawnProcess()

                def stalled_spawn(
                    custody_read_fd: int,
                    captured: list[int] = captured_read_fds,
                    entered_event: threading.Event = entered,
                    release_event: threading.Event = release,
                    late_process: _LateSpawnProcess = process,
                ) -> _LateSpawnProcess:
                    captured.append(custody_read_fd)
                    entered_event.set()
                    release_event.wait(timeout=2)
                    return late_process

                try:
                    started = monotonic()
                    with (
                        patch.object(module, "_spawn_transport_process", side_effect=stalled_spawn),
                        self.assertRaises(error_type) as raised,
                    ):
                        runner(request, timeout=0.05)
                    elapsed = monotonic() - started

                    self.assertEqual(str(raised.exception), "provider timeout")
                    self.assertNotIn(_SECRET_MARKER, str(raised.exception))
                    self.assertTrue(entered.is_set())
                    self.assertLess(elapsed, 0.5)
                    self.assertEqual(process.communicate_inputs, [])
                    release.set()
                    self.assertTrue(process.reaped.wait(1.0))
                    self.assertEqual(process.kill_calls, 1)
                    self.assertEqual(process.communicate_inputs, [None])
                    self.assertEqual(len(captured_read_fds), 1)
                    with self.assertRaises(OSError):
                        os.fstat(captured_read_fds[0])
                finally:
                    release.set()

    def test_post_thread_start_interruption_abandons_before_transport_spawn(self) -> None:
        exact_start = threading.Thread.start
        for module, runner, _, request in self._transport_cases():
            with self.subTest(module=module.__name__):
                before_fds = _open_file_descriptor_count()
                spawn_called = threading.Event()

                def start_then_interrupt(thread: threading.Thread) -> None:
                    exact_start(thread)
                    raise KeyboardInterrupt("injected post-start interruption")

                with (
                    patch.object(
                        module.threading.Thread,
                        "start",
                        autospec=True,
                        side_effect=start_then_interrupt,
                    ),
                    patch.object(
                        module,
                        "_spawn_transport_process",
                        side_effect=lambda _, called=spawn_called: called.set(),
                    ),
                    self.assertRaisesRegex(KeyboardInterrupt, "post-start interruption"),
                ):
                    runner(request, timeout=1)

                self.assertFalse(spawn_called.wait(0.1))
                after_fds = _open_file_descriptor_count()
                if before_fds is not None and after_fds is not None:
                    self.assertLessEqual(after_fds, before_fds)

    def test_timeout_kill_race_is_sanitized_and_cleanup_is_idempotent(self) -> None:
        for module, runner, error_type, request in self._transport_cases():
            with self.subTest(module=module.__name__):
                process = _KillRaceProcess()
                with (
                    patch.object(module.subprocess, "Popen", return_value=process),
                    self.assertRaises(error_type) as raised,
                ):
                    runner(request, timeout=1)
                self.assertEqual(str(raised.exception), "provider timeout")
                self.assertEqual(process.communicate_calls, 2)
                self.assertEqual(process.kill_calls, 1)
                self.assertGreaterEqual(process.poll_calls, 2)

    def _transport_cases(self):
        return (
            (
                self.ollama,
                self.ollama.run_ollama_http_transport_process,
                self.ollama.OllamaHttpTransportError,
                _ollama_request("http://127.0.0.1:11434/api/generate"),
            ),
            (
                self.openai,
                self.openai.run_openai_http_transport_process,
                self.openai.OpenAIHttpTransportError,
                _openai_request(_OPENAI_RESPONSES_URL),
            ),
        )


_HARD_CRASH_PARENT_PROGRAM = r"""
import importlib.util
import pathlib
import subprocess
import sys
import urllib.request

transport_path, kind, url, pid_path = sys.argv[1:]
spec = importlib.util.spec_from_file_location("hard_crash_transport", transport_path)
if spec is None or spec.loader is None:
    raise SystemExit(2)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

if kind == "openai":
    original_url = "https://api.openai.com/v1/responses"
    module._ALLOWED_URLS = frozenset((url,))
    module._HTTP_TRANSPORT_CHILD_PROGRAM = (
        module._HTTP_TRANSPORT_CHILD_PROGRAM.replace(original_url, url)
    )
    request = urllib.request.Request(
        url,
        data=b'{"input":"hard crash"}',
        headers={"Authorization": "Bearer hard-crash-secret"},
        method="POST",
    )
    runner = module.run_openai_http_transport_process
else:
    request = urllib.request.Request(url, data=b"{}", method="POST")
    runner = module.run_ollama_http_transport_process

real_popen = subprocess.Popen
def launch(*args, **kwargs):
    process = real_popen(*args, **kwargs)
    pathlib.Path(pid_path).write_text(str(process.pid), encoding="ascii")
    return process
module.subprocess.Popen = launch
runner(request, timeout=30)
"""


class ProviderHTTPTransportParentDeathTests(unittest.TestCase):
    def test_transport_children_exit_when_their_parent_is_killed(self) -> None:
        initial_bytecode_inventory = _provider_source_bytecode_inventory()

        def assert_source_bytecode_inventory_unchanged() -> None:
            self.assertEqual(
                _provider_source_bytecode_inventory(),
                initial_bytecode_inventory,
            )

        self.addCleanup(assert_source_bytecode_inventory_unchanged)
        cases = (
            ("ollama", _OLLAMA_TRANSPORT_PATH, "/api/generate"),
            ("openai", _OPENAI_TRANSPORT_PATH, "/v1/responses"),
        )
        for kind, transport_path, request_path in cases:
            with self.subTest(kind=kind):
                server = RawHTTPStallServer("accepted_no_headers")
                with server, tempfile.TemporaryDirectory() as tmpdir:
                    url = server.url(request_path)
                    pid_path = Path(tmpdir) / "transport-child.pid"
                    parent_command = (
                        sys.executable,
                        "-I",
                        "-B",
                        "-c",
                        _HARD_CRASH_PARENT_PROGRAM,
                        str(transport_path),
                        kind,
                        url,
                        str(pid_path),
                    )
                    self.assertEqual(
                        parent_command[:4],
                        (sys.executable, "-I", "-B", "-c"),
                    )
                    with subprocess.Popen(
                        parent_command,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                        close_fds=True,
                    ) as parent:
                        transport_pid: int | None = None
                        try:
                            transport_pid = self._wait_for_transport_pid(parent, pid_path)
                            self.assertTrue(
                                server.wait_for_request(3.0),
                                "transport child never reached the hard-crash peer",
                            )
                            parent.kill()
                            parent.wait(timeout=2.0)
                            self.assertTrue(
                                server.wait_for_peer_disconnect(3.0),
                                "transport child survived loss of parent custody",
                            )
                            self.assertTrue(
                                _wait_for_pid_to_exit(transport_pid, timeout_seconds=3.0),
                                "transport child remained alive after parent death",
                            )
                        finally:
                            if parent.poll() is None:
                                parent.kill()
                                parent.wait(timeout=2.0)
                            if transport_pid is not None and _pid_exists(transport_pid):
                                os.kill(transport_pid, 9)
                server.assert_clean()

    def _wait_for_transport_pid(self, parent: subprocess.Popen[bytes], path: Path) -> int:
        deadline = monotonic() + 3.0
        while monotonic() < deadline:
            try:
                return int(path.read_text(encoding="ascii"))
            except FileNotFoundError:
                pass
            if parent.poll() is not None:
                stderr = parent.stderr.read().decode("utf-8", errors="replace")
                self.fail(f"hard-crash parent exited before transport spawn: {stderr}")
            sleep(0.02)
        self.fail("hard-crash parent did not publish the transport child pid")


def _pid_exists(process_id: int) -> bool:
    try:
        os.kill(process_id, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_for_pid_to_exit(process_id: int, *, timeout_seconds: float) -> bool:
    deadline = monotonic() + timeout_seconds
    while monotonic() < deadline:
        if not _pid_exists(process_id):
            return True
        sleep(0.02)
    return not _pid_exists(process_id)


if __name__ == "__main__":
    unittest.main()
