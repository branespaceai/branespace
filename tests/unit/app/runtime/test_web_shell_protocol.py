from __future__ import annotations

import http.client
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.web_shell.processes import (
    WebShellLaunchError,
    _adopt_windows_child_pipes,
    _pipe_argument,
    _popen,
    _shell_environment,
)
from branespace.app.runtime.web_shell.protocol import (
    TrustedWebShellLaunch,
    WebShellCoreReady,
    WebShellCoreReadyV2,
    WebShellProtocolError,
    receive_core_ready_frame,
    receive_core_ready_v2_frame,
    receive_shell_ready_frame,
    send_core_ready_frame,
    send_core_ready_v2_frame,
    send_shell_ready_frame,
    start_parent_death_watcher,
)

SHELL_ORIGIN = "http://127.0.0.1:49152"
CORE_ORIGIN = "http://127.0.0.1:49153"
TRUSTED_URL = (
    f"{SHELL_ORIGIN}/#branespace_handoff={'a' * 43}&branespace_presenter_handoff={'b' * 43}"
)


class WebShellProtocolTests(unittest.TestCase):
    def test_slow_partial_frame_uses_one_absolute_deadline(self):
        read_fd, write_fd = os.pipe()
        stopped = threading.Event()

        def trickle():
            try:
                for value in struct.pack(">I", 100) + b"x" * 100:
                    if stopped.wait(0.005):
                        return
                    os.write(write_fd, bytes([value]))
            except OSError:
                pass
            finally:
                os.close(write_fd)

        thread = threading.Thread(target=trickle, daemon=True)
        thread.start()
        started = time.monotonic()
        try:
            with self.assertRaisesRegex(WebShellProtocolError, "timed out"):
                receive_shell_ready_frame(
                    read_fd, expected_shell_origin=SHELL_ORIGIN, timeout_seconds=0.06
                )
        finally:
            stopped.set()
            thread.join(1)
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertFalse(thread.is_alive())

    @unittest.skipUnless(os.name == "nt", "Windows nonblocking pipe writes")
    def test_full_windows_ready_pipe_expires_and_releases_writer(self):
        from branespace.app.runtime.web_shell import protocol

        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        os.set_blocking(write_fd, False)
        for _ in range(1024):
            try:
                if os.write(write_fd, b"x" * 1024) == 0:
                    break
            except BlockingIOError:
                break
        else:
            self.fail("could not fill disposable pipe")
        with (
            patch.object(protocol.time, "monotonic", side_effect=[0.0, 0.0, 6.0]),
            self.assertRaisesRegex(WebShellProtocolError, "timed out"),
        ):
            send_shell_ready_frame(write_fd, shell_origin=SHELL_ORIGIN)
        with self.assertRaises(OSError):
            os.fstat(write_fd)

    def test_v2_core_ready_makes_initial_pairing_explicit_and_optional(self) -> None:
        for launch in (TrustedWebShellLaunch(TRUSTED_URL), None):
            with self.subTest(initial_launch=launch is not None):
                read_descriptor, write_descriptor = os.pipe()
                send_core_ready_v2_frame(
                    write_descriptor,
                    WebShellCoreReadyV2(
                        core_origin=CORE_ORIGIN,
                        initial_trusted_launch=launch,
                    ),
                )

                observed = receive_core_ready_v2_frame(
                    read_descriptor,
                    shell_origin=SHELL_ORIGIN,
                    timeout_seconds=1.0,
                )

                self.assertEqual(observed.core_origin, CORE_ORIGIN)
                self.assertEqual(
                    None
                    if observed.initial_trusted_launch is None
                    else observed.initial_trusted_launch.url,
                    None if launch is None else launch.url,
                )
                self.assertNotIn(TRUSTED_URL, repr(observed))

    def test_core_ready_round_trip_and_repr_never_disclose_launch(self) -> None:
        read_descriptor, write_descriptor = os.pipe()
        ready = WebShellCoreReady(
            core_origin=CORE_ORIGIN,
            trusted_launch=TrustedWebShellLaunch(TRUSTED_URL),
        )

        send_core_ready_frame(write_descriptor, ready)
        observed = receive_core_ready_frame(
            read_descriptor,
            shell_origin=SHELL_ORIGIN,
            timeout_seconds=1.0,
        )

        self.assertEqual(observed.core_origin, CORE_ORIGIN)
        self.assertEqual(observed.trusted_launch.url, TRUSTED_URL)
        self.assertNotIn(TRUSTED_URL, repr(ready))
        self.assertNotIn(TRUSTED_URL, repr(observed))
        self.assertNotIn(TRUSTED_URL, repr(observed.trusted_launch))

    def test_shell_ready_round_trip_requires_reserved_origin(self) -> None:
        read_descriptor, write_descriptor = os.pipe()
        send_shell_ready_frame(write_descriptor, shell_origin=SHELL_ORIGIN)

        observed = receive_shell_ready_frame(
            read_descriptor,
            expected_shell_origin=SHELL_ORIGIN,
            timeout_seconds=1.0,
        )

        self.assertEqual(observed.shell_origin, SHELL_ORIGIN)

        read_descriptor, write_descriptor = os.pipe()
        send_shell_ready_frame(write_descriptor, shell_origin=SHELL_ORIGIN)
        with self.assertRaisesRegex(WebShellProtocolError, "reserved listener"):
            receive_shell_ready_frame(
                read_descriptor,
                expected_shell_origin="http://127.0.0.1:49154",
                timeout_seconds=1.0,
            )

    def test_wrong_trusted_origin_is_content_free(self) -> None:
        read_descriptor, write_descriptor = os.pipe()
        send_core_ready_frame(
            write_descriptor,
            WebShellCoreReady(
                core_origin=CORE_ORIGIN,
                trusted_launch=TrustedWebShellLaunch(TRUSTED_URL),
            ),
        )

        with self.assertRaises(WebShellProtocolError) as raised:
            receive_core_ready_frame(
                read_descriptor,
                shell_origin="http://127.0.0.1:49154",
                timeout_seconds=1.0,
            )

        self.assertNotIn(TRUSTED_URL, str(raised.exception))
        self.assertNotIn("a" * 43, str(raised.exception))

    def test_trusted_launch_requires_exact_distinct_handoff_fragment(self) -> None:
        invalid_urls = (
            f"{SHELL_ORIGIN}/#branespace_handoff={'a' * 43}",
            TRUSTED_URL + "&extra=value",
            (
                f"{SHELL_ORIGIN}/#branespace_handoff={'a' * 43}"
                f"&branespace_presenter_handoff={'a' * 43}"
            ),
            TRUSTED_URL.replace("a" * 43, "percent%20encoded"),
        )
        for invalid_url in invalid_urls:
            with self.subTest(url=invalid_url[:40]):
                read_descriptor, write_descriptor = os.pipe()
                with self.assertRaises(WebShellProtocolError):
                    send_core_ready_frame(
                        write_descriptor,
                        WebShellCoreReady(
                            core_origin=CORE_ORIGIN,
                            trusted_launch=TrustedWebShellLaunch(invalid_url),
                        ),
                    )
                os.close(read_descriptor)

    def test_duplicate_noncanonical_trailing_and_oversized_frames_fail(self) -> None:
        cases = (
            b'{"schema_id":"first","schema_id":"second"}',
            json.dumps(
                {
                    "schema_id": "branespace.web_shell_server_ready.v1",
                    "shell_origin": SHELL_ORIGIN,
                },
                indent=2,
            ).encode(),
        )
        for payload in cases:
            with self.subTest(payload=payload[:20]):
                read_descriptor, write_descriptor = os.pipe()
                os.write(write_descriptor, struct.pack(">I", len(payload)) + payload)
                os.close(write_descriptor)
                with self.assertRaises(WebShellProtocolError):
                    receive_shell_ready_frame(
                        read_descriptor,
                        expected_shell_origin=SHELL_ORIGIN,
                        timeout_seconds=1.0,
                    )

        read_descriptor, write_descriptor = os.pipe()
        os.write(write_descriptor, struct.pack(">I", 20_000))
        os.close(write_descriptor)
        with self.assertRaisesRegex(WebShellProtocolError, "size"):
            receive_shell_ready_frame(
                read_descriptor,
                expected_shell_origin=SHELL_ORIGIN,
                timeout_seconds=1.0,
            )

        payload = (
            b'{"schema_id":"branespace.web_shell_server_ready.v1",'
            b'"shell_origin":"http://127.0.0.1:49152"}'
        )
        read_descriptor, write_descriptor = os.pipe()
        os.write(write_descriptor, struct.pack(">I", len(payload)) + payload + b"x")
        os.close(write_descriptor)
        with self.assertRaisesRegex(WebShellProtocolError, "trailing"):
            receive_shell_ready_frame(
                read_descriptor,
                expected_shell_origin=SHELL_ORIGIN,
                timeout_seconds=1.0,
            )

    def test_truncated_and_timeout_frames_are_bounded(self) -> None:
        read_descriptor, write_descriptor = os.pipe()
        os.write(write_descriptor, struct.pack(">I", 8) + b"short")
        os.close(write_descriptor)
        with self.assertRaisesRegex(WebShellProtocolError, "ended early"):
            receive_shell_ready_frame(
                read_descriptor,
                expected_shell_origin=SHELL_ORIGIN,
                timeout_seconds=1.0,
            )

        read_descriptor, write_descriptor = os.pipe()
        try:
            with self.assertRaisesRegex(WebShellProtocolError, "timed out"):
                receive_shell_ready_frame(
                    read_descriptor,
                    expected_shell_origin=SHELL_ORIGIN,
                    timeout_seconds=0.01,
                )
        finally:
            os.close(write_descriptor)

    def test_parent_death_watcher_uses_pipe_eof(self) -> None:
        read_descriptor, write_descriptor = os.pipe()
        requested = threading.Event()
        thread = start_parent_death_watcher(
            read_descriptor,
            request_shutdown=requested.set,
            thread_name="web-shell-protocol-test",
        )

        self.assertFalse(requested.wait(0.02))
        os.close(write_descriptor)
        self.assertTrue(requested.wait(1.0))
        thread.join(1.0)
        self.assertFalse(thread.is_alive())

        read_descriptor, write_descriptor = os.pipe()
        requested = threading.Event()
        thread = start_parent_death_watcher(
            read_descriptor,
            request_shutdown=requested.set,
            thread_name="web-shell-protocol-data-test",
        )
        os.write(write_descriptor, b"unexpected")
        self.assertTrue(requested.wait(1.0))
        os.close(write_descriptor)
        thread.join(1.0)


