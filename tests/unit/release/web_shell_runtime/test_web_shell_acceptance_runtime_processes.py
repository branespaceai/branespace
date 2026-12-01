from __future__ import annotations

import signal
import unittest
from types import SimpleNamespace
from unittest.mock import call, patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness import runtime_processes


class InstalledWebShellProcessCustodyTests(unittest.TestCase):
    def test_capture_requires_exact_core_and_shell_direct_child_groups(self) -> None:
        with patch.object(
            runtime_processes,
            "_command_output",
            side_effect=(
                b"101\n102\n",
                (
                    b"101 99 101 /installed/python -I -B -m "
                    b"branespace.app.runtime.web_shell.supervisor --core-child --home /private\n"
                ),
                (
                    b"102 99 102 /installed/python -I -S -B -c import runpy,sys;"
                    b"root=sys.argv.pop(1);sys.path.insert(0,root);"
                    b"runpy.run_path(root+'/server.py',run_name='__main__') /private\n"
                ),
            ),
        ):
            captured = runtime_processes.capture_supervised_processes(99)
        self.assertEqual(captured.core_process_group, 101)
        self.assertEqual(captured.shell_process_group, 102)
        self.assertNotIn("101", repr(captured))
        self.assertNotIn("/private", repr(captured))

    def test_capture_rejects_extra_or_ambiguous_children(self) -> None:
        for output in (b"101\n", b"101\n102\n103\n", b"101\n101\n"):
            with (
                self.subTest(output=output),
                patch.object(runtime_processes, "_command_output", return_value=output),
                self.assertRaises(WebShellAcceptanceError),
            ):
                runtime_processes.capture_supervised_processes(99)

    def test_capture_rejects_foreign_second_child(self) -> None:
        with (
            patch.object(
                runtime_processes,
                "_command_output",
                side_effect=(
                    b"101\n102\n",
                    (
                        b"101 99 101 /installed/python -I -B -m "
                        b"branespace.app.runtime.web_shell.supervisor --core-child\n"
                    ),
                    b"102 99 102 /usr/bin/foreign-worker --destructive-target\n",
                ),
            ),
            self.assertRaisesRegex(WebShellAcceptanceError, "child roles are invalid"),
        ):
            runtime_processes.capture_supervised_processes(99)

    def test_core_loss_revalidates_then_sends_sigkill_once(self) -> None:
        expected = runtime_processes.SupervisedProcessSet(99, 101, 102)
        launcher = SimpleNamespace(pid=99, returncode=None)
        events: list[str] = []
        with (
            patch.object(
                runtime_processes._custody,
                "suspend_process_leader",
                side_effect=lambda *args, **kwargs: events.append("suspend"),
            ) as suspend,
            patch.object(
                runtime_processes,
                "capture_supervised_processes",
                side_effect=lambda *_args: (events.append("capture"), expected)[1],
            ),
            patch.object(
                runtime_processes.os,
                "killpg",
                side_effect=lambda *_args: events.append("kill"),
            ) as kill,
            patch.object(
                runtime_processes._custody,
                "resume_process_leader",
                side_effect=lambda *args, **kwargs: events.append("resume"),
            ) as resume,
        ):
            runtime_processes.force_core_process_loss(launcher, expected)
        self.assertEqual(events, ["suspend", "capture", "kill", "resume"])
        suspend.assert_called_once()
        self.assertEqual(kill.call_args_list, [call(101, signal.SIGKILL)])
        resume.assert_called_once_with(launcher, label="installed Web Shell launcher")

        replacement = runtime_processes.SupervisedProcessSet(99, 201, 202)
        transitional = runtime_processes.SupervisedProcessSet(99, 201, 102)
        with (
            patch.object(runtime_processes._custody, "observe_leader", return_value=None),
            patch.object(
                runtime_processes,
                "capture_supervised_processes",
                side_effect=(
                    expected,
                    transitional,
                    replacement,
                    replacement,
                ),
            ),
            patch.object(runtime_processes, "require_supervised_processes_closed") as closed,
            patch.object(runtime_processes, "require_supervised_processes_current") as current,
            patch(
                "tools.web_shell.runtime_harness.http.request",
                side_effect=(
                    SimpleNamespace(status=503),
                    SimpleNamespace(status=200),
                ),
            ) as read,
            patch.object(runtime_processes.time, "sleep"),
        ):
            actual = runtime_processes.wait_for_restarted_children(
                launcher,
                expected,
                origin="http://127.0.0.1:8766",
                deadline=runtime_processes.time.monotonic() + 1,
            )
        self.assertEqual(actual, replacement)
        self.assertEqual(closed.call_args_list, [call(expected), call(expected)])
        current.assert_called_once_with(replacement)
        self.assertEqual(read.call_args_list, [call("http://127.0.0.1:8766", "GET", "/")] * 2)
        with (
            patch.object(runtime_processes._custody, "observe_leader", return_value=object()),
            self.assertRaisesRegex(WebShellAcceptanceError, "did not survive"),
        ):
            runtime_processes.wait_for_restarted_children(
                launcher,
                expected,
                origin="http://127.0.0.1:8766",
                deadline=runtime_processes.time.monotonic() + 1,
            )

    def test_core_loss_does_not_signal_after_identity_drift(self) -> None:
        expected = runtime_processes.SupervisedProcessSet(99, 101, 102)
        changed = runtime_processes.SupervisedProcessSet(99, 103, 102)
        launcher = SimpleNamespace(pid=99, returncode=None)
        with (
            patch.object(runtime_processes._custody, "suspend_process_leader"),
            patch.object(
                runtime_processes,
                "capture_supervised_processes",
                return_value=changed,
            ),
            patch.object(runtime_processes.os, "killpg") as kill,
            patch.object(runtime_processes._custody, "resume_process_leader") as resume,
            self.assertRaisesRegex(WebShellAcceptanceError, "inventory changed"),
        ):
            runtime_processes.force_core_process_loss(launcher, expected)
        kill.assert_not_called()
        resume.assert_called_once_with(launcher, label="installed Web Shell launcher")

    def test_shell_loss_uses_the_same_fence_before_its_exact_child_signal(self) -> None:
        expected = runtime_processes.SupervisedProcessSet(99, 101, 102)
        launcher = SimpleNamespace(pid=99, returncode=None)
        events: list[str] = []
        with (
            patch.object(
                runtime_processes._custody,
                "suspend_process_leader",
                side_effect=lambda *args, **kwargs: events.append("suspend"),
            ),
            patch.object(
                runtime_processes,
                "capture_supervised_processes",
                side_effect=lambda *_args: (events.append("capture"), expected)[1],
            ),
            patch.object(
                runtime_processes.os,
                "killpg",
                side_effect=lambda *_args: events.append("kill"),
            ) as kill,
            patch.object(
                runtime_processes._custody,
                "resume_process_leader",
                side_effect=lambda *args, **kwargs: events.append("resume"),
            ),
        ):
            runtime_processes.force_shell_process_loss(launcher, expected)
        self.assertEqual(events, ["suspend", "capture", "kill", "resume"])
        kill.assert_called_once_with(102, signal.SIGKILL)

    def test_parent_loss_fences_and_revalidates_children_before_one_signal(self) -> None:
        expected = runtime_processes.SupervisedProcessSet(99, 101, 102)
        launcher = SimpleNamespace(pid=99, returncode=None)
        events: list[str] = []
        with (
            patch.object(
                runtime_processes._custody,
                "suspend_process_leader",
                side_effect=lambda *args, **kwargs: events.append("suspend"),
            ),
            patch.object(
                runtime_processes,
                "capture_supervised_processes",
                side_effect=lambda *_args: (events.append("capture"), expected)[1],
            ),
            patch.object(
                runtime_processes.os,
                "killpg",
                side_effect=lambda *_args: events.append("kill"),
            ) as kill,
            patch.object(runtime_processes._custody, "resume_process_leader") as resume,
        ):
            runtime_processes.force_parent_process_loss(launcher, expected)
        self.assertEqual(events, ["suspend", "capture", "kill"])
        kill.assert_called_once_with(99, signal.SIGKILL)
        resume.assert_not_called()

    def test_parent_signal_unknown_is_resumed_but_never_retried(self) -> None:
        expected = runtime_processes.SupervisedProcessSet(99, 101, 102)
        launcher = SimpleNamespace(pid=99, returncode=None)
        with (
            patch.object(runtime_processes._custody, "suspend_process_leader"),
            patch.object(
                runtime_processes,
                "capture_supervised_processes",
                return_value=expected,
            ),
            patch.object(
                runtime_processes.os,
                "killpg",
                side_effect=ProcessLookupError("synthetic uncertain signal"),
            ) as kill,
            patch.object(runtime_processes._custody, "resume_process_leader") as resume,
            self.assertRaisesRegex(
                runtime_processes.ParentLossOutcomeUnknown,
                "outcome is unknown",
            ),
        ):
            runtime_processes.force_parent_process_loss(launcher, expected)
        kill.assert_called_once_with(99, signal.SIGKILL)
        resume.assert_called_once_with(launcher, label="installed Web Shell launcher")

    def test_fence_or_resume_failure_settles_launcher_without_retrying_core_loss(self) -> None:
        expected = runtime_processes.SupervisedProcessSet(99, 101, 102)
        for failure_at in ("suspend", "resume"):
            with self.subTest(failure_at=failure_at):
                launcher = SimpleNamespace(pid=99, returncode=None)
                suspend_failure = (
                    ReleaseValidationError("synthetic fence failure")
                    if failure_at == "suspend"
                    else None
                )
                resume_failure = (
                    ReleaseValidationError("synthetic resume failure")
                    if failure_at == "resume"
                    else None
                )
                with (
                    patch.object(
                        runtime_processes._custody,
                        "suspend_process_leader",
                        side_effect=suspend_failure,
                    ),
                    patch.object(
                        runtime_processes,
                        "capture_supervised_processes",
                        return_value=expected,
                    ),
                    patch.object(runtime_processes.os, "killpg") as kill,
                    patch.object(
                        runtime_processes._custody,
                        "resume_process_leader",
                        side_effect=resume_failure,
                    ),
                    patch.object(runtime_processes._custody, "abort_process") as abort,
                    self.assertRaisesRegex(WebShellAcceptanceError, "launcher fence failed"),
                ):
                    runtime_processes.force_core_process_loss(launcher, expected)
                expected_kills = [] if failure_at == "suspend" else [call(101, signal.SIGKILL)]
                self.assertEqual(kill.call_args_list, expected_kills)
                abort.assert_called_once_with(launcher, label="installed Web Shell launcher")

    def test_core_signal_error_is_explicitly_unknown_and_is_never_retried(self) -> None:
        expected = runtime_processes.SupervisedProcessSet(99, 101, 102)
        launcher = SimpleNamespace(pid=99, returncode=None)
        with (
            patch.object(runtime_processes._custody, "suspend_process_leader"),
            patch.object(
                runtime_processes,
                "capture_supervised_processes",
                return_value=expected,
            ),
            patch.object(
                runtime_processes.os,
                "killpg",
                side_effect=ProcessLookupError("synthetic uncertain signal"),
            ) as kill,
            patch.object(runtime_processes._custody, "resume_process_leader") as resume,
            self.assertRaisesRegex(
                runtime_processes.CoreLossOutcomeUnknown,
                "outcome is unknown",
            ),
        ):
            runtime_processes.force_core_process_loss(launcher, expected)
        kill.assert_called_once_with(101, signal.SIGKILL)
        resume.assert_called_once_with(launcher, label="installed Web Shell launcher")

    def test_settlement_never_destructively_signals_a_recycled_group_coordinate(self) -> None:
        expected = runtime_processes.SupervisedProcessSet(99, 101, 102)

        def observe_only(group: int, signal_number: int) -> None:
            self.assertIn(group, (101, 102))
            self.assertEqual(signal_number, 0, "stored PGID received a destructive signal")

        with (
            patch.object(runtime_processes.time, "monotonic", side_effect=(0.0, 16.0)),
            patch.object(runtime_processes.time, "sleep"),
            patch.object(runtime_processes.os, "killpg", side_effect=observe_only) as kill,
            self.assertRaisesRegex(WebShellAcceptanceError, "cleanup is unproven"),
        ):
            runtime_processes.settle_supervised_processes(expected)
        self.assertEqual(kill.call_args_list, [call(101, 0), call(102, 0)])

        with (
            patch.object(runtime_processes.time, "sleep") as sleep,
            patch.object(
                runtime_processes.os,
                "killpg",
                side_effect=(
                    PermissionError(),
                    ProcessLookupError(),
                    ProcessLookupError(),
                    ProcessLookupError(),
                ),
            ) as probe,
        ):
            runtime_processes.settle_supervised_processes(expected)
        self.assertEqual(probe.call_args_list, [call(101, 0), call(102, 0)] * 2)
        sleep.assert_called_once()

        with (
            patch.object(runtime_processes.time, "monotonic", side_effect=(0.0, 16.0)),
            patch.object(runtime_processes.os, "killpg", side_effect=PermissionError()) as probe,
            self.assertRaisesRegex(WebShellAcceptanceError, "cleanup is unproven"),
        ):
            runtime_processes.settle_supervised_processes(expected)
        self.assertEqual(probe.call_args_list, [call(101, 0), call(102, 0)])


if __name__ == "__main__":
    unittest.main()
