"""Windows personal desktop custody and opt-in disposable task lifecycle."""

import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.desktop import files, runner, windows
from branespace.bootstrap.windows.custody import WindowsBootstrapBusyError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class WindowsOperationalLogicTests(unittest.TestCase):
    def setUp(self):
        self.path = Path.cwd() / "private-service" / "state.json"
        self.directory = SimpleNamespace(
            read=Mock(return_value=None), publish=Mock(), remove=Mock()
        )
        self.enterContext(
            patch.object(windows, "retained_directory", return_value=nullcontext(self.directory))
        )

    def test_task_images_use_private_native_application_reader(self):
        from branespace.app.runtime.desktop import inputs_windows

        interpreter = self.path.parent / "application/runtime/python.exe"
        executable = self.path.parent / "application/bin/BranespaceService.exe"
        with patch.object(inputs_windows, "read_bytes", return_value=b"MZfixture") as read:
            windows._require_task_inputs(interpreter, executable)
        self.assertEqual(
            read.call_args_list,
            [
                unittest.mock.call(interpreter, 16 * 1024 * 1024),
                unittest.mock.call(executable, 16 * 1024 * 1024),
            ],
        )
        for failure in (b"", b"not an executable"):
            with (
                patch.object(inputs_windows, "read_bytes", side_effect=[b"MZfixture", failure]),
                self.assertRaisesRegex(files.DesktopServiceError, "^invalid_app_bundle$"),
            ):
                windows._require_task_inputs(interpreter, executable)
        with (
            patch.object(
                inputs_windows,
                "read_bytes",
                side_effect=files.DesktopServiceError("invalid_app_bundle"),
            ) as read,
            self.assertRaisesRegex(files.DesktopServiceError, "^invalid_app_bundle$"),
        ):
            windows._require_task_inputs(interpreter, executable)
        read.assert_called_once()

    def test_existing_exact_registration_is_idempotent_but_new_bytes_need_replacement(self):
        self.directory.read.return_value = b"first"
        windows.write_bytes(self.path, b"first")
        self.directory.publish.assert_not_called()
        with self.assertRaisesRegex(files.DesktopServiceError, "^registration_changed$"):
            windows.write_bytes(self.path, b"second")
        self.directory.publish.assert_not_called()
        windows.write_bytes(self.path, b"second", replace=True)
        self.directory.publish.assert_called_once_with("state.json", b"second", 65536, replace=True)

    def test_publication_failure_does_not_retry_or_claim_success(self):
        self.directory.publish.side_effect = CoreStorageUnavailable("private details")
        with self.assertRaisesRegex(files.DesktopServiceError, "^unsafe_service_file$"):
            windows.write_bytes(self.path, b"new")
        self.directory.publish.assert_called_once_with("state.json", b"new", 65536, replace=False)
        for raw in (b"", b"x" * 65537):
            with self.assertRaisesRegex(files.DesktopServiceError, "^invalid_service_file$"):
                windows.write_bytes(self.path, raw)
        self.assertEqual(self.directory.publish.call_count, 1)

    def test_absence_does_not_hide_rejected_existing_files(self):
        with self.assertRaises(FileNotFoundError):
            windows.read_bytes(self.path)
        missing = CoreStorageUnavailable("closed")
        missing.__cause__ = FileNotFoundError("private path")
        for method in (windows.read_bytes, windows.private_directory):
            with (
                patch.object(windows, "retained_directory", side_effect=missing),
                self.assertRaises(FileNotFoundError),
            ):
                method(self.path)
            for error in (CoreStorageUnavailable("private details"), OSError("native failure")):
                with (
                    patch.object(windows, "retained_directory", side_effect=error),
                    self.assertRaisesRegex(files.DesktopServiceError, "^unsafe_service_"),
                ):
                    method(self.path)

    def test_removal_uses_retained_native_custody_and_does_not_retry_unknown_effect(self):
        windows.remove_file(self.path)
        self.directory.remove.assert_called_once_with("state.json", 65536)
        self.directory.remove.reset_mock()
        self.directory.remove.side_effect = CoreStorageUnavailable("uncertain disposition")
        with self.assertRaisesRegex(files.DesktopServiceError, "^unsafe_service_file$"):
            windows.remove_file(self.path)
        self.directory.remove.assert_called_once_with("state.json", 65536)

    def test_busy_acquisition_and_operation_failure_keep_distinct_meanings(self):
        for failure, code in (
            (WindowsBootstrapBusyError("private details"), "service_busy"),
            (CoreStorageUnavailable("private details"), "unsafe_service_file"),
        ):
            with (
                patch.object(windows, "locked_directory", side_effect=failure),
                self.assertRaisesRegex(files.DesktopServiceError, "^" + code + "$"),
                windows.locked(self.path),
            ):
                self.fail("operation entered before lock custody")
        body_error = CoreStorageUnavailable("operation outcome is unknown")
        with (
            patch.object(windows, "locked_directory", return_value=nullcontext()),
            self.assertRaises(CoreStorageUnavailable) as caught,
            windows.locked(self.path),
        ):
            raise body_error
        self.assertIs(caught.exception, body_error)

    def test_windows_dispatch_never_uses_posix_file_or_lock_primitives(self):
        with (
            patch.object(files.sys, "platform", "win32"),
            patch.object(files.os, "open", side_effect=AssertionError("POSIX path reached")),
            patch.object(windows, "private_directory") as directory,
            patch.object(windows, "read_bytes", return_value=b'{"state":"stopped"}') as read,
            patch.object(windows, "write_bytes") as write,
            patch.object(windows, "remove_file") as remove,
            patch.object(windows, "locked", return_value=nullcontext()) as lock,
        ):
            files.directory(self.path.parent, private=True, create=True)
            self.assertEqual(files.read_json(self.path), {"state": "stopped"})
            files.write_bytes(self.path, b"new", replace=True)
            files.remove_file(self.path)
            self.assertFalse(files.is_locked(self.path))
        directory.assert_called_once_with(self.path.parent, create=True)
        read.assert_called_once_with(self.path)
        write.assert_called_once_with(self.path, b"new", replace=True)
        remove.assert_called_once_with(self.path)
        lock.assert_called_once_with(self.path)


