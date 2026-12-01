from __future__ import annotations

import base64
import os
import signal
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from branespace.app.runtime.web_shell.protocol import WebShellProtocolError
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness import installed_browser, runtime_launcher


class RetainedInstalledLauncherTests(unittest.TestCase):
    def test_explicit_browser_sends_once_over_a_private_pipe(self) -> None:
        command = base64.urlsafe_b64encode(b"a" * 32).decode().rstrip("=")
        presenter = base64.urlsafe_b64encode(b"b" * 32).decode().rstrip("=")
        origin = "http://127.0.0.1:49153"
        target = f"{origin}/#branespace_handoff={command}&branespace_presenter_handoff={presenter}"
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd, "rb") as reader:
            browser = installed_browser.ReviewBrowser(write_fd)
            self.addCleanup(browser.close)
            self.assertFalse(os.get_inheritable(write_fd))
            with self.assertRaises(WebShellProtocolError):
                browser.open(origin + "/")
            self.assertTrue(browser.open(target))
            self.assertFalse(browser.open(target))
            self.assertEqual(reader.read(), target.encode() + b"\n")
        with tempfile.TemporaryFile() as output, self.assertRaises(ValueError):
            installed_browser.ReviewBrowser(output.fileno())

    def test_restart_pairs_only_once_after_ready_on_the_original_origin(self) -> None:
        home = Path("/private/fixture/instance")
        origin = "http://127.0.0.1:49153"
        for state, reported_origin, expect_pair in (
            ("ok", origin, True),
            ("error", origin, False),
            ("ok", "http://127.0.0.1:49321", False),
        ):
            with self.subTest(state=state, same_origin=reported_origin == origin):
                browser = Mock()
                stop = Mock()
                stop.wait.return_value = False
                with (
                    patch.object(
                        installed_browser,
                        "_status",
                        side_effect=[
                            None,
                            SimpleNamespace(state=state, shell_origin=reported_origin),
                        ],
                    ) as status,
                    patch.object(installed_browser, "installed_cli", return_value=1) as cli,
                ):
                    installed_browser._pair_review_browser(home, origin, stop, browser)
                self.assertEqual(status.call_count, 2)
                if expect_pair:
                    cli.assert_called_once_with(
                        ["shell", "pair", "--home", str(home), "--browser", "safari"]
                    )
                else:
                    cli.assert_not_called()
                browser.close.assert_called_once_with()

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
            runtime_launcher.read_launch_line(process, stream=process.stdout)


if __name__ == "__main__":
    unittest.main()
