from __future__ import annotations

import gc
import io
import os
import signal
import subprocess
import sys
import time
import unittest
import warnings
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools.web_shell_browser_support import runtime, transport
from tools.web_shell_browser_support import web_shell_browser as browser


class _NoPollProcess:
    def __init__(self, *, pid: int = 912_345) -> None:
        self.pid = pid
        self.returncode: int | None = None

    def poll(self) -> int | None:
        raise AssertionError("retained Safari leader must not be polled")

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        raise AssertionError("retained Safari leader must be reaped exactly once")


class SafariProcessCustodyTests(unittest.TestCase):
    def test_cleanup_never_signals_a_coordinate_after_exact_reap(self) -> None:
        process = _NoPollProcess()
        process.returncode = 0
        with (
            patch.object(runtime.os, "killpg") as killpg,
            patch.object(runtime._custody, "observe_leader") as observe,
            self.assertRaisesRegex(browser.WebShellBrowserError, "custody was lost"),
        ):
            runtime.terminate_process_group(process, grace_seconds=0.1)  # type: ignore[arg-type]

        killpg.assert_not_called()
        observe.assert_not_called()

    def test_term_and_kill_precede_the_single_coordinate_release(self) -> None:
        process = _NoPollProcess()
        leader = runtime._custody.RetainedLeader(-signal.SIGKILL)
        coordinate_recycled = False
        events: list[object] = []

        def signal_group(process_group: int, signal_number: int) -> None:
            self.assertFalse(coordinate_recycled)
            self.assertEqual(process_group, process.pid)
            events.append(signal_number)

        def complete(*_args: object, **_kwargs: object) -> tuple[int, bool]:
            nonlocal coordinate_recycled
            events.append("reap")
            coordinate_recycled = True
            process.returncode = leader.returncode
            return leader.returncode, False

        with (
            patch.object(runtime, "_observe_retained_process", return_value=None),
            patch.object(
                runtime,
                "_wait_for_retained_process",
                side_effect=(None, leader),
            ),
            patch.object(runtime.os, "killpg", side_effect=signal_group),
            patch.object(runtime._custody, "complete_process", side_effect=complete),
        ):
            runtime.terminate_process_group(process, grace_seconds=0.1)  # type: ignore[arg-type]

        self.assertEqual(events, [signal.SIGTERM, signal.SIGKILL, "reap"])
        self.assertTrue(coordinate_recycled)

    def test_browser_liveness_observation_does_not_poll_or_release_leader(self) -> None:
        process = _NoPollProcess()
        leader = runtime._custody.RetainedLeader(2)
        workspace = runtime.create_private_workspace("branespace-browser-retained-test-")
        client = Mock()
        coordinates = Mock()

        def complete(*_args: object, **_kwargs: object) -> tuple[int, bool]:
            process.returncode = leader.returncode
            return leader.returncode, False

        driver = browser.SafariWebDriver(
            process=process,  # type: ignore[arg-type]
            workspace=workspace,
            client=client,
            coordinates=coordinates,
            cleanup_grace_seconds=0.1,
            coordinate_timeout_seconds=0.1,
        )
        with (
            patch.object(runtime._custody, "observe_leader", return_value=leader) as observe,
            patch.object(runtime._custody, "complete_process", side_effect=complete),
            patch.object(browser, "capture_safari_runtime_coordinates", return_value=coordinates),
            patch.object(runtime.os, "killpg") as killpg,
            self.assertRaisesRegex(browser.WebShellBrowserError, "exited"),
        ):
            _ = driver.client
        with (
            patch.object(runtime._custody, "observe_leader", return_value=leader),
            patch.object(runtime._custody, "complete_process", side_effect=complete),
            patch.object(browser, "capture_safari_runtime_coordinates", return_value=coordinates),
            patch.object(runtime.os, "killpg") as cleanup_signal,
        ):
            driver.close()

        self.assertGreaterEqual(observe.call_count, 1)
        killpg.assert_not_called()
        cleanup_signal.assert_not_called()
        self.assertEqual(process.returncode, 2)
        self.assertFalse(workspace.exists())

    def test_real_descendant_group_is_settled_without_resource_warning(self) -> None:
        child_source = (
            "import signal,sys,time; from pathlib import Path; "
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "Path(sys.argv[1]).write_text('ready'); time.sleep(60)"
        )
        parent_source = (
            "import subprocess,sys,time; "
            "subprocess.Popen((sys.executable,'-I','-S','-B','-c',sys.argv[2],sys.argv[1]), "
            "close_fds=True); time.sleep(60)"
        )
        workspace = runtime.create_private_workspace("branespace-browser-group-test-")
        marker = workspace / "child-ready"
        process: subprocess.Popen[bytes] | None = None
        gc.collect()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            try:
                process = subprocess.Popen(
                    (
                        sys.executable,
                        "-I",
                        "-S",
                        "-B",
                        "-c",
                        parent_source,
                        str(marker),
                        child_source,
                    ),
                    cwd=workspace,
                    env=runtime.closed_environment(workspace),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    start_new_session=True,
                    umask=0o077,
                )
                deadline = time.monotonic() + 3
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(marker.exists(), "real descendant did not become ready")
                process_group_id = process.pid
                runtime.terminate_process_group(process, grace_seconds=0.2)
                self.assertEqual(process.returncode, -signal.SIGTERM)
                self.assertFalse(_process_group_exists(process_group_id))
            finally:
                if process is not None and process.returncode is None:
                    with suppress(OSError):
                        os.killpg(process.pid, signal.SIGKILL)
                    with suppress(OSError, subprocess.TimeoutExpired):
                        process.wait(timeout=2)
                with suppress(BaseException):
                    runtime.remove_private_workspace(workspace)
            process = None
            gc.collect()

        resource_warnings = [item for item in caught if issubclass(item.category, ResourceWarning)]
        self.assertEqual(resource_warnings, [])