@unittest.skipUnless(os.name == "nt", "native local NTFS is required")
class WindowsOperationalNativeTests(unittest.TestCase):
    def setUp(self):
        self.parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.parent / "private service"
        files.directory(self.root, private=True, create=True)
        self.path = self.root / "state.json"

    def test_private_publication_roundtrip_and_exact_registration(self):
        files.write_bytes(self.path, b'{"state":"first"}')
        files.write_bytes(self.path, b'{"state":"first"}')
        with self.assertRaisesRegex(files.DesktopServiceError, "registration_changed"):
            files.write_bytes(self.path, b'{"state":"second"}')
        self.assertEqual(files.read_json(self.path), {"state": "first"})
        files.write_bytes(self.path, b'{"state":"second"}', replace=True)
        self.assertEqual(files.read_json(self.path), {"state": "second"})
        self.assertEqual([p.name for p in self.root.iterdir()], ["state.json"])

    def test_absence_and_invalid_json_are_distinct(self):
        for path in (self.path, self.parent / "missing parent" / "state.json"):
            with self.assertRaises(FileNotFoundError):
                files.read_bytes(path)
        for raw in (b'{"a":1,"a":2}', b"[]", b"\xff"):
            files.write_bytes(self.path, raw, replace=True)
            with self.assertRaisesRegex(files.DesktopServiceError, "invalid_service_file"):
                files.read_json(self.path)
        with self.assertRaisesRegex(files.DesktopServiceError, "invalid_service_file"):
            files.write_bytes(self.path, b"x" * 65537, replace=True)
        self.path.write_bytes(b"x" * 65537)
        with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"):
            files.read_bytes(self.path)

    def test_file_and_directory_access_are_never_silently_repaired(self):
        files.write_bytes(self.path, b"{}")
        for path in (self.path, self.root):
            command = subprocess.run(
                ["icacls.exe", str(path), "/grant", "*S-1-1-0:(R)"],
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(command.returncode, 0)
            with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_"):
                files.write_bytes(self.path, b"new", replace=True)
            with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_"):
                files.read_bytes(self.path)
        with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_path"):
            files.directory(self.root, private=True, create=True)

    def test_hardlinks_streams_and_active_writer_block_replacement(self):
        files.write_bytes(self.path, b"{}")
        alias = self.root / "alias"
        os.link(self.path, alias)
        with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"):
            files.write_bytes(self.path, b"new", replace=True)
        alias.unlink()
        stream = Path(str(self.path) + ":hidden")
        stream.write_bytes(b"inert")
        try:
            with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"):
                files.write_bytes(self.path, b"new", replace=True)
        finally:
            stream.unlink()
        with (
            self.path.open("r+b"),
            self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"),
        ):
            files.write_bytes(self.path, b"new", replace=True)
        self.assertEqual(files.read_bytes(self.path), b"{}")

    def test_removal_rejects_active_writer_hardlink_and_stream_then_removes_exact_file(self):
        sentinel = self.root / "keep.json"
        files.write_bytes(sentinel, b'{"keep":true}')
        files.remove_file(self.path)
        files.write_bytes(self.path, b"{}")
        with (
            self.path.open("r+b"),
            self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"),
        ):
            files.remove_file(self.path)
        alias = self.root / "alias"
        os.link(self.path, alias)
        with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"):
            files.remove_file(self.path)
        self.assertEqual(alias.read_bytes(), b"{}")
        alias.unlink()
        stream = Path(str(self.path) + ":hidden")
        stream.write_bytes(b"inert")
        with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"):
            files.remove_file(self.path)
        stream.unlink()
        files.remove_file(self.path)
        self.assertFalse(self.path.exists())
        self.assertEqual(files.read_bytes(sentinel), b'{"keep":true}')

    def test_removal_rejects_foreign_access_without_repairing_permissions(self):
        files.write_bytes(self.path, b"{}")
        result = subprocess.run(
            ["icacls.exe", str(self.path), "/grant", "*S-1-1-0:(R)"],
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0)
        with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"):
            files.remove_file(self.path)
        self.assertTrue(self.path.exists())

    def test_junction_ancestor_never_redirects_operational_reads(self):
        files.write_bytes(self.path, b"{}")
        alias = self.parent / "alias"
        result = subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(alias), str(self.root)],
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0)
        try:
            with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"):
                files.read_bytes(alias / "state.json")
        finally:
            alias.rmdir()

    def test_lock_excludes_other_process_and_retains_directory_and_lock_names(self):
        lock = self.root / "runner.lock"
        code = """from pathlib import Path
import sys
from branespace.bootstrap.windows.custody import locked_directory, WindowsBootstrapBusyError
try:
    with locked_directory(Path(sys.argv[1]), filename="runner.lock", exclusive=True, create=True):
        print("unexpected-acquisition")
        raise SystemExit(1)
except WindowsBootstrapBusyError:
    print("busy")
"""
        with files.locked(lock):
            self.assertTrue(files.is_locked(lock))
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-c", code, str(self.root)],
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(result.stdout.strip(), b"busy")
            for path in (lock, self.root):
                with self.assertRaises(OSError):
                    path.rename(path.with_name(path.name + "-moved"))
        self.assertFalse(files.is_locked(lock))

    def test_runner_records_settlement_and_recovery_latch_in_private_native_files(self):
        paths = SimpleNamespace(
            directory=self.root,
            state=self.path,
            update_only=self.root / "update-only.json",
            platform="win32",
        )
        application = self.root / "application"
        files.directory(application, private=True, create=True)
        selection = SimpleNamespace(
            require_runtime=Mock(), spec=object(), interpreter=application / "runtime/python.exe"
        )

        class SettledSession:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                pass

            def wait(self):
                return 0

        with (
            patch.object(runner, "load", return_value=selection),
            patch.object(runner, "start_web_shell", return_value=SettledSession()) as start,
        ):
            # The supervisor is stubbed; private application classification and
            # registration/state custody use the real Windows file interfaces.
            self.assertEqual(runner.run(paths), 0)
            state = runner.read_state(paths)
            self.assertEqual(state["state"], "stopped", state)
            self.assertEqual(runner.read_state(paths)["attempts"], [])
            start.assert_called_once()
            runner.record(paths, "needs_attention", attempts=[], reason="recovery_limit")
            self.assertEqual(runner.run(paths), 0)
            self.assertEqual(start.call_count, 1)
            self.assertEqual(runner.read_state(paths)["reason"], "recovery_limit")
        self.assertFalse(files.is_locked(self.root / "runner.lock"))


