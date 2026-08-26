"""Focused assertions for private direct-gate diagnostic process custody."""

from __future__ import annotations

import io
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation import process as foundation_process
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_gate_runner import execution
from tools.release_gate_runner.execution import (
    private_diagnostic_directory,
    private_gate_home,
    run_gate_process,
    sanitized_environment,
)


def assert_nonzero_timeout_diagnostics(test: unittest.TestCase, *, gate_id: str) -> None:
    with private_gate_home() as home:
        environment = sanitized_environment(home)
        nonzero_root = home / "nonzero-diagnostics"
        nonzero_root.mkdir(mode=0o700)
        with (
            private_diagnostic_directory(nonzero_root) as diagnostics,
            patch("sys.stderr", new_callable=io.StringIO) as progress,
            test.assertRaises(ReleaseValidationError) as failure,
        ):
            run_gate_process(
                (
                    sys.executable,
                    "-B",
                    "-c",
                    'raise SystemExit("PRIVATE-SENTINEL")',
                ),
                cwd=home,
                environment=environment,
                timeout_seconds=5,
                gate_id=gate_id,
                diagnostics=diagnostics,
            )
        test.assertNotIn("PRIVATE-SENTINEL", str(failure.exception))
        test.assertNotIn("PRIVATE-SENTINEL", progress.getvalue())
        nonzero_log = nonzero_root / f"{gate_id}.log"
        test.assertEqual(nonzero_log.stat().st_mode & 0o777, 0o600)
        test.assertIn(b"PRIVATE-SENTINEL", nonzero_log.read_bytes())
        test.assertIn(
            b"state=failed classification=nonzero returncode=1\n",
            nonzero_log.read_bytes(),
        )
        original_nonzero_log = nonzero_log.read_bytes()
        with (
            private_diagnostic_directory(nonzero_root) as diagnostics,
            patch.object(execution, "run_process_with_logged_output") as rerun,
            test.assertRaisesRegex(ReleaseValidationError, "log is unavailable"),
        ):
            run_gate_process(
                (sys.executable, "-B", "-c", "pass"),
                cwd=home,
                environment=environment,
                timeout_seconds=5,
                gate_id=gate_id,
                diagnostics=diagnostics,
            )
        rerun.assert_not_called()
        test.assertEqual(nonzero_log.read_bytes(), original_nonzero_log)

        timeout_root = home / "timeout-diagnostics"
        timeout_root.mkdir(mode=0o700)
        started = time.monotonic()
        with (
            private_diagnostic_directory(timeout_root) as diagnostics,
            patch("sys.stderr", new_callable=io.StringIO) as timeout_progress,
            test.assertRaisesRegex(ReleaseValidationError, "pinned timeout"),
        ):
            run_gate_process(
                (
                    sys.executable,
                    "-B",
                    "-c",
                    "print('PRIVATE-TIMEOUT-SENTINEL',flush=True);__import__('time').sleep(10)",
                ),
                cwd=home,
                environment=environment,
                timeout_seconds=1,
                gate_id=gate_id,
                diagnostics=diagnostics,
            )
        test.assertLess(time.monotonic() - started, 3)
        test.assertNotIn("PRIVATE-TIMEOUT-SENTINEL", timeout_progress.getvalue())
        timeout_contents = (timeout_root / f"{gate_id}.log").read_bytes()
        test.assertIn(b"PRIVATE-TIMEOUT-SENTINEL", timeout_contents)
        test.assertIn(b"state=failed classification=timeout\n", timeout_contents)

        bounded_root = home / "bounded-diagnostics"
        bounded_root.mkdir(mode=0o700)
        with (
            private_diagnostic_directory(bounded_root) as diagnostics,
            patch.object(execution, "MAX_GATE_STDOUT_BYTES", 32),
            patch("sys.stderr", new_callable=io.StringIO),
            test.assertRaisesRegex(ReleaseValidationError, "stdout exceeded its bound"),
        ):
            run_gate_process(
                (
                    sys.executable,
                    "-B",
                    "-c",
                    "import sys;sys.stdout.write('X'*100);sys.stdout.flush()",
                ),
                cwd=home,
                environment=environment,
                timeout_seconds=5,
                gate_id=gate_id,
                diagnostics=diagnostics,
            )
        bounded_contents = (bounded_root / f"{gate_id}.log").read_bytes()
        test.assertEqual(bounded_contents.count(b"X"), 32)
        test.assertIn(b"state=failed classification=output_limit\n", bounded_contents)


