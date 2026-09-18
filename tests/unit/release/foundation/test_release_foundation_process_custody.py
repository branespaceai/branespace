from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from tools.release_foundation import _process_custody as process_custody
from tools.release_foundation import process as foundation_process
from tools.release_foundation.errors import ReleaseValidationError
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class RetainedLeaderOrderingTests(unittest.TestCase):
    def test_clean_completion_reaps_only_after_the_group_fence_and_inventory(self) -> None:
        process = SimpleNamespace(pid=911_001, returncode=None)
        leader = process_custody.RetainedLeader(0)
        events: list[tuple[str, int]] = []

        def signal_group(process_group: int, signal_number: int) -> None:
            self.assertIsNone(process.returncode)
            events.append(("signal", signal_number))
            self.assertEqual(process_group, process.pid)

        def reap(pid: int, options: int) -> tuple[int, int]:
            self.assertIsNone(process.returncode)
            events.append(("reap", options))
            return pid, 0

        members = (_member(process.pid),)
        with (
            patch.object(process_custody.os, "killpg", side_effect=signal_group) as killpg,
            patch.object(
                process_custody,
                "_retained_process_group_members",
                return_value=members,
            ) as inventory,
            patch.object(process_custody.os, "waitpid", side_effect=reap),
        ):
            observed = process_custody.complete_process(
                process,
                leader=leader,
                label="clean retained leader",
            )

        self.assertEqual(observed, (0, False))
        self.assertEqual(process.returncode, 0)
        self.assertEqual(events, [("signal", signal.SIGSTOP), ("reap", 0)])
        killpg.assert_called_once_with(process.pid, signal.SIGSTOP)
        inventory.assert_called_once_with(process.pid, label="clean retained leader")

    def test_descendant_cleanup_cannot_signal_a_coordinate_after_exact_reap(self) -> None:
        process = SimpleNamespace(pid=911_002, returncode=None)
        leader = process_custody.RetainedLeader(0)
        coordinate_recycled = False
        events: list[tuple[str, int]] = []

        def signal_group(process_group: int, signal_number: int) -> None:
            self.assertFalse(coordinate_recycled, "signal targeted a post-reap coordinate")
            self.assertIsNone(process.returncode)
            self.assertEqual(process_group, process.pid)
            events.append(("signal", signal_number))

        def reap(pid: int, options: int) -> tuple[int, int]:
            nonlocal coordinate_recycled
            self.assertEqual(pid, process.pid)
            self.assertEqual(options, 0)
            events.append(("reap", options))
            coordinate_recycled = True
            return pid, 0

        terminal = SimpleNamespace(
            si_pid=process.pid,
            si_code=os.CLD_EXITED,
            si_status=0,
        )
        with (
            patch.object(process_custody.os, "waitid", return_value=terminal),
            patch.object(process_custody.os, "killpg", side_effect=signal_group) as killpg,
            patch.object(
                process_custody,
                "_retained_process_group_members",
                side_effect=(
                    (_member(process.pid), _member(process.pid + 1, state="S")),
                    (_member(process.pid), _member(process.pid + 1, state="T")),
                    (_member(process.pid),),
                ),
            ),
            patch.object(process_custody.os, "waitpid", side_effect=reap),
        ):
            observed = process_custody.complete_process(
                process,
                leader=leader,
                label="descendant retained leader",
            )

        self.assertEqual(observed, (0, True))
        self.assertEqual(process.returncode, 0)
        self.assertEqual(
            killpg.call_args_list,
            [
                call(process.pid, signal.SIGSTOP),
                call(process.pid, signal.SIGSTOP),
                call(process.pid, signal.SIGKILL),
            ],
        )
        self.assertEqual(events[-1], ("reap", 0))

    def test_terminal_esrch_requires_exact_zombie_only_inventory_before_reap(self) -> None:
        process = SimpleNamespace(pid=911_003, returncode=None)
        terminal = SimpleNamespace(
            si_pid=process.pid,
            si_code=os.CLD_EXITED,
            si_status=0,
        )
        with (
            patch.object(process_custody.os, "waitid", return_value=terminal),
            patch.object(
                process_custody.os,
                "killpg",
                side_effect=ProcessLookupError("synthetic absent group"),
            ),
            patch.object(
                process_custody,
                "_retained_process_group_members",
                return_value=(_member(process.pid), _member(process.pid + 1, state="S")),
            ),
            patch.object(process_custody.os, "waitpid", return_value=(process.pid, 0)),
            self.assertRaisesRegex(ReleaseValidationError, "custody was lost"),
        ):
            process_custody.abort_process(process, label="terminal ESRCH")
        self.assertEqual(process.returncode, 0)

    def test_terminal_inventory_failure_still_reaps_before_failing_closed(self) -> None:
        process = SimpleNamespace(pid=911_004, returncode=None)
        terminal = SimpleNamespace(
            si_pid=process.pid,
            si_code=os.CLD_EXITED,
            si_status=0,
        )
        coordinate_recycled = False

        def signal_group(_process_group: int, _signal_number: int) -> None:
            self.assertFalse(coordinate_recycled, "signal targeted a post-reap coordinate")
            raise PermissionError("synthetic denied group")

        def reap(pid: int, options: int) -> tuple[int, int]:
            nonlocal coordinate_recycled
            self.assertEqual((pid, options), (process.pid, 0))
            coordinate_recycled = True
            return pid, 0

        with (
            patch.object(process_custody.os, "waitid", return_value=terminal),
            patch.object(process_custody.os, "killpg", side_effect=signal_group) as killpg,
            patch.object(
                process_custody,
                "_retained_process_group_members",
                side_effect=ReleaseValidationError("synthetic inspection failed"),
            ),
            patch.object(process_custody.os, "waitpid", side_effect=reap) as waitpid,
            self.assertRaisesRegex(ReleaseValidationError, "synthetic inspection failed"),
        ):
            process_custody.abort_process(process, label="terminal inventory failure")
        self.assertTrue(coordinate_recycled)
        self.assertEqual(process.returncode, 0)
        killpg.assert_called_once_with(process.pid, signal.SIGKILL)
        waitpid.assert_called_once_with(process.pid, 0)

    def test_missing_waitid_support_rejects_before_popen(self) -> None:
        popen = Mock()
        duplicated: list[int] = []
        duplicate = os.dup

        def track_duplicate(descriptor: int) -> int:
            value = duplicate(descriptor)
            duplicated.append(value)
            return value

        with (
            patch.object(foundation_process.os, "waitid", None),
            patch.object(foundation_process.os, "dup", side_effect=track_duplicate),
            patch.object(foundation_process.subprocess, "Popen", popen),
            self.assertRaisesRegex(ReleaseValidationError, "custody is unavailable"),
        ):
            foundation_process.run_captured_process_bytes(
                (sys.executable, "-c", "pass"),
                cwd=PROJECT_ROOT,
                environment={},
                timeout_seconds=1,
                label="unsupported retained leader",
                input_bytes=b"private input",
            )
        popen.assert_not_called()
        self.assertEqual(len(duplicated), 1)
        with self.assertRaises(OSError):
            os.fstat(duplicated[0])

    def test_late_popen_reports_unknown_even_when_background_abort_fails(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        aborted = threading.Event()
        process = SimpleNamespace(pid=911_008, returncode=None)

        def late_popen(*_args: object, **_kwargs: object) -> object:
            entered.set()
            release.wait(timeout=1)
            return process

        def failed_abort(*_args: object, **_kwargs: object) -> None:
            aborted.set()
            raise ReleaseValidationError("synthetic background cleanup failure")

        with (
            patch.object(foundation_process, "_require_retained_process_support"),
            patch.object(foundation_process.subprocess, "Popen", side_effect=late_popen) as popen,
            patch.object(
                foundation_process,
                "_abort_retained_process",
                side_effect=failed_abort,
            ) as abort,
        ):
            with self.assertRaisesRegex(ReleaseValidationError, "acquisition outcome is unknown"):
                foundation_process._acquire_process(
                    (sys.executable, "-c", "pass"),
                    cwd=PROJECT_ROOT,
                    environment={},
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    owned_stdin=None,
                    deadline=time.monotonic() + 0.02,
                    label="late acquisition",
                )
            self.assertTrue(entered.is_set())
            release.set()
            self.assertTrue(aborted.wait(timeout=1))
        popen.assert_called_once()
        abort.assert_called_once_with(process, label="late acquisition")

    def test_waitid_interruption_retries_and_wrong_child_identity_fails_closed(self) -> None:
        process = SimpleNamespace(pid=911_005, returncode=None)
        terminal = SimpleNamespace(
            si_pid=process.pid,
            si_code=os.CLD_EXITED,
            si_status=23,
        )
        with patch.object(
            process_custody.os,
            "waitid",
            side_effect=(InterruptedError(), terminal),
        ) as waitid:
            leader = process_custody.observe_leader(process, label="interrupted waitid")
        self.assertEqual(leader, process_custody.RetainedLeader(23))
        self.assertEqual(waitid.call_count, 2)

        wrong = SimpleNamespace(
            si_pid=process.pid + 1,
            si_code=os.CLD_EXITED,
            si_status=0,
        )
        with (
            patch.object(process_custody.os, "waitid", return_value=wrong),
            self.assertRaisesRegex(ReleaseValidationError, "custody was lost"),
        ):
            process_custody.observe_leader(process, label="wrong waitid child")

    def test_launcher_suspension_is_confirmed_before_resume_on_the_exact_pid(self) -> None:
        process = SimpleNamespace(pid=911_006, returncode=None)
        stopped = SimpleNamespace(
            si_pid=process.pid,
            si_code=os.CLD_STOPPED,
            si_status=signal.SIGSTOP,
        )
        with (
            patch.object(process_custody.os, "waitid", side_effect=(None, stopped)) as waitid,
            patch.object(process_custody.os, "kill") as exact_signal,
        ):
            process_custody.suspend_process_leader(
                process,
                deadline=time.monotonic() + 1,
                label="retained launcher fence",
            )
            process_custody.resume_process_leader(
                process,
                label="retained launcher fence",
            )
        self.assertEqual(waitid.call_count, 2)
        self.assertEqual(
            exact_signal.call_args_list,
            [call(process.pid, signal.SIGSTOP), call(process.pid, signal.SIGCONT)],
        )

    def test_status_conversion_failure_cannot_signal_after_exact_reap(self) -> None:
        process = SimpleNamespace(pid=911_007, returncode=None)
        leader = process_custody.RetainedLeader(0)
        coordinate_recycled = False

        def signal_group(_process_group: int, _signal_number: int) -> None:
            self.assertFalse(coordinate_recycled, "signal targeted a post-reap coordinate")

        def reap(pid: int, options: int) -> tuple[int, int]:
            nonlocal coordinate_recycled
            self.assertEqual((pid, options), (process.pid, 0))
            coordinate_recycled = True
            return pid, 0

        with (
            patch.object(process_custody.os, "killpg", side_effect=signal_group) as killpg,
            patch.object(
                process_custody,
                "_retained_process_group_members",
                return_value=(_member(process.pid),),
            ),
            patch.object(process_custody.os, "waitpid", side_effect=reap),
            patch.object(
                process_custody.os,
                "waitstatus_to_exitcode",
                side_effect=ValueError("synthetic invalid status"),
            ),
            self.assertRaisesRegex(ReleaseValidationError, "exit status was invalid"),
        ):
            process_custody.complete_process(
                process,
                leader=leader,
                label="post-reap conversion",
            )
        self.assertTrue(coordinate_recycled)
        self.assertEqual(process.returncode, 0)
        killpg.assert_called_once_with(process.pid, signal.SIGSTOP)


@unittest.skipUnless(hasattr(os, "waitid") and hasattr(os, "killpg"), "requires POSIX custody")
class RetainedLeaderPublicApiTests(unittest.TestCase):
    def test_real_launcher_can_be_suspended_resumed_and_settled_while_retained(self) -> None:
        process = subprocess.Popen(
            (sys.executable, "-I", "-B", "-c", "import time;time.sleep(60)"),
            close_fds=True,
            cwd=PROJECT_ROOT,
            env={"PATH": "/usr/bin:/bin"},
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            process_custody.suspend_process_leader(
                process,
                deadline=time.monotonic() + 2,
                label="real retained launcher",
            )
            self.assertIsNone(process.returncode)
            process_custody.resume_process_leader(process, label="real retained launcher")
            process_custody.abort_process(process, label="real retained launcher")
            self.assertEqual(process.returncode, -signal.SIGKILL)
        finally:
            if process.returncode is None:
                process_custody.abort_process(process, label="real retained launcher")

    def test_public_capture_no_output_and_logged_apis_preserve_normal_results(self) -> None:
        environment = {"PATH": "/usr/bin:/bin"}
        result = foundation_process.run_captured_process_result(
            (
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import sys;sys.stdout.write('out');sys.stderr.write('err');raise SystemExit(17)",
            ),
            cwd=PROJECT_ROOT,
            environment=environment,
            timeout_seconds=5,
            label="captured result control",
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (17, b"out", b"err"))

        signalled = foundation_process.run_captured_process_result(
            (
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import os,signal;os.kill(os.getpid(),signal.SIGTERM)",
            ),
            cwd=PROJECT_ROOT,
            environment=environment,
            timeout_seconds=5,
            label="signal return code control",
        )
        self.assertEqual(signalled.returncode, -signal.SIGTERM)

        captured = foundation_process.run_captured_process_bytes(
            (sys.executable, "-I", "-B", "-c", "print('bytes')"),
            cwd=PROJECT_ROOT,
            environment=environment,
            timeout_seconds=5,
            label="captured bytes control",
        )
        self.assertEqual(captured, b"bytes\n")
        foundation_process.run_process_no_output(
            (sys.executable, "-I", "-B", "-c", "pass"),
            cwd=PROJECT_ROOT,
            environment=environment,
            timeout_seconds=5,
            label="no output control",
        )

        heartbeats: list[tuple[float, int, int, float]] = []
        with tempfile.TemporaryFile() as log:
            logged = foundation_process.run_process_with_logged_output(
                (
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    "import sys;sys.stdout.write('abc');sys.stderr.write('de')",
                ),
                cwd=PROJECT_ROOT,
                environment=environment,
                timeout_seconds=5,
                label="logged output control",
                log_descriptor=log.fileno(),
                maximum_stdout_bytes=32,
                maximum_stderr_bytes=32,
                heartbeat_seconds=1,
                heartbeat=lambda *values: heartbeats.append(values),
            )
            log.seek(0)
            self.assertEqual(set(log.read()), set(b"abcde"))
        self.assertEqual(logged.returncode, 0)
        self.assertEqual((logged.stdout_bytes, logged.stderr_bytes), (3, 2))
        self.assertEqual(heartbeats, [])

    def test_every_process_api_rejects_and_settles_a_silent_descendant(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            environment = {"PATH": "/usr/bin:/bin"}
            runners = (
                (
                    "captured result",
                    lambda marker: foundation_process.run_captured_process_result(
                        _descendant_command(marker),
                        cwd=PROJECT_ROOT,
                        environment=environment,
                        timeout_seconds=5,
                        label="captured result descendant",
                    ),
                ),
                (
                    "captured bytes",
                    lambda marker: foundation_process.run_captured_process_bytes(
                        _descendant_command(marker),
                        cwd=PROJECT_ROOT,
                        environment=environment,
                        timeout_seconds=5,
                        label="captured bytes descendant",
                    ),
                ),
                (
                    "no output",
                    lambda marker: foundation_process.run_process_no_output(
                        _descendant_command(marker),
                        cwd=PROJECT_ROOT,
                        environment=environment,
                        timeout_seconds=5,
                        label="no output descendant",
                    ),
                ),
                ("logged output", lambda marker: _run_logged_descendant(marker, environment)),
            )
            for index, (name, run) in enumerate(runners):
                with self.subTest(api=name):
                    marker = root / f"group-{index}"
                    started = time.monotonic()
                    try:
                        with self.assertRaisesRegex(
                            ReleaseValidationError,
                            "left a descendant process",
                        ):
                            run(marker)
                        self.assertLess(time.monotonic() - started, 5)
                        process_group = int(marker.read_text(encoding="ascii"))
                        with self.assertRaises(ProcessLookupError):
                            os.killpg(process_group, 0)
                    finally:
                        _force_marker_group_cleanup(marker)


def _member(pid: int, *, state: str = "Z") -> process_custody.ProcessGroupMember:
    return process_custody.ProcessGroupMember(pid=pid, state=state, uid=os.geteuid())


def _descendant_command(marker: Path) -> tuple[str, ...]:
    code = ";".join(
        (
            "import os,signal,sys,time",
            f"open({str(marker)!r},'w',encoding='ascii').write(str(os.getpid()))",
            "child=os.fork()",
            "(None if child else [os.close(fd) for fd in (0,1,2)])",
            "(time.sleep(60) if child == 0 else os._exit(0))",
        )
    )
    return (sys.executable, "-I", "-B", "-c", code)


def _run_logged_descendant(marker: Path, environment: dict[str, str]) -> object:
    with tempfile.TemporaryFile() as log:
        return foundation_process.run_process_with_logged_output(
            _descendant_command(marker),
            cwd=PROJECT_ROOT,
            environment=environment,
            timeout_seconds=5,
            label="logged output descendant",
            log_descriptor=log.fileno(),
            maximum_stdout_bytes=32,
            maximum_stderr_bytes=32,
            heartbeat_seconds=1,
            heartbeat=lambda *_values: None,
        )


def _force_marker_group_cleanup(marker: Path) -> None:
    if not marker.is_file():
        return
    process_group = int(marker.read_text(encoding="ascii"))
    with suppress(ProcessLookupError):
        os.killpg(process_group, signal.SIGKILL)


if __name__ == "__main__":
    unittest.main()