class HttpParentMonitorTests(unittest.TestCase):
    def test_worker_returns_success_only_after_parent_monitor_stops(self) -> None:
        request = transport._canonical_json(
            {"body_base64": None, "method": "GET", "path": "/status"}
        )
        for monitor_alive, expected in ((False, 0), (True, 2)):
            with self.subTest(monitor_alive=monitor_alive):
                monitor = _MonitorThread(alive=monitor_alive)
                output = io.BytesIO()
                deadline = time.monotonic() + 1

                def create_monitor(
                    *_args: object,
                    _monitor: _MonitorThread = monitor,
                    **kwargs: object,
                ) -> _MonitorThread:
                    thread_args = kwargs.get("args")
                    self.assertIsInstance(thread_args, tuple)
                    _monitor.stop = thread_args[1]
                    return _monitor

                with (
                    patch.object(transport.threading, "Thread", side_effect=create_monitor),
                    patch.object(transport.os, "getppid", return_value=1234),
                    patch.object(transport.os, "getpgrp", return_value=5678),
                    patch.object(transport.os, "getpid", return_value=5678),
                    patch.object(
                        transport.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(request))
                    ),
                    patch.object(transport.sys, "stdout", SimpleNamespace(buffer=output)),
                    patch.object(
                        transport,
                        "_urllib_exchange",
                        return_value=transport._HttpExchange(200, "application/json", b"{}"),
                    ),
                ):
                    observed = transport.run_http_worker(
                        "1234",
                        "4444",
                        repr(deadline),
                        "1024",
                    )

                self.assertEqual(observed, expected)
                self.assertTrue(monitor.started)
                self.assertEqual(monitor.join_calls, 1)
                self.assertIsNotNone(monitor.stop)
                self.assertTrue(monitor.stop.is_set())


class _MonitorThread:
    def __init__(self, *, alive: bool) -> None:
        self.alive = alive
        self.started = False
        self.join_calls = 0
        self.stop = None

    def start(self) -> None:
        self.started = True

    def join(self, timeout: float | None = None) -> None:
        del timeout
        self.join_calls += 1

    def is_alive(self) -> bool:
        return self.alive


def _process_group_exists(process_group_id: int) -> bool:
    try:
        os.killpg(process_group_id, 0)
    except ProcessLookupError:
        return False
    return True


if __name__ == "__main__":
    unittest.main()