_INHERITED_CHILD = r"""
import json,os,socket,sys,threading
from types import SimpleNamespace
sys.path.insert(0,sys.argv[1])
from branespace.app.runtime.web_shell.processes import _adopt_windows_child_pipes
from branespace.app.runtime.web_shell.protocol import send_shell_ready_frame,start_parent_death_watcher
listen,ready,death,control,extra,extra_device,extra_inode,expect_extra=map(int,sys.argv[2:])
args=SimpleNamespace(ready_fd=ready,parent_death_fd=death)
if os.name=='nt':
    _adopt_windows_child_pipes(args,sockets=(listen,control))
listener=socket.socket(fileno=listen)
channel=socket.socket(fileno=control)
listener.set_inheritable(False);channel.set_inheritable(False)
for fd in (args.ready_fd,args.parent_death_fd): os.set_inheritable(fd,False)
# A numeric handle may be reused by child initialization. Compare the original
# temporary file's identity, never mere handle validity. Duplicate an observed
# Windows handle before CRT adoption so the probe cannot close a different role.
inherited=False
try:
    if os.name=='nt':
        import ctypes,msvcrt
        from ctypes import wintypes
        native=ctypes.WinDLL('kernel32',use_last_error=True)
        native.GetCurrentProcess.restype=wintypes.HANDLE
        native.DuplicateHandle.argtypes=[wintypes.HANDLE,wintypes.HANDLE,wintypes.HANDLE,
            ctypes.POINTER(wintypes.HANDLE),wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        native.DuplicateHandle.restype=wintypes.BOOL
        native.CloseHandle.argtypes=[wintypes.HANDLE]
        native.CloseHandle.restype=wintypes.BOOL
        current=native.GetCurrentProcess();duplicate=wintypes.HANDLE()
        if not native.DuplicateHandle(current,extra,current,ctypes.byref(duplicate),0,False,2):
            raise ctypes.WinError(ctypes.get_last_error())
        try: descriptor=msvcrt.open_osfhandle(duplicate.value,os.O_RDONLY|os.O_BINARY)
        except BaseException:
            native.CloseHandle(duplicate);raise
        try: facts=os.fstat(descriptor)
        finally: os.close(descriptor)
    else: facts=os.fstat(extra)
    inherited=(facts.st_dev,facts.st_ino)==(extra_device,extra_inode)
except OSError: pass
assert inherited==bool(expect_extra),'unrelated file inheritance differs'
assert not listener.get_inheritable() and not channel.get_inheritable()
listener.listen(1)
send_shell_ready_frame(args.ready_fd,shell_origin='http://127.0.0.1:'+str(listener.getsockname()[1]))
channel.settimeout(2);assert channel.recv(4)==b'ping';channel.sendall(b'pong')
listener.settimeout(2);connection,_=listener.accept()
with connection:
    connection.settimeout(2);assert connection.recv(4)==b'test';connection.sendall(b'done')
stopped=threading.Event()
watcher=start_parent_death_watcher(args.parent_death_fd,request_shutdown=stopped.set,thread_name='fixture-parent')
assert stopped.wait(3),'parent EOF not observed'
watcher.join(1);assert not watcher.is_alive()
listener.close();channel.close()
print(json.dumps({'parent_eof':True,'unrelated_handle':inherited,'pid':os.getpid(),
                  'executable':sys.executable,'prefix':sys.prefix}),flush=True)
"""


