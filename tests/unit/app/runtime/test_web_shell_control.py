from __future__ import annotations

import ctypes as c
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellControlRequest,
    WebShellControlResult,
    bind_installed_runtime_control,
    receive_control_payload,
    request_installed_runtime_control,
    send_control_payload,
)
from branespace.app.runtime.web_shell.installed_endpoints import (
    WEB_SHELL_RUNTIME_LOCK_FILENAME,
    _acquire_installed_runtime_lock,
    _reserve_loopback_listener,
)
from branespace.app.runtime.web_shell.processes import (
    WebShellLaunchError,
    WebShellRuntimeAlreadyActiveError,
)
from branespace.app.runtime.web_shell.protocol import TrustedWebShellLaunch
from branespace.app.runtime.web_shell.windows_control import (
    WindowsControlChannel,
    WindowsControlListener,
    connect_windows_control,
)
from branespace.app.runtime.web_shell.windows_control_io import (
    IOCustody,
    Overlapped,
    WindowsControlApi,
    WindowsPipe,
)
from branespace.app.runtime.web_shell.windows_control_security import (
    Attributes,
    WindowsControlSecurity,
)
from branespace.bootstrap.windows.custody import WindowsBootstrapBusyError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

SHELL_ORIGIN = "http://127.0.0.1:49152"
REQUEST_ID = "10000000-0000-4000-8000-000000000001"
LAUNCH_ID = "10000000-0000-4000-8000-000000000002"
TRUSTED_URL = (
    f"{SHELL_ORIGIN}/#branespace_handoff={'a' * 43}&branespace_presenter_handoff={'b' * 43}"
)