def assert_descendant_streaming_and_nested_diagnostics(
    test: unittest.TestCase,
    *,
    gate_id: str,
    repository_root: Path,
) -> None:
    with private_gate_home() as home:
        environment = sanitized_environment(home)
        code = "import os;os.spawnlp(os.P_NOWAIT,'sleep','sleep','20')"
        diagnostic_root = home / "diagnostics"
        diagnostic_root.mkdir(mode=0o700)
        with (
            private_diagnostic_directory(diagnostic_root) as diagnostics,
            test.assertRaisesRegex(ReleaseValidationError, "descendant process"),
        ):
            run_gate_process(
                (sys.executable, "-B", "-c", code),
                cwd=home,
                environment=environment,
                timeout_seconds=5,
                gate_id=gate_id,
                diagnostics=diagnostics,
            )
        test.assertIn(
            b"state=failed classification=custody\n",
            (diagnostic_root / f"{gate_id}.log").read_bytes(),
        )

    with private_gate_home() as home:
        diagnostic_root = home / "diagnostics"
        diagnostic_root.mkdir(mode=0o700)
        log_path = diagnostic_root / f"{gate_id}.log"
        failures: list[BaseException] = []

        with (
            private_diagnostic_directory(diagnostic_root) as diagnostics,
            patch("sys.stderr", new_callable=io.StringIO),
        ):

            def invoke() -> None:
                try:
                    run_gate_process(
                        (
                            sys.executable,
                            "-B",
                            "-c",
                            "print('PRIVATE-LIVE-PROGRESS',flush=True);"
                            "__import__('time').sleep(1.0)",
                        ),
                        cwd=home,
                        environment=sanitized_environment(home),
                        timeout_seconds=5,
                        gate_id=gate_id,
                        diagnostics=diagnostics,
                    )
                except BaseException as exc:  # pragma: no cover - asserted below
                    failures.append(exc)

            worker = threading.Thread(target=invoke)
            worker.start()
            deadline = time.monotonic() + 2
            observed_while_running = False
            while time.monotonic() < deadline:
                if log_path.exists() and b"PRIVATE-LIVE-PROGRESS" in log_path.read_bytes():
                    observed_while_running = worker.is_alive()
                    break
                time.sleep(0.01)
            worker.join(5)

        test.assertTrue(observed_while_running)
        test.assertFalse(worker.is_alive())
        test.assertEqual(failures, [])
        test.assertIn(b"state=passed returncode=0", log_path.read_bytes())

    with private_gate_home() as home:
        diagnostic_root = home / "diagnostics"
        diagnostic_root.mkdir(mode=0o700)
        nested = """
from pathlib import Path
import sys
from tools.release_support.build import run_command

run_command(
    (
        sys.executable,
        "-B",
        "-c",
        "print('PRIVATE-LAST-TEST-BEFORE-TIMEOUT', flush=True);"
        "__import__('time').sleep(10)",
    ),
    cwd=Path.cwd(),
    timeout_seconds=0.2,
    stream_output=True,
)
"""
        with (
            private_diagnostic_directory(diagnostic_root) as diagnostics,
            patch("sys.stderr", new_callable=io.StringIO) as progress,
            test.assertRaises(ReleaseValidationError) as failure,
        ):
            run_gate_process(
                (sys.executable, "-B", "-c", nested),
                cwd=repository_root,
                environment=sanitized_environment(home),
                timeout_seconds=5,
                gate_id=gate_id,
                diagnostics=diagnostics,
            )

        test.assertNotIn("PRIVATE-LAST-TEST-BEFORE-TIMEOUT", str(failure.exception))
        test.assertNotIn("PRIVATE-LAST-TEST-BEFORE-TIMEOUT", progress.getvalue())
        contents = (diagnostic_root / f"{gate_id}.log").read_bytes()
        test.assertIn(b"PRIVATE-LAST-TEST-BEFORE-TIMEOUT", contents)
        test.assertIn(b"release build command timed out", contents)
        test.assertIn(b"state=failed classification=nonzero returncode=1\n", contents)