_STANDALONE_SHELL_CHILD = r"""
import sys
sys.path.insert(0, sys.argv[1])
import server
raise SystemExit(server.main(sys.argv[2:]))
"""


class InheritedChildHandoffTests(unittest.TestCase):
    def test_standalone_shell_transport_restarts_and_exits_on_parent_eof(self):
        from tests.unit.release.web_shell_runtime.shell_asset_fixture import write_fixture

        runtime = Path(__file__).resolve().parents[4] / "shell" / "runtime"
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        artifact = Path(temporary.name).resolve() / "verified-assets"
        write_fixture(artifact)
        with socket.socket() as listener:
            if os.name == "nt":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(("127.0.0.1", 0))
            for generation in range(2):
                with self.subTest(generation=generation):
                    self._exercise_shell_transport(listener, runtime, artifact, generation)

    def _exercise_shell_transport(self, listener, runtime, artifact, generation):
        ready_r, ready_w = os.pipe()
        death_r, death_w = os.pipe()
        process = None
        try:
            command = [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                _STANDALONE_SHELL_CHILD,
                str(runtime),
                "--artifact-root",
                str(artifact),
                "--listen-fd",
                str(listener.fileno()),
                "--ready-fd",
                str(_pipe_argument(ready_w)),
                "--parent-death-fd",
                str(_pipe_argument(death_r)),
                "--core-origin",
                CORE_ORIGIN,
            ]
            if generation:
                command.append("--listener-already-active")
            process = _popen(
                command,
                pass_fds=(ready_w, death_r),
                pass_sockets=(listener,),
                environment=_shell_environment(runtime),
            )
            os.close(ready_w)
            ready_w = None
            os.close(death_r)
            death_r = None
            receive_fd, ready_r = ready_r, None
            address = listener.getsockname()
            receive_shell_ready_frame(
                receive_fd,
                expected_shell_origin=f"http://127.0.0.1:{address[1]}",
                timeout_seconds=3.0,
            )
            connection = http.client.HTTPConnection(*address, timeout=2)
            try:
                connection.request("GET", "/")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), (artifact / "dist/index.html").read_bytes())
            finally:
                connection.close()
            os.close(death_w)
            death_w = None
            stdout, stderr = process.communicate(timeout=3)
            self.assertEqual(process.returncode, 0, stderr.decode())
            self.assertEqual(stdout, b"")
        finally:
            if process is not None:
                if process.poll() is None:
                    process.kill()
                process.communicate(timeout=3)
            for descriptor in (ready_r, ready_w, death_r, death_w):
                if descriptor is not None:
                    os.close(descriptor)

    def test_two_child_generations_retain_listener_and_exclude_unrelated_handles(self):
        self.exchange_two_generations()
        if os.name == "nt" and sys.prefix == sys.base_prefix:
            import venv

            # A base-interpreter run also exercises the Windows venv redirector.
            with tempfile.TemporaryDirectory() as temporary:
                venv.EnvBuilder().create(temporary)
                program = (
                    "import sys; assert sys.prefix != sys.base_prefix; "
                    "sys.path.insert(0, sys.argv[1]); "
                    "from tests.unit.app.runtime.test_web_shell_protocol "
                    "import InheritedChildHandoffTests; "
                    "InheritedChildHandoffTests().exchange_two_generations()"
                )
                subprocess.run(
                    [
                        Path(temporary) / "Scripts" / "python.exe",
                        "-I",
                        "-B",
                        "-c",
                        program,
                        str(Path(__file__).resolve().parents[4]),
                    ],
                    check=True,
                    timeout=30,
                )

    def exchange_two_generations(self):
        with socket.socket() as listener:
            if os.name == "nt":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(("127.0.0.1", 0))
            address = listener.getsockname()
            for generation in range(2):
                with self.subTest(generation=generation):
                    self.exchange(listener, address)

    def test_handle_identity_probe_distinguishes_reuse_from_real_inheritance(self):
        for scenario in ({"include_extra": True}, {"report_ready_as_extra": True}):
            with self.subTest(scenario=scenario), socket.socket() as listener:
                if os.name == "nt":
                    listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                listener.bind(("127.0.0.1", 0))
                self.exchange(listener, listener.getsockname(), **scenario)

    def exchange(self, listener, address, *, include_extra=False, report_ready_as_extra=False):
        with tempfile.TemporaryFile() as extra:
            ready_r, ready_w = os.pipe()
            death_r, death_w = os.pipe()
            extra_info = os.fstat(extra.fileno())
            self.assertGreater(extra_info.st_ino, 0)
            parent, peer = socket.socketpair()
            process = None
            failure = None
            os.set_inheritable(extra.fileno(), not include_extra)
            try:
                process = _popen(
                    [
                        sys.executable,
                        "-I",
                        "-B",
                        "-c",
                        _INHERITED_CHILD,
                        str(Path(__file__).resolve().parents[4]),
                        str(listener.fileno()),
                        str(_pipe_argument(ready_w)),
                        str(_pipe_argument(death_r)),
                        str(peer.fileno()),
                        str(_pipe_argument(ready_w if report_ready_as_extra else extra.fileno())),
                        str(extra_info.st_dev),
                        str(extra_info.st_ino),
                        str(int(include_extra)),
                    ],
                    pass_fds=(ready_w, death_r, extra.fileno())
                    if include_extra
                    else (ready_w, death_r),
                    pass_sockets=(listener, peer),
                    environment=dict(os.environ),
                )
                self.assertFalse(listener.get_inheritable())
                self.assertFalse(peer.get_inheritable())
                self.assertFalse(os.get_inheritable(ready_w))
                self.assertFalse(os.get_inheritable(death_r))
                os.close(ready_w)
                ready_w = None
                os.close(death_r)
                death_r = None
                peer.close()
                receive_fd, ready_r = ready_r, None
                receive_shell_ready_frame(
                    receive_fd,
                    expected_shell_origin=f"http://127.0.0.1:{address[1]}",
                    timeout_seconds=3.0,
                )
                parent.settimeout(2)
                parent.sendall(b"ping")
                self.assertEqual(parent.recv(4), b"pong")
                with socket.create_connection(address, timeout=2) as client:
                    client.sendall(b"test")
                    self.assertEqual(client.recv(4), b"done")
                os.close(death_w)
                death_w = None
                stdout, stderr = process.communicate(timeout=4)
                self.assertEqual(process.returncode, 0, stderr.decode())
                self.assertEqual(
                    json.loads(stdout),
                    {
                        "parent_eof": True,
                        "unrelated_handle": include_extra,
                        "pid": process.pid,
                        "executable": sys.executable,
                        "prefix": sys.prefix,
                    },
                )
            except BaseException as error:
                failure = error
                raise
            finally:
                if process is not None:
                    if process.poll() is None:
                        process.kill()
                    _, diagnostic = process.communicate(timeout=3)
                    if failure is not None:
                        failure.add_note(
                            f"Disposable handoff child exit={process.returncode}; "
                            + diagnostic[-4000:].decode("utf-8", errors="replace")
                        )
                for fd in (ready_r, ready_w, death_r, death_w):
                    if fd is not None:
                        os.close(fd)
                parent.close()
                peer.close()

    @unittest.skipUnless(os.name == "nt", "Windows handle identity and inheritance")
    def test_windows_duplicate_native_role_is_rejected_before_adoption(self):
        read_fd, write_fd = os.pipe()
        duplicate = os.dup(write_fd)
        try:
            args = SimpleNamespace(
                ready_fd=_pipe_argument(write_fd), parent_death_fd=_pipe_argument(duplicate)
            )
            with self.assertRaisesRegex(WebShellLaunchError, "roles alias"):
                _adopt_windows_child_pipes(args, sockets=())
            os.fstat(write_fd)
            os.fstat(duplicate)
        finally:
            for fd in (read_fd, write_fd, duplicate):
                os.close(fd)

    @unittest.skipUnless(os.name == "nt", "Windows spawn failure cleanup")
    def test_failed_windows_spawn_restores_noninheritable_handles(self):
        read_fd, write_fd = os.pipe()
        try:
            with self.assertRaises(OSError):
                _popen(
                    [str(Path(sys.executable).with_name("missing-branespace-fixture.exe"))],
                    pass_fds=(write_fd,),
                    environment=dict(os.environ),
                )
            self.assertFalse(os.get_inheritable(write_fd))
        finally:
            os.close(read_fd)
            os.close(write_fd)


if __name__ == "__main__":
    unittest.main()
