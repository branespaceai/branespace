"""Use real Windows process groups and the limited handles returned across UAC."""

import ctypes
import os
import subprocess
import sys
import unittest
from contextlib import ExitStack
from ctypes import wintypes
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.runtime.inspection import windows_job


def _check_groups():
    # This interpreter is disposable. Its parent and other test processes keep their jobs.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    for name, result, arguments in (
        ("CreateJobObjectW", wintypes.HANDLE, (ctypes.c_void_p, wintypes.LPCWSTR)),
        ("AssignProcessToJobObject", wintypes.BOOL, (wintypes.HANDLE, wintypes.HANDLE)),
        ("GetCurrentProcess", wintypes.HANDLE, ()),
        ("CloseHandle", wintypes.BOOL, (wintypes.HANDLE,)),
        ("OpenProcess", wintypes.HANDLE, (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)),
        ("IsProcessInJob", wintypes.BOOL, (wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p)),
    ):
        function = getattr(kernel, name)
        function.argtypes, function.restype = arguments, result
    with ExitStack() as stack:

        def own(handle):
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            stack.callback(kernel.CloseHandle, handle)
            return handle

        def assign(job, process):
            if not kernel.AssignProcessToJobObject(job, process):
                raise ctypes.WinError(ctypes.get_last_error())

        def child():
            fixture = stack.enter_context(
                subprocess.Popen(
                    [sys.executable, "-I", "-c", "import sys; sys.stdin.buffer.read()"],
                    stdin=subprocess.PIPE,
                )
            )
            stack.callback(fixture.stdin.close)
            return fixture

        independent = child()
        assign(own(kernel.CreateJobObjectW(None, None)), int(independent._handle))
        desktop_job = own(kernel.CreateJobObjectW(None, None))
        assign(desktop_job, kernel.GetCurrentProcess())
        local_child = child()
        nested_child = child()
        assign(own(kernel.CreateJobObjectW(None, None)), int(nested_child._handle))

        check = unittest.TestCase()
        in_any_job = wintypes.BOOL()
        check.assertTrue(
            kernel.IsProcessInJob(int(independent._handle), None, ctypes.byref(in_any_job))
        )
        check.assertTrue(in_any_job.value)  # The old desktop rejected this independent installer.
        for fixture, outside in ((independent, True), (local_child, False), (nested_child, False)):
            check.assertEqual(windows_job.updater_is_independent(int(fixture._handle)), outside)
            sync_only = own(kernel.OpenProcess(0x00100000, False, fixture.pid))
            check.assertFalse(kernel.IsProcessInJob(sync_only, None, ctypes.byref(in_any_job)))
            check.assertEqual(windows_job.updater_is_independent(sync_only), outside)
        independent.stdin.close()
        independent.wait(timeout=5)
        check.assertFalse(windows_job.updater_is_independent(int(independent._handle)))
        check.assertIsNone(windows_job.updater_is_independent(None))


class HandoffEvidenceTests(unittest.TestCase):
    def test_live_member_exited_and_unverifiable_processes_are_distinct(self):
        check = windows_job.updater_is_independent
        kernel = Mock()
        with (
            patch.object(ctypes, "WinDLL", create=True, return_value=kernel),
            patch.object(windows_job, "_process_ids", return_value=[101]),
        ):
            self.assertIsNone(check(None))
            kernel.WaitForSingleObject.return_value = 0
            self.assertIs(check(7), False)
            kernel.WaitForSingleObject.return_value = 0xFFFFFFFF
            self.assertIsNone(check(7))
            kernel.WaitForSingleObject.return_value = 258
            kernel.GetProcessId.return_value = 101
            self.assertIs(check(7), False)
            kernel.GetProcessId.return_value = 102
            self.assertIs(check(7), True)
            kernel.GetProcessId.return_value = 0
            kernel.OpenProcess.return_value = 8
            with (
                patch.object(ctypes, "set_last_error", create=True) as clear,
                patch.object(ctypes, "get_last_error", create=True, return_value=0) as error,
            ):
                kernel.CompareObjectHandles.return_value = False
                self.assertIsNone(check(7))
                clear.assert_called_once_with(0)
                error.return_value = 1656
                self.assertIs(check(7), True)
                kernel.CompareObjectHandles.return_value = True
                self.assertIs(check(7), False)
            self.assertEqual(kernel.CloseHandle.call_count, 3)


@unittest.skipUnless(os.name == "nt", "Windows native job objects")
class WindowsUpdateHandoffTests(unittest.TestCase):
    def test_only_a_live_installer_outside_the_desktop_job_can_take_over(self):
        # Use the same module the test runner imported, including in an installed-wheel run.
        module_root = Path(windows_job.__file__).resolve().parents[4]
        main = "import runpy, sys; sys.path.insert(0, sys.argv[1]); runpy.run_path(sys.argv[2])['_check_groups']()"
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                main,
                str(module_root),
                str(Path(__file__).resolve()),
            ],
            check=True,
            timeout=30,
        )