def assert_stalled_popen_deadlines(test: unittest.TestCase, *, gate_id: str) -> None:
    entered = threading.Event()
    release = threading.Event()
    cleaned = threading.Event()
    fake = _FakeProcess()

    def stalled(*args: object, **kwargs: object) -> _FakeProcess:
        del args, kwargs
        entered.set()
        release.wait(2)
        return fake

    with tempfile.TemporaryDirectory() as temporary:
        diagnostic_root = Path(temporary).resolve() / "diagnostics"
        diagnostic_root.mkdir(mode=0o700)
        popen_patch = patch.object(
            foundation_process.subprocess,
            "Popen",
            side_effect=stalled,
        )
        termination_patch = patch.object(
            foundation_process,
            "_abort_retained_process",
            side_effect=lambda *args, **kwargs: cleaned.set(),
        )
        popen_patch.start()
        termination_patch.start()
        try:
            with (
                private_diagnostic_directory(diagnostic_root) as diagnostics,
                test.assertRaisesRegex(
                    ReleaseValidationError, "process acquisition outcome is unknown"
                ),
            ):
                run_gate_process(
                    ("/qualified/python", "-B"),
                    cwd=Path("/tmp"),
                    environment={},
                    timeout_seconds=0.05,  # type: ignore[arg-type]
                    gate_id=gate_id,
                    diagnostics=diagnostics,
                )
            test.assertTrue(entered.is_set())
            release.set()
            test.assertTrue(cleaned.wait(5))
            contents = (diagnostic_root / f"{gate_id}.log").read_bytes()
            test.assertIn(b"state=failed classification=outcome_unknown\n", contents)
            test.assertNotIn(b"state=failed classification=timeout\n", contents)
        finally:
            release.set()
            termination_patch.stop()
            popen_patch.stop()

    cleaned.clear()
    with tempfile.TemporaryDirectory() as temporary:
        diagnostic_root = Path(temporary).resolve() / "diagnostics"
        diagnostic_root.mkdir(mode=0o700)
        with (
            private_diagnostic_directory(diagnostic_root) as diagnostics,
            patch.object(foundation_process.subprocess, "Popen", return_value=fake),
            patch.object(
                foundation_process.time,
                "monotonic",
                side_effect=(0.0, 0.0, 2.0),
            ),
            patch.object(
                foundation_process,
                "_abort_retained_process",
                side_effect=lambda *args, **kwargs: cleaned.set(),
            ),
            test.assertRaisesRegex(ReleaseValidationError, "pinned timeout"),
        ):
            run_gate_process(
                ("/qualified/python", "-B"),
                cwd=Path("/tmp"),
                environment={},
                timeout_seconds=1,
                gate_id=gate_id,
                diagnostics=diagnostics,
            )
    test.assertTrue(cleaned.is_set())


def assert_bytecode_disabled(test: unittest.TestCase, *, gate_id: str) -> None:
    with private_gate_home() as home:
        module = home / "probe_module.py"
        module.write_text("VALUE = 1\n", encoding="utf-8")
        diagnostic_root = home / "diagnostics"
        diagnostic_root.mkdir(mode=0o700)
        with private_diagnostic_directory(diagnostic_root) as diagnostics:
            run_gate_process(
                (sys.executable, "-B", "-c", "import probe_module"),
                cwd=home,
                environment=sanitized_environment(home),
                timeout_seconds=5,
                gate_id=gate_id,
                diagnostics=diagnostics,
            )
        test.assertFalse((home / "__pycache__").exists())
        test.assertIn(
            b"state=passed returncode=0 stdout_bytes=0 stderr_bytes=0\n",
            (diagnostic_root / f"{gate_id}.log").read_bytes(),
        )


class _FakeProcess:
    pid = 999_999

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        return 0


__all__ = (
    "assert_bytecode_disabled",
    "assert_descendant_streaming_and_nested_diagnostics",
    "assert_nonzero_timeout_diagnostics",
    "assert_stalled_popen_deadlines",
)
