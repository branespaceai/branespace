from __future__ import annotations

import os
import selectors
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.repository.repository_paths import REPOSITORY_ROOT
from tools.web_shell_browser_support import runtime


class SafariVersionProbeParentDeathTests(unittest.TestCase):
    def test_coordinate_capture_routes_version_probe_through_supervisor(self) -> None:
        with (
            patch(
                "tools.release_foundation.process.run_captured_process_bytes",
                return_value=b"Included with Safari 26.0\n",
            ) as capture,
            patch.object(
                runtime.threading,
                "Thread",
                side_effect=AssertionError("version capture must not create a reader thread"),
            ),
        ):
            output = runtime._capture_safaridriver_version(timeout_seconds=1)

        arguments = capture.call_args.args[0]
        self.assertEqual(arguments[1:4], ("-I", "-S", "-B"))
        self.assertIn("--version-worker", arguments)
        self.assertNotEqual(arguments[0], str(runtime.SAFARIDRIVER_PATH))
        self.assertEqual(output, b"Included with Safari 26.0\n")
        self.assertEqual(capture.call_args.kwargs["maximum_bytes"], 4096)
        self.assertTrue(capture.call_args.kwargs["capture_stderr"])
        self.assertFalse(Path(capture.call_args.kwargs["cwd"]).exists())

    def test_version_capture_preserves_unknown_process_acquisition(self) -> None:
        with (
            patch(
                "tools.release_foundation.process.run_captured_process_bytes",
                side_effect=ReleaseValidationError(
                    "safaridriver version process acquisition outcome is unknown"
                ),
            ) as capture,
            self.assertRaisesRegex(runtime.WebShellBrowserError, "outcome is unknown"),
        ):
            runtime._capture_safaridriver_version(timeout_seconds=1)

        self.assertFalse(Path(capture.call_args.kwargs["cwd"]).exists())

    def test_hard_killed_caller_leaves_no_stuck_version_probe_group(self) -> None:
        repository = REPOSITORY_ROOT
        supervisor_source = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from tools.web_shell_browser_support import runtime
probe = (
    sys.executable,
    "-I",
    "-S",
    "-B",
    "-c",
    "from pathlib import Path; import sys, time; "
    "Path(sys.argv[1]).write_text('ready'); time.sleep(5)",
    sys.argv[4],
)
raise SystemExit(runtime._supervise_version_process(
    parent_pid=int(sys.argv[2]),
    workspace=Path(sys.argv[3]),
    arguments=probe,
))
""".strip()
        caller_source = """
import os
import subprocess
import sys
import time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from tools.web_shell_browser_support import runtime
workspace = Path(sys.argv[2])
supervisor = subprocess.Popen(
    (
        sys.executable,
        "-I",
        "-S",
        "-B",
        "-c",
        sys.argv[3],
        sys.argv[1],
        str(os.getpid()),
        str(workspace),
        sys.argv[4],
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
print(supervisor.pid, flush=True)
time.sleep(60)
""".strip()
        caller: subprocess.Popen[bytes] | None = None
        supervisor_pid: int | None = None
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary).resolve()
            os.chmod(workspace, 0o700)
            (workspace / "home").mkdir(mode=0o700)
            (workspace / "tmp").mkdir(mode=0o700)
            marker = workspace / "probe-ready"
            try:
                caller = subprocess.Popen(
                    (
                        sys.executable,
                        "-I",
                        "-S",
                        "-B",
                        "-c",
                        caller_source,
                        str(repository),
                        str(workspace),
                        supervisor_source,
                        str(marker),
                    ),
                    cwd=workspace,
                    env=runtime.closed_environment(workspace),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    start_new_session=True,
                    umask=0o077,
                )
                self.assertIsNotNone(caller.stdout)
                with selectors.DefaultSelector() as selector:
                    selector.register(caller.stdout, selectors.EVENT_READ)
                    self.assertTrue(selector.select(timeout=3), "caller did not report supervisor")
                supervisor_pid = int(caller.stdout.readline().decode("ascii").strip())
                deadline = time.monotonic() + 3
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(marker.exists(), "fake stuck version probe never started")

                os.kill(caller.pid, signal.SIGKILL)
                caller.wait(timeout=2)
                deadline = time.monotonic() + 3
                while _process_group_exists(supervisor_pid) and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertFalse(
                    _process_group_exists(supervisor_pid),
                    "version-probe process group survived hard parent death",
                )
            finally:
                if caller is not None and caller.returncode is None:
                    os.killpg(caller.pid, signal.SIGKILL)
                    caller.wait(timeout=2)
                if caller is not None and caller.stdout is not None:
                    caller.stdout.close()


def _process_group_exists(process_group_id: int) -> bool:
    try:
        os.killpg(process_group_id, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # A refused probe cannot establish exit. Keep the existing deadline.
        return True
    return True


if __name__ == "__main__":
    unittest.main()