@unittest.skipUnless(os.name == "posix", "Unix-domain control requires POSIX")
class WebShellControlTests(unittest.TestCase):
    def test_long_control_address_is_rejected_before_creating_the_home(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            # Count bytes, including multibyte folder names, not just characters.
            home = Path(temporary) / ("instance-" + "é" * 50)
            with self.assertRaisesRegex(WebShellControlError, "path is too long"):
                bind_installed_runtime_control(home)
            self.assertFalse(home.exists())

    def test_private_socket_round_trip_is_exact_and_secret_redacted(self) -> None:
        # A caller's TMPDIR may already exceed the Unix socket address limit.
        with tempfile.TemporaryDirectory(dir="/tmp") as temporary:
            home = Path(temporary) / "home"
            listener = bind_installed_runtime_control(home)
            self.assertEqual(stat.S_IMODE(listener.path.stat().st_mode), 0o600)
            request = WebShellControlRequest(
                request_id=REQUEST_ID,
                operation="pair",
                target_browser="safari",
            )

            def serve_once() -> None:
                connection, _ = listener.socket.accept()
                with connection:
                    observed = WebShellControlRequest.from_payload(
                        receive_control_payload(connection)
                    )
                    self.assertEqual(observed, request)
                    send_control_payload(
                        connection,
                        WebShellControlResult(
                            request_id=observed.request_id,
                            operation=observed.operation,
                            state="ok",
                            shell_origin=SHELL_ORIGIN,
                            trusted_launch=TrustedWebShellLaunch(TRUSTED_URL),
                            pairing_launch_id=LAUNCH_ID,
                            expires_at="2026-09-05T12:05:00.000000Z",
                        ).to_payload(),
                    )

            server = threading.Thread(target=serve_once)
            server.start()
            try:
                result = request_installed_runtime_control(home, request)
            finally:
                server.join(timeout=2)
                listener.close()

            self.assertEqual(result.trusted_launch.url, TRUSTED_URL)
            self.assertNotIn(TRUSTED_URL, repr(result))
            self.assertFalse(listener.path.exists())

    def test_request_shapes_cannot_turn_open_into_implicit_pairing(self) -> None:
        with self.assertRaises(WebShellControlError):
            WebShellControlRequest(
                request_id=REQUEST_ID,
                operation="open",
                target_browser="safari",
            )
        with self.assertRaises(WebShellControlError):
            WebShellControlRequest(
                request_id=REQUEST_ID,
                operation="pair",
            )
        with self.assertRaises(WebShellControlError):
            WebShellControlRequest(
                request_id=REQUEST_ID,
                operation="origin_rebind",
                confirm_origin_rebind=False,
            )

    def test_pairing_result_must_belong_to_reported_shell_origin(self) -> None:
        other_origin_url = TRUSTED_URL.replace(SHELL_ORIGIN, "http://127.0.0.1:49153")

        with self.assertRaises(WebShellControlError):
            WebShellControlResult(
                request_id=REQUEST_ID,
                operation="pair",
                state="ok",
                shell_origin=SHELL_ORIGIN,
                trusted_launch=TrustedWebShellLaunch(other_origin_url),
                pairing_launch_id=LAUNCH_ID,
                expires_at="2026-09-05T12:05:00.000000Z",
            )

    def test_control_error_codes_are_closed(self) -> None:
        with self.assertRaises(WebShellControlError):
            WebShellControlResult(
                request_id=REQUEST_ID,
                operation="pair",
                state="error",
                shell_origin=SHELL_ORIGIN,
                error_code="secret-or-stack-detail",
            )

    def test_duplicate_keys_and_noncanonical_json_are_rejected(self) -> None:
        left, right = socket.socketpair()
        try:
            raw = b'{"version":1,"version":1}'
            left.sendall(len(raw).to_bytes(4, "big") + raw)
            with self.assertRaises(WebShellControlError):
                receive_control_payload(right)
        finally:
            left.close()
            right.close()


class _NativeIOFixture:
    """Fault injection for buffer custody; this is not Windows API conformance."""

    def __init__(self, mode):
        self.mode, self.error, self.done = mode, 997, False
        self.buffers, self.freed, self.closed = {}, [], []
        self.cancelled = False
        self.api = WindowsControlApi.__new__(WindowsControlApi)
        self.api.custody = IOCustody()
        self.api.last_error = lambda: self.error
        self.api.kernel = SimpleNamespace(
            LocalAlloc=self.allocate,
            LocalFree=self.free,
            CloseHandle=self.close,
            CreateEventW=lambda *_: 99,
            ReadFile=self.start,
            WriteFile=self.start,
            WaitForSingleObject=self.wait,
            CancelIoEx=self.cancel,
            GetOverlappedResult=self.result,
        )

    def allocate(self, _, size):
        block = c.create_string_buffer(size)
        pointer = c.addressof(block)
        self.buffers[pointer] = block
        return pointer

    def free(self, pointer):
        assert not any(self.buffers[pointer].raw), "retired native memory must be cleared"
        self.freed.append(pointer)
        del self.buffers[pointer]
        return 0

    def close(self, handle):
        self.closed.append(handle)
        return True

    def start(self, handle, buffer, size, count, overlapped):
        assert count is None  # async byte counts never point to temporary Python memory
        self.buffer, self.overlapped = buffer, overlapped
        overlapped._obj.internal = 0x103
        if self.mode == "interrupted":
            raise KeyboardInterrupt
        self.error = 997
        return False

    def wait(self, event, milliseconds):
        assert 0 < milliseconds <= 30000
        if self.mode == "complete":
            self.done = True
            c.memmove(self.buffer, b"done", 4)
            return 0
        return 258

    def cancel(self, handle, overlapped):
        self.cancelled = True
        self.done = self.mode in {"cancelled", "interrupted"}
        return True

    def result(self, handle, overlapped, count, wait):
        assert wait is False
        if self.done and not self.cancelled:
            count._obj.value = 4
            return True
        self.error = 995 if self.done else 996
        return False


class WindowsControlCustodyTests(unittest.TestCase):
    def test_completed_read_frees_and_clears_the_native_allocation(self):
        native = _NativeIOFixture("complete")
        self.assertEqual(native.api.io(42, "read", 4, time.monotonic() + 1), b"done")
        self.assertFalse(native.buffers)
        self.assertEqual(native.closed, [99])
        self.assertFalse(native.cancelled)

    def test_confirmed_cancellation_releases_each_budget_slot(self):
        native = _NativeIOFixture("cancelled")
        for _ in range(12):
            with self.assertRaises(TimeoutError):
                native.api.io(42, "read", 4, time.monotonic() + 1)
        self.assertFalse(native.buffers)
        self.assertEqual(len(native.freed), 12)
        native.api.custody.require_healthy()

    def test_unsettled_cancellation_retains_native_memory_and_disables_further_io(self):
        native = _NativeIOFixture("unsettled")
        with self.assertRaises(TimeoutError):
            native.api.io(42, "read", 4, time.monotonic() + 1)
        self.assertTrue(native.cancelled)
        self.assertEqual(len(native.buffers), 1)
        # A late OS write would still address live memory, not a freed object.
        c.memmove(native.buffer, b"late", 4)
        self.assertEqual(c.string_at(native.buffer, 4), b"late")
        native.api.close(42)
        self.assertEqual(native.closed, [])
        with self.assertRaises(OSError):
            native.api.io(43, "read", 4, time.monotonic() + 1)
        self.assertEqual(len(native.buffers), 1)
        self.assertEqual(native.freed, [])

    def test_interruption_after_submission_cancels_before_freeing(self):
        native = _NativeIOFixture("interrupted")
        with self.assertRaises(KeyboardInterrupt):
            native.api.io(42, "read", 4, time.monotonic() + 1)
        self.assertTrue(native.cancelled)
        self.assertFalse(native.buffers)

    def test_close_does_not_race_an_inflight_native_operation(self):
        entered, finish = threading.Event(), threading.Event()
        closed = []

        def read(*_):
            entered.set()
            self.assertTrue(finish.wait(1))
            self.assertEqual(closed, [])
            return b"done"

        pipe = WindowsPipe(SimpleNamespace(io=read, close=closed.append), 42)
        worker = threading.Thread(target=lambda: pipe.io("read", 4, time.monotonic() + 2))
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            pipe.close()
            self.assertEqual(closed, [])
        finally:
            finish.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(closed, [42])
        pipe.close()
        with self.assertRaises(OSError):
            pipe.io("read", 4, time.monotonic() + 1)

    def test_fragments_share_one_transaction_deadline(self):
        pipe = Mock()
        pipe.io.side_effect = [b"a", b"b"]
        channel = WindowsControlChannel(pipe, deadline=1234.5)
        self.assertEqual(channel.recv(1) + channel.recv(1), b"ab")
        self.assertEqual([call.args[-1] for call in pipe.io.call_args_list], [1234.5, 1234.5])

    def test_idle_accept_timeout_does_not_disconnect_a_late_client(self):
        listener = WindowsControlListener.__new__(WindowsControlListener)
        listener.accepting = threading.Lock()
        listener.closed, listener.active = threading.Event(), threading.Event()
        listener.pipe = Mock()
        listener.pipe.io.side_effect = [TimeoutError(), 0]
        with self.assertRaises(TimeoutError):
            listener.accept()
        listener.pipe.disconnect.assert_not_called()
        listener.pipe.peer.assert_not_called()
        channel, _ = listener.accept()
        listener.pipe.peer.assert_called_once()
        self.assertTrue(listener.active.is_set())
        channel.close()

    def test_native_layout_and_allocation_budget_are_bounded(self):
        self.assertEqual(c.sizeof(Overlapped), 32)
        custody = IOCustody()
        for _ in range(8):
            custody.admit()
        with self.assertRaises(OSError):
            custody.admit()

    def test_peer_identity_rejects_foreign_changed_and_exited_processes(self):
        for mode in ("foreign", "changed", "exited"):
            with self.subTest(mode=mode):
                security = WindowsControlSecurity.__new__(WindowsControlSecurity)
                security.user = "expected-user"
                security.require_process_principal = Mock()
                security.process_user = Mock(
                    return_value="foreign-user" if mode == "foreign" else security.user
                )
                pids = iter([21, 22 if mode == "changed" else 21])

                def identify(handle, pid, pids=pids):
                    pid._obj.value = next(pids)
                    return True

                security.kernel = Mock()
                security.kernel.GetNamedPipeClientProcessId = identify
                security.kernel.OpenProcess.return_value = 35
                security.kernel.WaitForSingleObject.return_value = 0 if mode == "exited" else 258
                with self.assertRaises(OSError):
                    security.require_peer(42, server=True)
                security.kernel.CloseHandle.assert_called_once_with(35)

    def connection_api(self):
        api = WindowsControlApi.__new__(WindowsControlApi)
        api.kernel, api.security, api.custody = Mock(), Mock(), IOCustody()
        api.last_error = Mock(return_value=231)
        api.kernel.CreateFileW.side_effect = [c.c_void_p(-1).value, 42]
        api.kernel.WaitNamedPipeW.return_value = True
        return api

    def test_busy_unconnected_pipe_waits_with_original_deadline_then_verifies_peer(self):
        api = self.connection_api()
        pipe = api.client("closed-address", deadline=time.monotonic() + 1)
        self.addCleanup(pipe.close)
        self.assertEqual(api.kernel.CreateFileW.call_count, 2)
        address, milliseconds = api.kernel.WaitNamedPipeW.call_args.args
        self.assertEqual(address, "closed-address")
        self.assertTrue(0 < milliseconds <= 1000)
        api.security.inspect_descriptor.assert_called_once_with(42)
        api.security.require_peer.assert_called_once_with(42, server=False)
        api.kernel.WriteFile.assert_not_called()

    def test_access_denial_or_missing_pipe_never_waits_or_retries(self):
        for error in (5, 2):
            api = self.connection_api()
            api.last_error.return_value = error
            with self.subTest(error=error), self.assertRaises(OSError):
                api.client("closed-address", deadline=time.monotonic() + 1)
            api.kernel.CreateFileW.assert_called_once()
            api.kernel.WaitNamedPipeW.assert_not_called()
            api.security.inspect_descriptor.assert_not_called()

    def test_failed_busy_wait_does_not_attempt_another_connection(self):
        api = self.connection_api()
        api.kernel.WaitNamedPipeW.return_value = False
        api.last_error.side_effect = [231, 121]
        with self.assertRaises(TimeoutError):
            api.client("closed-address", deadline=time.monotonic() + 1)
        api.kernel.CreateFileW.assert_called_once()
        api.security.inspect_descriptor.assert_not_called()

    def test_peer_rejection_cannot_be_reclassified_as_preconnection_busy(self):
        api = self.connection_api()
        api.kernel.CreateFileW.side_effect = [42]
        api.security.require_peer.side_effect = OSError(231, "rejected peer")
        with self.assertRaises(OSError):
            api.client("closed-address", deadline=time.monotonic() + 1)
        api.kernel.CreateFileW.assert_called_once()
        api.kernel.WaitNamedPipeW.assert_not_called()
        api.kernel.CloseHandle.assert_called_once_with(42)

    def test_connection_acquired_after_deadline_closes_without_peer_or_io(self):
        api = self.connection_api()
        api.kernel.CreateFileW.side_effect = [42]
        with (
            patch(
                "branespace.app.runtime.web_shell.windows_control_io.remaining",
                side_effect=[1, TimeoutError("expired")],
            ),
            self.assertRaises(TimeoutError),
        ):
            api.client("closed-address", deadline=1)
        api.security.inspect_descriptor.assert_not_called()
        api.kernel.CloseHandle.assert_called_once_with(42)

    def test_busy_connection_race_cannot_reset_an_expired_deadline(self):
        api = self.connection_api()
        api.kernel.CreateFileW.side_effect = [c.c_void_p(-1).value] * 2
        with (
            patch(
                "branespace.app.runtime.web_shell.windows_control_io.remaining",
                side_effect=[0.1, 0.1, TimeoutError("expired")],
            ),
            self.assertRaises(TimeoutError),
        ):
            api.client("closed-address", deadline=1)
        api.kernel.CreateFileW.assert_called_once()
        api.kernel.WaitNamedPipeW.assert_called_once_with("closed-address", 100)

    def test_failed_descriptor_cleanup_closes_the_just_created_server(self):
        @contextmanager
        def descriptor():
            yield Attributes()
            raise OSError("injected descriptor cleanup failure")

        api = WindowsControlApi.__new__(WindowsControlApi)
        api.security = SimpleNamespace(descriptor=descriptor)
        api.kernel = Mock()
        api.kernel.CreateNamedPipeW.return_value = 42
        api.custody = IOCustody()
        with self.assertRaises(OSError):
            api.server("test address")
        api.kernel.CloseHandle.assert_called_once_with(42)


_WINDOWS_CLIENT = """
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from branespace.app.runtime.web_shell.control import (
    WebShellControlRequest,WebShellControlUnavailableError,request_installed_runtime_control,
    receive_control_payload,send_control_payload,
)
from branespace.app.runtime.web_shell.windows_control import connect_windows_control
home,mode=Path(sys.argv[2]),sys.argv[3]
if mode in {'oversize','partial','abandon'}:
    with connect_windows_control(home,2) as channel:
        if mode=='oversize': channel.sendall((16385).to_bytes(4,'big'))
        elif mode=='partial': channel.sendall((20).to_bytes(4,'big')+b'{')
        else: channel.sendall(b'x')
        sys.stdin.buffer.readline()
else:
    operation='pair' if mode in {'pair','lost_result'} else 'status'
    request=WebShellControlRequest(request_id='10000000-0000-4000-8000-000000000001',operation=operation,
        target_browser='edge' if operation=='pair' else '')
    try:
        result=request_installed_runtime_control(home,request,timeout_seconds=.2 if mode=='lost_result' else 2)
    except WebShellControlUnavailableError:
        assert mode in {'mismatch','lost_result'}
    else:
        assert mode!='mismatch' and result.state=='ok' and result.shell_origin=='http://127.0.0.1:49152'
        if mode=='pair':
            assert result.trusted_launch is not None and 'branespace_handoff' not in repr(result)
print('verified',flush=True)
"""


@unittest.skipUnless(os.name == "nt", "Requires native local Windows pipes and NTFS")
class WindowsNativeControlTests(unittest.TestCase):
    def setUp(self):
        # A sanitized ordinary-account launch may intentionally omit profile
        # environment variables. These are disposable fixtures, not user homes.
        self.temporary = tempfile.TemporaryDirectory(prefix="branespace-control-test-")
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name) / "home"
        self.listener = bind_installed_runtime_control(self.home)
        self.addCleanup(self.listener.close)

    def accept(self, child):
        deadline = time.monotonic() + 5
        while True:
            try:
                return self.listener.socket.accept()[0]
            except TimeoutError:
                if child.poll() is not None:
                    _, stderr = child.communicate(timeout=1)
                    self.fail(f"Client exited before connection: {stderr.decode()}")
                if time.monotonic() >= deadline:
                    raise

    def client(self, mode, *, home=None):
        child = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                _WINDOWS_CLIENT,
                str(Path(__file__).resolve().parents[4]),
                str(home or self.home),
                mode,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        def settle():
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=5)

        self.addCleanup(settle)
        return child

    def exchange(self, mode="status", *, home=None):
        child = self.client(mode, home=home)
        with self.accept(child) as channel:
            request = WebShellControlRequest.from_payload(receive_control_payload(channel))
            result = WebShellControlResult(
                request_id=LAUNCH_ID if mode == "mismatch" else request.request_id,
                operation=request.operation,
                state="ok",
                shell_origin=SHELL_ORIGIN,
                trusted_launch=TrustedWebShellLaunch(TRUSTED_URL) if mode == "pair" else None,
                pairing_launch_id=LAUNCH_ID if mode == "pair" else None,
                expires_at="2026-09-05T12:05:00.000000Z" if mode == "pair" else None,
            )
            send_control_payload(channel, result.to_payload())
        stdout, stderr = child.communicate(timeout=5)
        self.assertEqual(child.returncode, 0, stderr.decode())
        self.assertEqual(stdout.strip(), b"verified")

    def test_real_process_exchange_and_case_alias_bind_the_same_private_home(self):
        self.exchange()
        self.exchange("pair", home=Path(str(self.home).upper()))
        self.exchange("mismatch")

    def test_conflicting_server_is_refused_without_disturbing_the_first(self):
        with self.assertRaises(WebShellControlError):
            bind_installed_runtime_control(self.home)
        self.exchange()

    def test_first_instance_exclusion_with_spare_pipe_capacity(self):
        api = self.listener.pipe.api
        address = r"\\.\pipe\branespace-control-test-" + uuid4().hex
        native_create = api.kernel.CreateNamedPipeW
        omit_first_instance = False

        def create_two_instances(name, open_mode, pipe_mode, _instances, *rest):
            if omit_first_instance:
                open_mode &= ~0x00080000  # FILE_FLAG_FIRST_PIPE_INSTANCE
            return native_create(name, open_mode, pipe_mode, 2, *rest)

        with patch.object(api.kernel, "CreateNamedPipeW", create_two_instances):
            self.addCleanup(api.server(address).close)
            with self.assertRaises(OSError) as refused:
                self.addCleanup(api.server(address).close)
            self.assertEqual(refused.exception.errno, 5)  # ERROR_ACCESS_DENIED

            # The same owner can open the spare slot when only the first-instance flag changes.
            omit_first_instance = True
            self.addCleanup(api.server(address).close)

    def test_idle_cancellation_preserves_handle_count_and_listener(self):
        # Process totals must cover only this fixture, even in a long-lived owner probe.
        probe = """
import sys, unittest
sys.path.insert(0, sys.argv[1])
from tests.unit.app.runtime.test_web_shell_control import WindowsNativeControlTests
case = WindowsNativeControlTests("_check_idle_listener")
result = unittest.TextTestRunner().run(case)
if result.testsRun == 1 and not result.skipped and result.wasSuccessful():
    print("verified")
"""
        child = subprocess.run(
            [sys.executable, "-I", "-B", "-c", probe, str(Path(__file__).resolve().parents[4])],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(child.returncode, 0, child.stderr.decode(errors="replace"))
        self.assertEqual(child.stdout.strip(), b"verified", child.stderr.decode(errors="replace"))

    def _check_idle_listener(self):
        api = self.listener.pipe.api
        api.kernel.GetProcessHandleCount.argtypes = [c.c_void_p, c.POINTER(c.c_uint32)]
        api.kernel.GetProcessHandleCount.restype = c.c_int32

        def count():
            value = c.c_uint32()
            self.assertTrue(
                api.kernel.GetProcessHandleCount(api.kernel.GetCurrentProcess(), c.byref(value))
            )
            return value.value

        create, close = api.kernel.CreateEventW, api.kernel.CloseHandle
        created, closed = [], []

        def create_event(*args):
            event = create(*args)
            created.append(event)
            return event

        def close_event(handle):
            result = close(handle)
            if result:
                closed.append(handle)
            return result

        with (
            patch.object(api.kernel, "CreateEventW", create_event),
            patch.object(api.kernel, "CloseHandle", close_event),
        ):
            counts = [count()]
            for _ in range(8):
                started = time.monotonic()
                with self.assertRaises(TimeoutError) as timeout:
                    self.listener.socket.accept()
                self.assertIsNone(timeout.exception.__cause__)
                self.assertLess(time.monotonic() - started, 1.5)
                counts.append(count())
        api.custody.require_healthy()
        self.assertEqual(len(created), 8)
        self.assertTrue(closed == created, "The idle poll events did not all close in order")
        self.assertEqual(counts[-1], counts[0], counts)
        self.exchange()

    def test_oversized_partial_and_abandoned_frames_leave_the_listener_usable(self):
        for mode in ("oversize", "partial", "abandon"):
            with self.subTest(mode=mode):
                child = self.client(mode)
                with self.accept(child) as channel:
                    channel.settimeout(0.2)
                    if mode == "abandon":
                        child.stdin.write(b"close\n")
                        child.stdin.flush()
                    with self.assertRaises(WebShellControlError) as failure:
                        receive_control_payload(channel)
                    if mode == "partial":
                        self.assertIsInstance(failure.exception.__cause__, TimeoutError)
                if mode != "abandon":
                    child.stdin.write(b"close\n")
                    child.stdin.flush()
                _, stderr = child.communicate(timeout=5)
                self.assertEqual(child.returncode, 0, stderr.decode())
                self.exchange()

    def test_busy_instance_waits_boundedly_without_sending_or_replaying_request(self):
        from branespace.app.runtime.web_shell.control import WebShellControlUnavailableError

        first = self.client("abandon")
        with self.accept(first) as channel:
            channel.settimeout(2)
            self.assertEqual(channel.recv(1), b"x")
            started = time.monotonic()
            with self.assertRaises(WebShellControlUnavailableError):
                request_installed_runtime_control(
                    self.home,
                    WebShellControlRequest(request_id=REQUEST_ID, operation="status"),
                    timeout_seconds=0.2,
                )
            self.assertGreaterEqual(time.monotonic() - started, 0.1)
            self.assertLess(time.monotonic() - started, 2)
            first.stdin.write(b"close\n")
            first.stdin.flush()
            out, error = first.communicate(timeout=5)
            self.assertEqual((first.returncode, out.strip(), error), (0, b"verified", b""))
        self.exchange()

    def test_client_connecting_between_idle_polls_is_preserved(self):
        with self.assertRaises(TimeoutError):
            self.listener.accept()
        with connect_windows_control(self.home, 2) as client:
            request = WebShellControlRequest(request_id=REQUEST_ID, operation="status")
            send_control_payload(client, request.to_payload())
            channel, _ = self.listener.accept()
            with channel:
                self.assertEqual(receive_control_payload(channel), request.to_payload())
                result = WebShellControlResult(
                    request_id=REQUEST_ID, operation="status", state="ok", shell_origin=SHELL_ORIGIN
                )
                send_control_payload(channel, result.to_payload())
                self.assertEqual(receive_control_payload(client), result.to_payload())
                client.close()
        self.exchange()

    def test_nonexistent_instance_is_not_created_by_a_control_request(self):
        from branespace.app.runtime.web_shell.control import WebShellControlUnavailableError

        absent = self.home.parent / "absent"
        with self.assertRaises(WebShellControlUnavailableError):
            request_installed_runtime_control(
                absent, WebShellControlRequest(request_id=REQUEST_ID, operation="status")
            )
        self.assertFalse(absent.exists())

    def test_client_confers_only_anonymous_impersonation_authority(self):
        api = self.listener.pipe.api
        security = api.security.security
        security.ImpersonateNamedPipeClient.argtypes = [c.c_void_p]
        security.ImpersonateNamedPipeClient.restype = c.c_int32
        security.RevertToSelf.argtypes = []
        security.RevertToSelf.restype = c.c_int32
        child = self.client("status")
        with self.accept(child) as channel:
            request = WebShellControlRequest.from_payload(receive_control_payload(channel))
            if not security.ImpersonateNamedPipeClient(self.listener.pipe.handle):
                self.assertEqual(c.get_last_error(), 1368)
            else:
                try:
                    token = c.c_void_p()
                    if not security.OpenThreadToken(
                        api.kernel.GetCurrentThread(), 8, True, c.byref(token)
                    ):
                        self.assertEqual(c.get_last_error(), 1347)
                    else:
                        try:
                            level, size = c.c_uint32(), c.c_uint32()
                            self.assertTrue(
                                security.GetTokenInformation(
                                    token,
                                    9,
                                    c.byref(level),
                                    c.sizeof(level),
                                    c.byref(size),
                                )
                            )
                            self.assertEqual(level.value, 0)
                        finally:
                            api.close(token.value)
                finally:
                    self.assertTrue(security.RevertToSelf())
            api.security.require_process_principal()
            send_control_payload(
                channel,
                WebShellControlResult(
                    request_id=request.request_id,
                    operation=request.operation,
                    state="ok",
                    shell_origin=SHELL_ORIGIN,
                ).to_payload(),
            )
        _, stderr = child.communicate(timeout=5)
        self.assertEqual(child.returncode, 0, stderr.decode())

    def test_client_refuses_a_broader_pipe_descriptor_before_sending(self):
        api = self.listener.pipe.api
        security = api.security.security
        descriptor = c.c_void_p()
        address = "\\\\.\\pipe\\branespace-control-test-" + uuid4().hex
        self.assertTrue(
            security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                f"O:{api.security.user}D:P(A;;0x1f01ff;;;{api.security.user})(A;;GR;;;WD)",
                1,
                c.byref(descriptor),
                None,
            )
        )
        try:
            attributes = Attributes(c.sizeof(Attributes), descriptor, False)
            handle = api.check_handle(
                api.kernel.CreateNamedPipeW(
                    address,
                    0x40080003,
                    8,
                    1,
                    16388,
                    16388,
                    2000,
                    c.byref(attributes),
                )
            )
        finally:
            self.assertFalse(api.kernel.LocalFree(descriptor))
        try:
            with self.assertRaises(OSError):
                api.client(address, deadline=time.monotonic() + 2)
        finally:
            api.close(handle)
        self.exchange()

    def test_anonymous_user_cannot_open_the_product_pipe(self):
        from branespace.app.runtime.web_shell.windows_control import _address
        from branespace.bootstrap.windows.custody import private_directory

        api = self.listener.pipe.api
        security = api.security.security
        security.ImpersonateAnonymousToken.argtypes = [c.c_void_p]
        security.ImpersonateAnonymousToken.restype = c.c_int32
        security.RevertToSelf.argtypes = []
        security.RevertToSelf.restype = c.c_int32
        with private_directory(self.home / "config") as directory:
            address = _address(api, directory)
        self.assertTrue(security.ImpersonateAnonymousToken(api.kernel.GetCurrentThread()))
        try:
            handle = api.kernel.CreateFileW(address, 0x120003, 0, None, 3, 0x40100000, None)
            if handle != c.c_void_p(-1).value:
                api.close(handle)
                self.fail("Anonymous principal opened the product control pipe.")
            self.assertEqual(c.get_last_error(), 5)
        finally:
            self.assertTrue(security.RevertToSelf())
        self.exchange()

    def test_lost_mutation_response_is_not_retried(self):
        child = self.client("lost_result")
        with self.accept(child) as channel:
            request = WebShellControlRequest.from_payload(receive_control_payload(channel))
            self.assertEqual(request.operation, "pair")
            _, stderr = child.communicate(timeout=5)
            self.assertEqual(child.returncode, 0, stderr.decode())
        with self.assertRaises(TimeoutError):
            self.listener.socket.accept()
        self.exchange()


