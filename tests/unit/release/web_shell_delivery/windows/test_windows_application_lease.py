"""Native application-handle propagation; inert children, no installed instances."""

from __future__ import annotations

import ctypes as c
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.custody.application import (
    WINDOWS_LEASE_ENV,
    ApplicationCustodyError,
    _publication_checkpoint,
    _WindowsLeaseApi,
    application_child_process,
    windows_application_child,
)

_ROOT = Path(__file__).resolve().parents[5]
_CHILD = f"""
import sys, socket
sys.path.insert(0, {_ROOT.as_posix()!r})
from branespace.app.runtime.custody.application import windows_application_child
assert socket.getaddrinfo("localhost", 443)
with windows_application_child({{}}) as (environment, handles):
    assert len(handles) == 1
print('held', flush=True)
assert sys.stdin.buffer.read(1) == b'X'
"""


class WindowsLeaseContractTests(unittest.TestCase):
    def test_source_launch_does_not_adopt_caller_supplied_handle_text(self):
        original = {"Example": "retained", WINDOWS_LEASE_ENV.lower(): "44:1:2"}
        with (
            patch.dict(os.environ, {}, clear=True),
            windows_application_child(original) as (environment, handles),
        ):
            self.assertEqual(environment, {"Example": "retained"})
            self.assertEqual(handles, ())
        self.assertEqual(len(original), 2)

    def test_invalid_inherited_identity_rejects_before_native_access(self):
        for value in ("", "4:1:2:3", "-1:1:2", "4:4294967296:1", "4:1:0", "9" * 20 + ":1:2"):
            with (
                self.subTest(value=value),
                patch.dict(os.environ, {WINDOWS_LEASE_ENV: value}),
                patch("branespace.app.runtime.custody.application._WindowsLeaseApi") as api,
                self.assertRaises(ApplicationCustodyError),
                windows_application_child({}),
            ):
                self.fail("Invalid custody was admitted")
            api.assert_not_called()


class PublicationCheckpointParsingTests(unittest.TestCase):
    def setUp(self):
        self.request = b"branespace.windows_package_reservation.v1\nfixture-request\n"
        self.prefix = b"branespace.windows_application_publication.v1\n" + self.request
        self.rows = tuple(
            f"{number} 42 0 {number + 10} 0 3 7 8\n".encode() for number in (0, 1, 2, 4, 3, 5)
        )
        self.raw = self.prefix + b"".join(self.rows)

    def test_complete_zero_move_checkpoint_binds_request_and_six_distinct_objects(self):
        observed = _publication_checkpoint(self.raw, self.request)
        self.assertEqual(set(observed), set(range(6)))
        self.assertEqual(observed[3], (42, 0, 13, 0, 3, 7, 8))
        with self.assertRaises(ApplicationCustodyError):
            _publication_checkpoint(self.raw, self.request + b"foreign")

    def test_partial_advanced_and_noncanonical_journals_are_not_unmoved_proof(self):
        cases = (
            self.raw[:-1],
            self.raw + b"reserve-retained-tree\n",
            self.raw + b"\n",
            self.raw.replace(b" 42 ", b" 042 ", 1),
            self.raw.replace(b" 42 ", b" 4294967296 ", 1),
            self.raw.replace(b" 42 ", b" -1 ", 1),
            self.raw.replace(b" 42 ", b" 43 ", 1),
            self.raw.replace(b" 0 11 ", b" 0 10 "),
            self.prefix + b"".join(reversed(self.rows)),
        )
        for raw in cases:
            with self.subTest(raw=raw), self.assertRaises(ApplicationCustodyError):
                _publication_checkpoint(raw, self.request)


