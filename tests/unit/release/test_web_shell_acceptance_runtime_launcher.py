from __future__ import annotations

import signal
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell_acceptance_phases import runtime_launcher


class RetainedInstalledLauncherTests(unittest.TestCase):
    def test_grace_then_kill_settlement_retains_leader_for_dependent_checks(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None)
        leader = runtime_launcher._custody.RetainedLeader(-signal.SIGKILL)
        with (
            patch.object(runtime_launcher, "observe_process", return_value=None),
            patch.object(
                runtime_launcher,
                "_signal_and_wait",
                side_effect=(None, leader),
            ) as signal_and_wait,
        ):
            observed = runtime_launcher.stop_process(process)
        self.assertIs(observed, leader)
        self.assertIsNone(process.returncode)
        self.assertEqual(
            signal_and_wait.call_args_list,
            [call(process, signal.SIGTERM), call(process, signal.SIGKILL)],
        )

    def test_already_terminal_launcher_is_retained_without_any_signal(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None)
        leader = runtime_launcher._custody.RetainedLeader(1)
        with (
            patch.object(runtime_launcher, "observe_process", return_value=leader),
            patch.object(runtime_launcher, "_signal_and_wait") as signal_and_wait,
        ):
            observed = runtime_launcher.stop_process(process)
        self.assertIs(observed, leader)
        signal_and_wait.assert_not_called()

    def test_finish_reaps_after_custody_check_and_closes_private_output(self) -> None:
        stream = Mock()
        process = SimpleNamespace(pid=99, returncode=None, stdout=stream)
        leader = runtime_launcher._custody.RetainedLeader(0)

        def complete(*_args: object, **_kwargs: object) -> tuple[int, bool]:
            process.returncode = 0
            return 0, False

        with patch.object(
            runtime_launcher._custody,
            "complete_process",
            side_effect=complete,
        ) as complete_process:
            self.assertEqual(runtime_launcher.finish_process(process, leader=leader), 0)
        complete_process.assert_called_once_with(
            process,
            leader=leader,
            label="installed Web Shell launcher",
        )
        stream.close.assert_called_once_with()

    def test_launch_reader_observes_exit_without_polling_or_reaping(self) -> None:
        process = SimpleNamespace(stdout=Mock())
        with (
            patch.object(
                runtime_launcher,
                "observe_process",
                return_value=runtime_launcher._custody.RetainedLeader(1),
            ),
            self.assertRaisesRegex(WebShellAcceptanceError, "exited before launch"),
        ):
            runtime_launcher.read_launch_line(process)


if __name__ == "__main__":
    unittest.main()