_LOCK_CLIENT = """
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.app.runtime.web_shell.processes import WebShellRuntimeAlreadyActiveError
home,mode=Path(sys.argv[2]),sys.argv[3]
try:
    with _acquire_installed_runtime_lock(home):
        assert mode!='busy'
        print('locked',flush=True)
        if mode=='hold': sys.stdin.buffer.readline()
except WebShellRuntimeAlreadyActiveError:
    assert mode=='busy'
    print('busy',flush=True)
"""


class InstalledEndpointCustodyTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(
            tempfile.TemporaryDirectory(
                dir=Path.home() if os.name == "nt" else None, prefix="branespace-endpoint-test-"
            )
        )
        self.home = Path(temporary).resolve() / "home"

    def command(self, mode):
        return [
            sys.executable,
            "-I",
            "-B",
            "-c",
            _LOCK_CLIENT,
            str(Path(__file__).resolve().parents[4]),
            str(self.home),
            mode,
        ]

    def test_runtime_lock_excludes_same_and_separate_processes_until_close(self):
        custody = self.enterContext(_acquire_installed_runtime_lock(self.home))
        alias = Path(str(self.home).upper()) if os.name == "nt" else self.home
        with self.assertRaises(WebShellRuntimeAlreadyActiveError):
            _acquire_installed_runtime_lock(alias)
        result = subprocess.run(self.command("busy"), capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(result.stdout.strip(), b"busy")
        with _acquire_installed_runtime_lock(self.home.parent / "other"):
            pass
        custody.close()
        custody.close()
        result = subprocess.run(self.command("free"), capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(result.stdout.strip(), b"locked")

    def test_owner_process_death_releases_the_runtime_lock(self):
        child = subprocess.Popen(
            self.command("hold"),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        def cleanup():
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=5)

        self.addCleanup(cleanup)
        lines = []
        reader = threading.Thread(target=lambda: lines.append(child.stdout.readline()), daemon=True)
        reader.start()
        reader.join(timeout=5)
        self.assertFalse(reader.is_alive(), "lock-holder readiness timed out")
        self.assertEqual(lines, [b"locked\r\n"] if os.name == "nt" else [b"locked\n"])
        with self.assertRaises(WebShellRuntimeAlreadyActiveError):
            _acquire_installed_runtime_lock(self.home)
        child.kill()  # Exact disposable Popen child; never a discovered PID.
        child.wait(timeout=5)
        with _acquire_installed_runtime_lock(self.home):
            pass

    def test_hard_linked_lock_is_refused_without_changing_its_contents(self):
        with _acquire_installed_runtime_lock(self.home):
            pass
        lock_path = self.home / "config" / WEB_SHELL_RUNTIME_LOCK_FILENAME
        os.link(lock_path, self.home / "config" / "aliased.lock")
        before = lock_path.read_bytes()
        with self.assertRaises(WebShellLaunchError) as failure:
            _acquire_installed_runtime_lock(self.home)
        self.assertNotIsInstance(failure.exception, WebShellRuntimeAlreadyActiveError)
        self.assertEqual(lock_path.read_bytes(), before)

    def test_windows_lock_distinguishes_contention_from_unverifiable_custody(self):
        from branespace.app.runtime.web_shell import installed_endpoints

        for error, busy in (
            (WindowsBootstrapBusyError("busy"), True),
            (CoreStorageUnavailable("bad"), False),
        ):
            with (
                self.subTest(busy=busy),
                patch.object(
                    installed_endpoints, "os", SimpleNamespace(name="nt", getpid=os.getpid)
                ),
                patch.object(installed_endpoints, "ensure_home", return_value=self.home),
                patch("branespace.bootstrap.windows.custody.locked_directory", side_effect=error),
                self.assertRaises(WebShellLaunchError) as failure,
            ):
                _acquire_installed_runtime_lock(self.home)
            self.assertEqual(isinstance(failure.exception, WebShellRuntimeAlreadyActiveError), busy)

    @unittest.skipUnless(os.name == "nt", "Requires Windows retained NTFS handles")
    def test_windows_lock_prevents_ancestor_and_lock_replacement(self):
        with _acquire_installed_runtime_lock(self.home):
            for path in (
                self.home,
                self.home / "config",
                self.home / "config" / WEB_SHELL_RUNTIME_LOCK_FILENAME,
            ):
                with self.subTest(path=path.name), self.assertRaises(OSError):
                    path.rename(path.with_name(path.name + "-moved"))
        with _acquire_installed_runtime_lock(self.home):
            pass

    @unittest.skipUnless(os.name == "nt", "Requires Windows exclusive socket semantics")
    def test_windows_listener_refuses_forced_reuse_and_reclaims_after_graceful_close(self):
        for reuse in (False, True):
            with (
                self.subTest(reuse=reuse),
                _reserve_loopback_listener(reuse_address=reuse) as first,
            ):
                first.settimeout(2)
                self.assertFalse(first.get_inheritable())
                self.assertEqual(first.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE), 1)
                self.assertEqual(first.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR), 0)
                first.listen(1)
                address = first.getsockname()
                with socket.socket() as contender:
                    contender.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    with self.assertRaises(OSError):
                        contender.bind(address)
                with socket.create_connection(address, timeout=2) as client:
                    accepted, _ = first.accept()
                    with accepted:
                        accepted.settimeout(2)
                        accepted.shutdown(socket.SHUT_WR)
                        self.assertEqual(client.recv(1), b"")
                        client.shutdown(socket.SHUT_WR)
                        self.assertEqual(accepted.recv(1), b"")
                first.close()
                with _reserve_loopback_listener(address[1], reuse_address=True) as replacement:
                    self.assertEqual(replacement.getsockname(), address)


if __name__ == "__main__":
    unittest.main()
