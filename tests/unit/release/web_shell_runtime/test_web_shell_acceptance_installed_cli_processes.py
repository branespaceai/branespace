from __future__ import annotations

import os
import signal
import sys
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from tools.web_shell.acceptance import onboarding_system_cli
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness import runtime_setup


class InstalledCliProcessSettlementTests(unittest.TestCase):
    def test_setup_rejects_and_settles_child_left_by_successful_leader(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            executable = _surviving_child_executable(root)
            marker = root / "setup-process-group"

            try:
                with self.assertRaisesRegex(
                    WebShellAcceptanceError,
                    "installed Web Shell setup failed",
                ) as raised:
                    runtime_setup._run_cli(
                        executable,
                        (str(marker),),
                        private_root=root,
                        environment={},
                    )

                self.assertNotIn(str(root), str(raised.exception))
                _require_marked_group_absent(marker)
            finally:
                _force_marked_group_cleanup(marker)

    def test_concurrency_actor_rejects_and_settles_child_left_by_successful_leader(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            executable = _surviving_child_executable(root)
            marker = root / "actor-process-group"
            workspace = Mock(
                root=root,
                home=root / "home",
                catalog_root=root / "catalog",
            )
            context = SimpleNamespace(installed_python=executable)

            try:
                with self.assertRaisesRegex(
                    WebShellAcceptanceError,
                    "installed CLI concurrency actor failed",
                ) as raised:
                    onboarding_system_cli._run_installed_cli(
                        context,
                        workspace,
                        [str(marker)],
                        stdin=b"",
                    )

                self.assertNotIn(str(root), str(raised.exception))
                _require_marked_group_absent(marker)
                workspace.require_current.assert_called_once_with()
            finally:
                _force_marked_group_cleanup(marker)


def _surviving_child_executable(root: Path) -> Path:
    executable = root / "installed-python-fixture"
    executable.write_text(
        "\n".join(
            (
                f"#!{sys.executable}",
                "import os",
                "import signal",
                "import sys",
                "import time",
                "read_fd, write_fd = os.pipe()",
                "child = os.fork()",
                "if child == 0:",
                "    os.close(read_fd)",
                "    signal.signal(signal.SIGTERM, signal.SIG_IGN)",
                "    for descriptor in (0, 1, 2):",
                "        try:",
                "            os.close(descriptor)",
                "        except OSError:",
                "            pass",
                "    os.write(write_fd, b'1')",
                "    os.close(write_fd)",
                "    time.sleep(60)",
                "    os._exit(0)",
                "os.close(write_fd)",
                "ready = os.read(read_fd, 1)",
                "os.close(read_fd)",
                "if ready != b'1':",
                "    os._exit(3)",
                "with open(sys.argv[-1], 'w', encoding='ascii') as marker:",
                "    marker.write(str(os.getpid()))",
                "os._exit(0)",
                "",
            )
        ),
        encoding="utf-8",
    )
    executable.chmod(0o700)
    return executable


def _require_marked_group_absent(marker: Path) -> None:
    process_group = int(marker.read_text(encoding="ascii"))
    with unittest.TestCase().assertRaises(ProcessLookupError):
        os.killpg(process_group, 0)


def _force_marked_group_cleanup(marker: Path) -> None:
    if not marker.is_file():
        return
    process_group = int(marker.read_text(encoding="ascii"))
    with suppress(ProcessLookupError):
        os.killpg(process_group, signal.SIGKILL)


if __name__ == "__main__":
    unittest.main()
