"""Portable fault injection for Windows handles; native success is separate."""

from __future__ import annotations

import ctypes as c
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from branespace.app.runtime.computer.process import _ExactChildObservation
from branespace.app.runtime.computer_windows import native
from branespace.app.runtime.computer_windows.custody import WindowsChildCustody


class FakeApi:
    def __init__(self):
        self.closed = []
        self.status = 258
        self.error = 0
        self.code = 0
        self.close_failure = None
        self.create_calls = 0
        self.interrupt_create = False

    def wait(self, handle, timeout):
        return self.status

    def last_error(self):
        return self.error

    def exit_code(self, handle, code):
        code._obj.value = self.code
        return True

    def close(self, handle):
        if handle == self.close_failure:
            return False
        self.closed.append(handle)
        return True

    def terminate_job(self, handle, code):
        self.status, self.code = 0, code
        return True

    def create_job(self, *args):
        return 31

    def set_job(self, *args):
        return True

    def environment(self):
        return {"SystemRoot": "C:\\Windows"}

    @contextmanager
    def attributes(self, *args):
        yield c.create_string_buffer(8)

    def create_process(self, *args):
        self.create_calls += 1
        info = args[-1]._obj
        info.process, info.thread, info.pid = 11, 21, 41
        if self.interrupt_create:
            raise KeyboardInterrupt("private injected post-create interruption")
        return True


def owned(api=None):
    api = FakeApi() if api is None else api
    receipt = native.WindowsProcessReceipt(api)
    receipt.info.process, receipt.info.pid, receipt.job = 11, 41, 31
    receipt.launch_succeeded = True
    custody = WindowsChildCustody()
    custody.adopt(receipt)
    return api, receipt, custody


class WindowsCustodyTests(unittest.TestCase):
    def test_signalled_handle_preserves_dword_exit_including_still_active_value(self):
        for code in (0, 9, 259, 0xFFFFFFFF):
            with self.subTest(code=code):
                api, receipt, custody = owned()
                api.status, api.code = 0, code
                state, observed = custody.observe()
                evidence = _ExactChildObservation(state, None, observed)
                self.assertEqual(observed, code)
                self.assertEqual(evidence.is_clean_exit, code == 0)
                self.assertEqual(api.closed, [31, 11])
                self.assertEqual(custody.observe(), ("EXACT_EXITED", code))

    def test_pending_handle_never_uses_exit_code_as_exit_evidence(self):
        api, _, custody = owned()
        api.exit_code = Mock(side_effect=AssertionError("must wait for signalled handle"))
        self.assertEqual(custody.observe(), ("OWNED_RUNNING", None))
        self.assertEqual(api.closed, [])

    def test_non_invalid_handle_wait_failure_retains_ownership_for_retry(self):
        api, receipt, custody = owned()
        api.status, api.error = 0xFFFFFFFF, 5
        with self.assertRaises(RuntimeError):
            custody.observe()
        self.assertEqual(custody.snapshot(), ("OWNED_RUNNING", None))
        self.assertEqual(receipt.info.process, 11)
        self.assertEqual(api.closed, [])
        api.status = 0
        self.assertEqual(custody.observe(), ("EXACT_EXITED", 0))

    def test_invalid_handle_is_permanent_loss_without_numeric_pid_fallback(self):
        api, _, custody = owned()
        api.status, api.error = 0xFFFFFFFF, 6
        with self.assertRaises(RuntimeError):
            custody.observe()
        self.assertEqual(custody.observe(), ("LOST", None))
        self.assertEqual(api.closed, [31])

    def test_close_failure_remains_nonterminal_and_resumes_exact_cleanup(self):
        api, _, custody = owned()
        api.status, api.close_failure = 0, 31
        with self.assertRaises(RuntimeError):
            custody.observe()
        state, code = custody.snapshot()
        self.assertFalse(_ExactChildObservation(state, None, code).is_terminal)
        self.assertEqual(api.closed, [])
        api.close_failure = None
        self.assertEqual(custody.observe(), ("EXACT_EXITED", 0))
        self.assertEqual(api.closed, [31, 11])

    def test_interruption_after_creation_keeps_handles_for_failed_launch_cleanup(self):
        api = FakeApi()
        api.interrupt_create = True
        with (
            patch.object(native, "WindowsProcessApi", return_value=api),
            patch.object(native, "set_socket_inheritable"),
        ):
            receipt = native.create_worker(
                ("C:\\Python\\python.exe", "-I", "-c", "pass"),
                inherited_sockets=(51, 61),
                before_create=lambda: None,
            )
        self.assertFalse(receipt.launch_succeeded)
        custody = WindowsChildCustody()
        with self.assertRaises(RuntimeError):
            custody.adopt(receipt)
        self.assertEqual(custody.snapshot()[0], "OWNED_RUNNING")
        self.assertEqual(custody.terminate(), ("EXACT_EXITED", 72))
        self.assertEqual(api.create_calls, 1)
        self.assertEqual(api.closed, [31, 21, 11])

    def test_final_prelaunch_cancellation_never_enters_create_process(self):
        api = FakeApi()
        with (
            patch.object(native, "WindowsProcessApi", return_value=api),
            patch.object(native, "set_socket_inheritable"),
            self.assertRaises(RuntimeError),
        ):
            native.create_worker(
                ("C:\\Python\\python.exe", "-I", "-c", "pass"),
                inherited_sockets=(51, 61),
                before_create=Mock(side_effect=RuntimeError("private cancelled")),
            )
        self.assertEqual(api.create_calls, 0)
        self.assertEqual(api.closed, [31])

    def test_failed_lease_cleanup_retains_already_created_child_receipt(self):
        api = FakeApi()

        @contextmanager
        def interrupted_lease(environment):
            yield environment, (71,)
            raise RuntimeError("fixture lease cleanup interrupted")

        with (
            patch.object(native, "WindowsProcessApi", return_value=api),
            patch.object(native, "set_socket_inheritable"),
            patch.object(native, "windows_application_child", interrupted_lease),
        ):
            receipt = native.create_worker(
                ("C:\\Python\\python.exe", "-I", "-c", "pass"),
                inherited_sockets=(51, 61),
                before_create=lambda: None,
            )
        self.assertFalse(receipt.launch_succeeded)
        custody = WindowsChildCustody()
        with self.assertRaises(RuntimeError):
            custody.adopt(receipt)
        self.assertEqual(custody.snapshot()[0], "OWNED_RUNNING")
        self.assertEqual(custody.terminate(), ("EXACT_EXITED", 72))
        self.assertEqual(api.create_calls, 1)
        self.assertEqual(api.closed, [31, 21, 11])