class WindowsTaskLogicTests(unittest.TestCase):
    def setUp(self):
        from branespace.app.runtime.desktop.selection import ServicePaths

        self.user = Path.cwd() / "native user"
        self.local = self.user / "local state"
        self.system = Path.cwd() / "Windows" / "System32"
        self.paths = ServicePaths(
            self.user / "instance with spaces", self.user, "win32", self.local
        )
        self.selection = SimpleNamespace(interpreter=self.user / "application/runtime/python.exe")
        self.launcher = self.user / "application/bin/BranespaceService.exe"
        self.input_check = self.enterContext(patch.object(windows, "_require_task_inputs"))
        self.agent = windows.WindowsUserTask(self.paths)
        self.enterContext(
            patch.object(
                windows, "_native_paths", return_value=(self.user, self.local, self.system)
            )
        )
        self.enterContext(patch("time.sleep"))

    def test_os_paths_and_manager_do_not_use_environment_or_posix_uid(self):
        from branespace.app.runtime.desktop import management, selection

        with (
            patch.object(selection.sys, "platform", "win32"),
            patch.object(
                selection.os, "getuid", create=True, side_effect=AssertionError("POSIX UID used")
            ),
            patch.dict(os.environ, {"USERPROFILE": "untrusted", "LOCALAPPDATA": "untrusted"}),
        ):
            paths = selection.paths_for(self.paths.home)
        self.assertEqual(paths, self.paths)
        self.assertEqual(paths.directory, self.local / "branespace/desktop" / paths.label)
        self.assertIsInstance(management.manager(paths), windows.WindowsUserTask)
        with patch.object(selection, "directory") as prepare:
            paths.prepare()
        prepare.assert_called_once_with(paths.directory, private=True, create=True)

    def test_variable_paths_are_quoted_data_and_not_powershell_source(self):
        import base64
        import json

        response = SimpleNamespace(
            returncode=0, stdout='{"registered":true,"enabled":true,"state":3,"instances":0}'
        )
        with patch.object(subprocess, "run", return_value=response) as run:
            result = windows._task_request(self.paths, "publish", self.selection)
        self.assertTrue(result["registered"])
        args, options = run.call_args
        command = args[0]
        self.assertEqual(command[0], str(self.system / "WindowsPowerShell/v1.0/powershell.exe"))
        self.assertEqual(base64.b64decode(command[-1]).decode("utf-16-le"), windows._TASK_SCRIPT)
        payload = json.loads(options["input"])
        self.assertEqual(payload["executable"], str(self.launcher))
        self.input_check.assert_called_once_with(self.selection.interpreter, self.launcher)
        self.assertEqual(payload["working_directory"], str(self.user))
        self.assertEqual(
            payload["arguments"],
            subprocess.list2cmdline(["--home", str(self.paths.home)]),
        )
        self.assertNotIn(str(self.paths.home), windows._TASK_SCRIPT)
        self.assertNotIn("-ExecutionPolicy", command)
        self.assertLess(len(subprocess.list2cmdline(command)), 32767)
        self.assertEqual(options["creationflags"], 0x08000000)
        self.assertIs(options["stderr"], subprocess.DEVNULL)

    def test_cold_publication_can_outlast_routine_scheduler_requests(self):
        def slow_scheduler(command, *, timeout, **kwargs):
            if timeout < 20:
                raise subprocess.TimeoutExpired(command, timeout)
            return SimpleNamespace(
                returncode=0, stdout='{"registered":true,"enabled":true,"state":3,"instances":0}'
            )

        with patch.object(subprocess, "run", side_effect=slow_scheduler) as run:
            self.agent.publish(self.selection)
            run.assert_called_once()
        for operation in ("inspect", "start", "cancel", "remove"):
            with (
                self.subTest(operation=operation),
                patch.object(subprocess, "run", side_effect=slow_scheduler) as run,
                self.assertRaisesRegex(files.DesktopServiceError, "^service_operation_unverified$"),
            ):
                windows._task_request(self.paths, operation, self.selection)
            run.assert_called_once()

    def test_fixed_application_layout_and_private_inputs_precede_execution(self):
        with patch.object(subprocess, "run") as run:
            for path in (
                self.user / "python.exe",
                self.user / "runtime/pythonw.exe",
                self.user / "application/elsewhere/python.exe",
                self.user / "application/runtime/../runtime/python.exe",
            ):
                with (
                    self.subTest(path=path),
                    self.assertRaisesRegex(files.DesktopServiceError, "^invalid_selection$"),
                ):
                    windows._task_request(self.paths, "publish", SimpleNamespace(interpreter=path))
            for operation in ("publish", "start"):
                self.input_check.side_effect = files.DesktopServiceError("invalid_app_bundle")
                with self.assertRaisesRegex(files.DesktopServiceError, "^invalid_app_bundle$"):
                    windows._task_request(self.paths, operation, self.selection)
        run.assert_not_called()

    def test_damaged_application_does_not_prevent_inspection_stop_or_removal(self):
        response = SimpleNamespace(
            returncode=0, stdout='{"registered":false,"enabled":false,"state":0,"instances":0}'
        )
        self.input_check.side_effect = AssertionError("Application code read during cleanup")
        for operation in ("inspect", "cancel", "remove"):
            with patch.object(subprocess, "run", return_value=response) as run:
                windows._task_request(self.paths, operation, self.selection)
            run.assert_called_once()
        self.input_check.assert_not_called()

    def test_environment_expansion_and_foreign_profile_fail_before_os_call(self):
        from dataclasses import replace

        with patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(files.DesktopServiceError, "^invalid_selection$"):
                windows._task_request(
                    replace(self.paths, home=self.user / "%OTHER%"), "publish", self.selection
                )
            with self.assertRaisesRegex(files.DesktopServiceError, "^registration_changed$"):
                windows._task_request(
                    replace(self.paths, user_home=self.user / "other"), "inspect", self.selection
                )
            with self.assertRaisesRegex(
                files.DesktopServiceError, "^service_operation_unverified$"
            ):
                windows._task_request(self.paths, "unknown", self.selection)
        run.assert_not_called()

    def test_closed_results_and_unknown_mutations_are_not_retried(self):
        import json

        invalid = [
            None,
            [],
            {"error": []},
            {"error": "private exception"},
            {"error": "registration_changed", "extra": 1},
            {"registered": False, "enabled": True, "state": 0, "instances": 0},
            {"registered": True, "enabled": True, "state": True, "instances": 0},
            {"registered": True, "enabled": True, "state": 4, "instances": 2},
        ]
        for value in invalid:
            with (
                self.subTest(value=value),
                patch.object(
                    subprocess,
                    "run",
                    return_value=SimpleNamespace(returncode=0, stdout=json.dumps(value)),
                ) as run,
                self.assertRaisesRegex(files.DesktopServiceError, "^service_operation_unverified$"),
            ):
                windows._task_request(self.paths, "start", self.selection)
            run.assert_called_once()
        for error in (OSError("private native detail"), subprocess.TimeoutExpired("native", 15)):
            for operation in ("publish", "start"):
                with (
                    self.subTest(operation=operation, error=type(error)),
                    patch.object(subprocess, "run", side_effect=error) as run,
                    self.assertRaisesRegex(
                        files.DesktopServiceError, "^service_operation_unverified$"
                    ),
                ):
                    windows._task_request(self.paths, operation, self.selection)
                run.assert_called_once()
        with (
            patch.object(
                subprocess,
                "run",
                return_value=SimpleNamespace(
                    returncode=1, stdout='{"error":"registration_changed"}'
                ),
            ),
            self.assertRaisesRegex(files.DesktopServiceError, "^registration_changed$"),
        ):
            windows._task_request(self.paths, "inspect", self.selection)

    def test_shutdown_is_sent_once_and_os_cancel_waits_for_exclusive_runner_lock(self):
        from contextlib import contextmanager

        from branespace.app.runtime.web_shell import control

        events, held = [], False

        @contextmanager
        def lock(_path):
            nonlocal held
            events.append("lock")
            if events.count("lock") < 3:
                raise files.DesktopServiceError("service_busy")
            held = True
            try:
                yield
            finally:
                held = False
                events.append("unlock")

        def request(_home, message):
            self.assertFalse(held)
            events.append(message.operation)
            return SimpleNamespace(state="ok")

        def task(operation):
            self.assertTrue(held)
            events.append(operation)
            return {"registered": True, "enabled": True, "state": 3, "instances": 0}

        with (
            patch.object(files, "locked", side_effect=lock),
            patch.object(control, "request_installed_runtime_control", side_effect=request),
            patch.object(self.agent, "_request", side_effect=task),
        ):
            self.agent.stop()
        self.assertEqual(
            events, ["lock", "status", "shutdown", "lock", "lock", "cancel", "inspect", "unlock"]
        )

    def test_lost_shutdown_reply_keeps_uncertainty_without_os_stop_or_retry(self):
        from branespace.app.runtime.web_shell import control

        with (
            patch.object(files, "locked", side_effect=files.DesktopServiceError("service_busy")),
            patch.object(
                control,
                "request_installed_runtime_control",
                side_effect=[
                    SimpleNamespace(state="ok"),
                    control.WebShellControlUnavailableError("lost reply"),
                ],
            ) as request,
            patch.object(self.agent, "_request") as task,
            self.assertRaisesRegex(files.DesktopServiceError, "^service_stop_unverified$"),
        ):
            self.agent.stop()
        self.assertEqual(
            [call.args[1].operation for call in request.call_args_list], ["status", "shutdown"]
        )
        task.assert_not_called()

    def test_stuck_startup_retries_only_readiness_then_stops_without_force_kill(self):
        from branespace.app.runtime.web_shell import control

        with (
            patch.object(files, "locked", side_effect=files.DesktopServiceError("service_busy")),
            patch.object(
                control,
                "request_installed_runtime_control",
                side_effect=control.WebShellControlUnavailableError("not ready"),
            ) as request,
            patch("time.monotonic", side_effect=[0, 1, 241]),
            patch.object(self.agent, "_request") as task,
            self.assertRaisesRegex(files.DesktopServiceError, "^service_stop_unverified$"),
        ):
            self.agent.stop()
        self.assertEqual(
            [call.args[1].operation for call in request.call_args_list], ["status", "status"]
        )
        task.assert_not_called()

    def test_cancel_timeout_does_not_replay_mutation(self):
        with (
            patch.object(files, "locked", return_value=nullcontext()),
            patch.object(
                self.agent,
                "_request",
                side_effect=files.DesktopServiceError("service_operation_unverified"),
            ) as task,
            self.assertRaisesRegex(files.DesktopServiceError, "^service_operation_unverified$"),
        ):
            self.agent.stop()
        task.assert_called_once_with("cancel")

    def test_os_stop_acceptance_still_requires_observed_settlement(self):
        with (
            patch.object(files, "locked", return_value=nullcontext()),
            patch.object(self.agent, "_request", return_value={"state": 4, "instances": 1}) as task,
            patch("time.monotonic", side_effect=[0, 241]),
            self.assertRaisesRegex(files.DesktopServiceError, "^service_stop_unverified$"),
        ):
            self.agent.stop()
        self.assertEqual([call.args[0] for call in task.call_args_list], ["cancel", "inspect"])

    def test_removal_requires_observed_absence(self):
        with (
            patch.object(self.agent, "_request", return_value={"registered": True}) as task,
            self.assertRaisesRegex(files.DesktopServiceError, "^service_operation_unverified$"),
        ):
            self.agent.remove()
        task.assert_called_once_with("remove")