@unittest.skipUnless(sys.platform == "win32", "native Windows file/handle sharing")
class WindowsApplicationLeaseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.image = self.root / "inert image.exe"
        self.image.write_bytes(b"MZ" + bytes(254))
        self.api = _WindowsLeaseApi()
        self.create = c.WinDLL("kernel32", use_last_error=True).CreateFileW
        self.create.argtypes = [
            c.c_wchar_p,
            c.c_uint32,
            c.c_uint32,
            c.c_void_p,
            c.c_uint32,
            c.c_uint32,
            c.c_void_p,
        ]
        self.create.restype = c.c_void_p
        self.handle = self.open(self.image)
        self.addCleanup(self.release)
        self.identity = self.identity_for(self.handle)
        self.enterContext(patch.dict(os.environ, {WINDOWS_LEASE_ENV: self.identity}))

    def identity_for(self, handle):
        info = self.api.Information()
        self.assertTrue(self.api.info(handle, c.byref(info)))
        return f"{handle}:{info.volume}:{(info.index_high << 32) | info.index_low}"

    def open(self, path, access=0x80000000, share=1):
        handle = self.create(str(path), access, share, None, 3, 0, None)
        if handle in (None, c.c_void_p(-1).value):
            raise OSError(c.get_last_error(), "Disposable file open failed")
        return handle

    def release(self):
        if self.handle is not None:
            self.assertTrue(self.api.close(self.handle))
            self.handle = None

    def assert_held(self):
        with self.assertRaises(OSError):
            handle = self.open(self.image, access=0xC0000000, share=7)
            self.api.close(handle)

    def assert_released(self):
        handle = self.open(self.image, access=0xC0000000, share=7)
        self.assertTrue(self.api.close(handle))

    def finish(self, process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)

    def ready(self, process):
        output = queue.Queue()
        reader = threading.Thread(target=lambda: output.put(process.stdout.readline()), daemon=True)
        reader.start()
        self.assertEqual(output.get(timeout=5).rstrip(b"\r\n"), b"held")
        reader.join(1)
        self.assertFalse(reader.is_alive())

    def command(self, code=_CHILD):
        return [sys.executable, "-I", "-B", "-c", code]

    def test_reopened_handle_is_exact_scoped_and_preserves_original(self):
        os.set_handle_inheritable(self.handle, True)
        with windows_application_child({WINDOWS_LEASE_ENV: "forged"}) as (environment, handles):
            (owned,) = handles
            self.assertNotEqual(owned, self.handle)
            self.assertFalse(os.get_handle_inheritable(self.handle))
            self.assertTrue(os.get_handle_inheritable(owned))
            self.assertEqual(environment[WINDOWS_LEASE_ENV], self.identity_for(owned))
            self.release()
            self.assert_held()
        with self.assertRaises(OSError):
            os.get_handle_inheritable(owned)
        self.assert_released()

    def test_changed_and_closed_handles_cannot_adopt_a_path(self):
        handle, volume, index = self.identity.split(":")
        for identity in (
            f"{handle}:{volume}:{int(index) + 1}",
            f"{handle}:{int(volume) ^ 1}:{index}",
        ):
            with (
                patch.dict(os.environ, {WINDOWS_LEASE_ENV: identity}),
                self.assertRaises(ApplicationCustodyError),
                windows_application_child({}),
            ):
                pass
        self.release()
        with self.assertRaises(ApplicationCustodyError), windows_application_child({}):
            pass
        # Reopening the same pathname cannot restore the original held object.
        self.assert_released()

    def test_writer_conflict_is_not_repaired_or_silently_downgraded(self):
        self.release()
        self.handle = self.open(self.image, share=7)
        writer = self.open(self.image, access=0xC0000000, share=7)
        try:
            with (
                patch.dict(os.environ, {WINDOWS_LEASE_ENV: self.identity_for(self.handle)}),
                self.assertRaises(ApplicationCustodyError),
                windows_application_child({}),
            ):
                pass
            self.assertTrue(self.api.info(self.handle, c.byref(self.api.Information())))
        finally:
            self.assertTrue(self.api.close(writer))

    def test_named_stream_and_hard_link_reject_without_modifying_either(self):
        self.release()
        stream = str(self.image) + ":extra"
        Path(stream).write_bytes(b"MZ")
        for name in (stream, self.image):
            if name == self.image:
                os.link(self.image, self.root / "alias.exe")
            handle = self.open(name)
            try:
                with (
                    patch.dict(os.environ, {WINDOWS_LEASE_ENV: self.identity_for(handle)}),
                    self.assertRaises(ApplicationCustodyError),
                    windows_application_child({}),
                ):
                    pass
            finally:
                self.assertTrue(self.api.close(handle))
        self.assertEqual(Path(stream).read_bytes(), b"MZ")

    def test_plain_child_keeps_lease_after_parent_closes_its_handle(self):
        with application_child_process(dict(os.environ)) as options:
            process = subprocess.Popen(
                self.command(),
                close_fds=True,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                **options,
            )
            self.addCleanup(self.finish, process)
        self.ready(process)
        self.release()
        self.assert_held()
        _, error = process.communicate(b"X", timeout=5)
        self.assertEqual(process.returncode, 0, error)
        self.assert_released()

    def test_core_spawn_and_next_generation_keep_exact_file_custody(self):
        from branespace.app.runtime.web_shell.processes import _popen, _shell_environment

        # This uses the real Core/Shell Popen allowlist twice, not just a mocked
        # attribute list. Readiness means the final child validated its handle.
        grandchild = f"""
import sys, socket
sys.path.insert(0, {_ROOT.as_posix()!r})
from branespace.app.runtime.custody.application import windows_application_child
with windows_application_child({{}}) as (environment, handles):
    assert len(handles) == 1
channel = socket.socket(fileno=int(sys.argv[1]))
channel.sendall(b'held')
assert channel.recv(1) == b'X'
"""
        code = f"""
import sys, os, socket
sys.path.insert(0, {_ROOT.as_posix()!r})
from branespace.app.runtime.web_shell.processes import _popen, _shell_environment
from branespace.app.runtime.custody.application import WINDOWS_LEASE_ENV, _WindowsLeaseApi
from pathlib import Path
channel = socket.socket(fileno=int(sys.argv[1]))
channel.set_inheritable(False)
child = _popen({self.command(grandchild)!r} + [str(channel.fileno())],
               pass_fds=(), pass_sockets=(channel,), environment=_shell_environment(Path({str(self.root)!r})))
channel.close()
assert _WindowsLeaseApi().close(int(os.environ[WINDOWS_LEASE_ENV].split(':')[0]))
output, errors = child.communicate(timeout=5)
assert child.returncode == 0, errors
"""
        parent, peer = socket.socketpair()
        self.addCleanup(parent.close)
        self.addCleanup(peer.close)
        parent.settimeout(5)
        process = _popen(
            self.command(code) + [str(peer.fileno())],
            pass_fds=(),
            pass_sockets=(peer,),
            environment=_shell_environment(self.root),
        )
        self.addCleanup(self.finish, process)
        peer.close()
        try:
            self.assertEqual(parent.recv(4), b"held")
        except OSError, AssertionError:
            if process.poll() is None:
                process.kill()
            output, error = process.communicate(timeout=5)
            self.fail(
                f"Owned fixture exited {process.returncode}: {error.decode(errors='replace')}; {output!r}"
            )
        self.release()
        self.assert_held()
        parent.sendall(b"X")
        _, error = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 0, error)
        self.assert_released()

    def test_computer_worker_preserves_closed_environment_and_owned_receipt(self):
        from branespace.app.runtime.computer_windows.custody import WindowsChildCustody
        from branespace.app.runtime.computer_windows.native import create_worker

        parent, peer = socket.socketpair()
        live_parent, live_peer = socket.socketpair()
        for endpoint in (parent, peer, live_parent, live_peer):
            self.addCleanup(endpoint.close)
        parent.settimeout(5)
        custody = WindowsChildCustody()
        self.addCleanup(custody.terminate)
        code = f"""
import os, sys, socket
sys.path.insert(0, {_ROOT.as_posix()!r})
from branespace.app.runtime.custody.application import windows_application_child
assert 'BRANE_UNRELATED_FIXTURE' not in os.environ
with windows_application_child({{}}) as (environment, handles):
    assert len(handles) == 1
channel = socket.socket(fileno=int(sys.argv[1]))
channel.sendall(b'held')
assert channel.recv(1) == b'X'
"""
        with patch.dict(os.environ, {"BRANE_UNRELATED_FIXTURE": "must-not-propagate"}):
            receipt = create_worker(
                self.command(code) + [str(peer.fileno())],
                inherited_sockets=(peer.fileno(), live_peer.fileno()),
                before_create=lambda: None,
            )
        custody.adopt(receipt)
        peer.close()
        live_peer.close()
        self.assertEqual(parent.recv(4), b"held")
        self.release()
        self.assert_held()
        parent.sendall(b"X")
        self.assertEqual(receipt.api.wait(receipt.info.process, 5000), 0)
        self.assertEqual(custody.observe(), ("EXACT_EXITED", 0))
        self.assert_released()

    def test_failed_core_spawn_keeps_original_and_closes_temporary_lease(self):
        from branespace.app.runtime.web_shell.processes import _popen

        with self.assertRaises(OSError):
            _popen([str(self.root / "missing.exe")], pass_fds=(), environment={})
        self.assert_held()
        self.release()
        self.assert_released()