@unittest.skipUnless(
    os.name == "nt" and os.environ.get("BRANESPACE_TEST_WINDOWS_TASKS") == "1",
    "explicit disposable Task Scheduler probe is required",
)
class WindowsTaskNativeTests(unittest.TestCase):
    def setUp(self):
        from branespace.app.runtime.desktop.selection import paths_for

        self.parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.paths = paths_for(self.parent / "unused instance")
        self.app = self.parent / "application"
        for directory in (self.app / "runtime", self.app / "bin"):
            windows.private_directory(directory, create=True)
        from branespace.bootstrap.windows.custody import private_directory

        for directory, leaf in (("runtime", "python.exe"), ("bin", "BranespaceService.exe")):
            with private_directory(self.app / directory) as retained:
                retained.publish(leaf, Path(sys.executable).read_bytes(), 16 * 1024 * 1024)
        self.selection = SimpleNamespace(interpreter=self.app / "runtime/python.exe")
        self.assertEqual(self.paths.platform, "win32")
        self.assertFalse(windows._task_request(self.paths, "inspect", self.selection)["registered"])
        self.addCleanup(self.cleanup_task)

    def cleanup_task(self):
        # Only this unique disposable task is removed, including after a failed
        # verification. No task execution or database preparation occurs here.
        script = r"""$ErrorActionPreference='Stop'
$name=[Console]::In.ReadToEnd(); $s=New-Object -ComObject 'Schedule.Service'; $s.Connect()
$f=$s.GetFolder('\'); $t=$null
try {$t=$f.GetTask($name)} catch {
  $e=$_.Exception; while($null -ne $e.InnerException){$e=$e.InnerException}
  if($e.HResult -ne -2147024894){throw}
}
if($null -ne $t){
  if($t.State -in @(2,4)){throw 'Test task unexpectedly active'}
  foreach($r in $s.GetRunningTasks(1)){if($r.Path -ceq $t.Path){throw 'Test task unexpectedly running'}}
  $f.DeleteTask($name,0)
}
"""
        result = self.script(script)
        self.assertEqual(result.returncode, 0, result.stderr)

    def script(self, code, *, input_value=None):
        import base64

        _user, _local, system = windows._native_paths()
        return subprocess.run(
            [
                str(system / "WindowsPowerShell/v1.0/powershell.exe"),
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-EncodedCommand",
                base64.b64encode(code.encode("utf-16-le")).decode("ascii"),
            ],
            input=self.paths.label if input_value is None else input_value,
            capture_output=True,
            encoding="utf-8",
            timeout=15,
            creationflags=0x08000000,
        )

    def test_hidden_running_task_is_counted_and_cannot_be_started_or_removed_again(self):
        import json
        import time

        # A bounded inert GUI-subsystem executable exercises Task Scheduler itself;
        # it creates no Core, Shell, installation, browser session or database.
        source = r"""
using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
public static class BranespaceTaskFixture {
  public static int Main(string[] args) {
    if (args.Length != 2 || args[0] != "--home") return 2;
    File.WriteAllText(args[1] + ".ready", "ready");
    var clock = Stopwatch.StartNew();
    while (!File.Exists(args[1] + ".stop") && clock.Elapsed.TotalSeconds < 45) Thread.Sleep(100);
    return File.Exists(args[1] + ".stop") ? 0 : 3;
  }
}
"""
        compiled = self.parent / "inert-task.exe"
        result = self.script(
            r"""$ErrorActionPreference='Stop'
$request=[Console]::In.ReadToEnd()|ConvertFrom-Json
Add-Type -TypeDefinition $request.source -OutputAssembly $request.output -OutputType WindowsApplication
""",
            input_value=json.dumps({"source": source, "output": str(compiled)}),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        from branespace.bootstrap.windows.custody import private_directory

        with private_directory(self.app / "bin") as retained:
            retained.publish(
                "BranespaceService.exe", compiled.read_bytes(), 16 * 1024 * 1024, replace=True
            )
        ready, stop = Path(str(self.paths.home) + ".ready"), Path(str(self.paths.home) + ".stop")
        windows._task_request(self.paths, "publish", self.selection)
        try:
            windows._task_request(self.paths, "start", self.selection)
            deadline = time.monotonic() + 15
            while not ready.exists():
                self.assertLess(time.monotonic(), deadline, "Inert task did not start")
                time.sleep(0.1)
            observed = windows._task_request(self.paths, "inspect", self.selection)
            self.assertEqual((observed["state"], observed["instances"]), (4, 1))
            for operation, code in (
                ("start", "service_start_unverified"),
                ("remove", "service_stop_unverified"),
            ):
                with (
                    self.subTest(operation=operation),
                    self.assertRaisesRegex(files.DesktopServiceError, "^" + code + "$"),
                ):
                    windows._task_request(self.paths, operation, self.selection)
        finally:
            stop.write_text("stop")
            deadline = time.monotonic() + 60
            while True:
                observed = windows._task_request(self.paths, "inspect", self.selection)
                if observed["state"] not in {2, 4} and observed["instances"] == 0:
                    break
                self.assertLess(time.monotonic(), deadline, "Inert task did not settle")
                time.sleep(0.1)
        self.assertFalse(self.paths.home.exists())
        self.assertFalse(windows._task_request(self.paths, "remove", self.selection)["registered"])

    def test_registration_is_exact_idempotent_and_removes_without_touching_instance(self):
        task = windows.WindowsUserTask(self.paths)
        task.require_absent(self.selection)
        original = windows._task_request(self.paths, "publish", self.selection)
        with self.assertRaisesRegex(files.DesktopServiceError, "^registration_changed$"):
            task.require_absent(self.selection)
        self.assertTrue(original["registered"])
        self.assertTrue(original["enabled"])
        self.assertEqual(original["instances"], 0)
        self.assertEqual(windows._task_request(self.paths, "publish", self.selection), original)
        changed = SimpleNamespace(interpreter=self.parent / "other/runtime/python.exe")
        with self.assertRaisesRegex(files.DesktopServiceError, "^registration_changed$"):
            windows._task_request(self.paths, "inspect", changed)
        self.assertEqual(windows._task_request(self.paths, "inspect", self.selection), original)
        windows._task_request(self.paths, "cancel", self.selection)
        removed = windows._task_request(self.paths, "remove", self.selection)
        self.assertFalse(removed["registered"])
        self.assertFalse(self.paths.home.exists())
        self.assertFalse(self.paths.directory.exists())

    def test_changed_definition_is_not_overwritten_started_or_stopped(self):
        windows._task_request(self.paths, "publish", self.selection)
        result = self.script(r"""$ErrorActionPreference='Stop'
$name=[Console]::In.ReadToEnd(); $s=New-Object -ComObject 'Schedule.Service'; $s.Connect()
$f=$s.GetFolder('\'); $t=$f.GetTask($name); $d=$t.Definition
$d.RegistrationInfo.Description='Altered disposable test definition'
$owner=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$null=$f.RegisterTaskDefinition($name,$d,20,$owner,$null,3,$t.GetSecurityDescriptor(5))
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_changed_task_refused()

    def assert_changed_task_refused(self):
        with self.assertRaisesRegex(files.DesktopServiceError, "^registration_changed$"):
            windows.WindowsUserTask(self.paths).require_absent(self.selection)
        for operation in ("inspect", "publish", "start", "cancel", "remove"):
            with (
                self.subTest(operation=operation),
                self.assertRaisesRegex(files.DesktopServiceError, "^registration_changed$"),
            ):
                windows._task_request(self.paths, operation, self.selection)
        self.assertFalse(self.paths.home.exists())

    def test_changed_action_is_not_overwritten_started_or_stopped(self):
        windows._task_request(self.paths, "publish", self.selection)
        result = self.script(r"""$ErrorActionPreference='Stop'
$name=[Console]::In.ReadToEnd(); $s=New-Object -ComObject 'Schedule.Service'; $s.Connect()
$f=$s.GetFolder('\'); $t=$f.GetTask($name); $d=$t.Definition
$d.Actions.Item(1).Arguments+=' --unexpected'
$owner=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$null=$f.RegisterTaskDefinition($name,$d,20,$owner,$null,3,$t.GetSecurityDescriptor(5))
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_changed_task_refused()

    def test_extra_owner_ace_is_rejected_without_repairing_task_security(self):
        windows._task_request(self.paths, "publish", self.selection)
        result = self.script(r"""$ErrorActionPreference='Stop'
$name=[Console]::In.ReadToEnd(); $s=New-Object -ComObject 'Schedule.Service'; $s.Connect()
$f=$s.GetFolder('\'); $t=$f.GetTask($name)
$owner=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
# Redundant read access for the same owner widens no authority, but must fail
# the exact three-entry ACL check. The original definition is unchanged.
$security='O:'+$owner+'D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;'+$owner+')(A;;FR;;;'+$owner+')'
$t.SetSecurityDescriptor($security,16)
$security=[Security.AccessControl.RawSecurityDescriptor]::new($t.GetSecurityDescriptor(5))
if ($security.DiscretionaryAcl.Count -ne 4) {throw 'Test ACL not changed'}
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_changed_task_refused()
        result = self.script(r"""$ErrorActionPreference='Stop'
$name=[Console]::In.ReadToEnd(); $s=New-Object -ComObject 'Schedule.Service'; $s.Connect()
$t=$s.GetFolder('\').GetTask($name)
$security=[Security.AccessControl.RawSecurityDescriptor]::new($t.GetSecurityDescriptor(5))
if ($security.DiscretionaryAcl.Count -ne 4) {throw 'Task ACL was repaired'}
""")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_disabled_registration_remains_inspectable_and_cannot_be_started(self):
        windows._task_request(self.paths, "publish", self.selection)
        result = self.script(r"""$ErrorActionPreference='Stop'
$name=[Console]::In.ReadToEnd(); $s=New-Object -ComObject 'Schedule.Service'; $s.Connect()
$t=$s.GetFolder('\').GetTask($name); $t.Enabled=$false
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        observed = windows._task_request(self.paths, "inspect", self.selection)
        self.assertTrue(observed["registered"])
        self.assertFalse(observed["enabled"])
        self.assertEqual(observed["instances"], 0)
        with self.assertRaisesRegex(files.DesktopServiceError, "^service_start_unverified$"):
            windows._task_request(self.paths, "start", self.selection)
        self.assertFalse(windows._task_request(self.paths, "remove", self.selection)["registered"])
        self.assertFalse(self.paths.home.exists())


class WindowsSharedRegistrationClientTests(unittest.TestCase):
    def setUp(self):
        from branespace.app.runtime.custody import registrations
        from branespace.app.runtime.desktop import inputs_windows
        from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths
        from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec

        self.registrations, self.inputs = registrations, inputs_windows
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.user, self.local = self.root / "user", self.root / "local"
        self.system, self.app = self.root / "Windows/System32", self.root / "shared"
        self.paths = ServicePaths(self.user / "instance", self.user, "win32", self.local)
        self.selection = DesktopSelection(
            WebShellLaunchSpec(
                compatibility_record_path=self.app / "release/record.json",
                expected_compatibility_record_sha256="sha256:" + "a" * 64,
                compatibility_lock_path=self.app / "release/lock.json",
                shell_archive_path=self.app / "release/shell.tar.gz",
                core_wheel_path=self.app / "release/core.whl",
                integration_contract_path=self.app / "release/contract.md",
                app_home=self.paths.home,
            ),
            "12345678-1234-1234-1234-123456789abc",
            self.app / "runtime/python.exe",
        )
        self.enterContext(
            patch.object(
                windows, "_native_paths", return_value=(self.user, self.local, self.system)
            )
        )
        self.shared = self.enterContext(
            patch.object(inputs_windows, "shared_directory", return_value=True)
        )
        self.enterContext(patch.object(inputs_windows, "read_bytes", return_value=b"MZfixture"))
        self.child = self.enterContext(patch.object(subprocess, "run"))
        self.sid = b"S-1-5-21-111-222-333-1001"
        self.child.return_value = self.reply(1, self.sid)

    @staticmethod
    def reply(code, body=b""):
        return subprocess.CompletedProcess([], 0, str(code).encode() + b"\n" + body)

    def client(self):
        return self.registrations.SharedPackageRegistration.for_selection(
            self.paths, self.selection
        )

    def test_private_or_unsafe_application_never_becomes_shared_inventory(self):
        self.shared.return_value = False
        self.assertIsNone(self.client())
        self.child.assert_not_called()
        self.shared.side_effect = files.DesktopServiceError("invalid_app_bundle")
        with self.assertRaisesRegex(files.DesktopServiceError, "invalid_app_bundle"):
            self.client()
        self.child.assert_not_called()

    def test_exact_native_owner_and_closed_environment_bind_content_free_records(self):
        client = self.client()
        args, options = self.child.call_args
        self.assertEqual(
            args[0],
            [str(self.app / "bin/Branespace.exe"), "--branespace-package-consumers", "owner"],
        )
        self.assertEqual(
            options["env"], {"SYSTEMROOT": str(self.system.parent), "PATH": str(self.system)}
        )
        self.assertEqual(options["cwd"], str(self.system))
        self.assertEqual(options["creationflags"], 0x08000000)
        self.assertEqual(options["input"], b"")
        raw = client._record("active")
        self.assertEqual(
            raw.splitlines()[:4],
            [
                b"branespace.windows_package_consumer.v1",
                self.sid,
                self.paths.label.encode(),
                self.selection.installation_id.encode(),
            ],
        )
        self.assertNotIn(str(self.paths.home).encode(), raw)
        self.assertNotIn(str(self.selection.interpreter).encode(), raw)
        self.assertLess(len(raw), 512)

    def test_existing_lifecycle_publishes_and_retires_exact_windows_records(self):
        client = self.client()
        self.child.reset_mock()
        preparing, active, retiring = (
            client._record(phase) for phase in ("preparing", "active", "retiring")
        )
        self.child.side_effect = [
            self.reply(2),
            self.reply(1),
            self.reply(1, preparing),
            self.reply(1),
            self.reply(1, active),
            self.reply(1, active),
            self.reply(1),
            self.reply(1, retiring),
            self.reply(1),
        ]
        client.prepare()
        client.activate()
        client.require_active()
        client.retire()
        client.remove_retired()
        bodies = [
            call.kwargs["input"]
            for call in self.child.call_args_list
            if call.args[0][2] == "change"
        ]
        self.assertEqual(bodies, [preparing, preparing + active, active + retiring, retiring])
        self.assertEqual(self.child.call_count, 9)

    def test_invalid_owner_and_uncertain_acknowledgement_do_not_retry(self):
        for reply in (
            self.reply(2),
            self.reply(1, b"account name"),
            self.reply(1, self.sid + b"\n"),
        ):
            self.child.return_value = reply
            with self.assertRaisesRegex(
                files.DesktopServiceError, "package_registration_unavailable"
            ):
                self.client()
        self.child.return_value = self.reply(1, self.sid)
        client = self.client()
        self.child.reset_mock()
        self.child.side_effect = subprocess.TimeoutExpired("fixed native fixture", 15)
        with self.assertRaisesRegex(files.DesktopServiceError, "service_operation_unverified"):
            client._change("preparing", "active")
        self.child.assert_called_once()

    def test_native_task_definition_is_bound_without_publishing_private_paths(self):
        import hashlib
        import json

        client = self.client()
        definition = windows.definition(self.paths, self.selection)
        value = json.loads(definition)
        self.assertEqual(value["parameters"]["name"], self.paths.label)
        self.assertEqual(
            value["parameters"]["executable"], str(self.app / "bin/BranespaceService.exe")
        )
        self.assertNotIn("operation", value["parameters"])
        self.assertEqual(client._facts[5], hashlib.sha256(definition).hexdigest())
        with patch.object(windows, "_TASK_DEFINITION", windows._TASK_DEFINITION + " changed"):
            self.assertNotEqual(windows.definition(self.paths, self.selection), definition)
