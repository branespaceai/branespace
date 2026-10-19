"""Real Linux locks/listeners/peer identity for the native update handover."""

import array
import ctypes
import fcntl
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path

_HARNESS = r"""
#include "update_custody.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "image")) {
        printf("%d\n", branespace_validate_update_image()); return 0;
    }
    if (argc != 4 || strcmp(argv[1], "close")) return 2;
    int keep = atoi(argv[2]), other = atoi(argv[3]);
    struct rlimit limit;
    if (getrlimit(RLIMIT_NOFILE, &limit)) return 2;
    limit.rlim_cur = 32;
    if (setrlimit(RLIMIT_NOFILE, &limit)) return 2;
    int result = branespace_close_other_descriptors(&keep, 1);
    int flags = fcntl(keep, F_GETFD);
    errno = 0;
    int missing = fcntl(other, F_GETFD) == -1 && errno == EBADF;
    printf("%d %d %d\n", result, flags == FD_CLOEXEC, missing);
    return 0;
}
"""


@unittest.skipUnless(sys.platform == "linux", "Native Linux update custody")
class LinuxUpdateCustodyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = tempfile.TemporaryDirectory(prefix="brane-linux-custody-")
        cls.addClassCleanup(build.cleanup)
        root = Path(build.name).resolve()
        native = Path(__file__).resolve().parents[4] / "tools/web_shell/native"
        harness = root / "harness.c"
        harness.write_text(_HARNESS)
        library = root / "custody.so"
        cls.probe = root / "probe"
        for output, extras in (
            (library, ["-fPIC", "-shared"]),
            (cls.probe, [str(harness)]),
        ):
            result = subprocess.run(
                [
                    "/usr/bin/cc",
                    "-std=c11",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-O2",
                    "-I",
                    str(native),
                    str(native / "update_custody.c"),
                    *extras,
                    "-o",
                    str(output),
                ],
                capture_output=True,
                timeout=30,
            )
            if result.returncode:
                raise AssertionError(result.stderr.decode())
        cls.api = ctypes.CDLL(str(library), use_errno=True)
        cls.api.branespace_validate_update_custody.argtypes = [ctypes.c_int] * 6
        cls.api.branespace_update_control_client.argtypes = [ctypes.c_int]
        cls.api.branespace_update_home.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t]
        cls.api.branespace_update_receiver_identity.argtypes = [
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_uint64),
        ]
        cls.api.branespace_update_receiver_departed.argtypes = [
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.c_int,
        ]
        cls.api.branespace_send_update_custody.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_int),
            ctypes.c_int,
        ]

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "instance"
        config = self.home / "config"
        self.home.mkdir(mode=0o700)
        config.mkdir(mode=0o700)
        self.directory = self.keep(os.open(config, os.O_RDONLY | os.O_DIRECTORY))
        self.runtime = self.gate(config / "installed-runtime.lock")
        self.storage = self.gate(config / "core-runtime.lock")
        self.control = self.enterContext(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        self.control.bind(str(config / "installed-runtime.sock"))
        (config / "installed-runtime.sock").chmod(0o600)
        self.control.listen(3)
        self.control.settimeout(5)
        self.core, self.shell = self.listener(), self.listener()
        self.handles = (
            self.directory,
            self.runtime,
            self.storage,
            self.control.fileno(),
            self.core.fileno(),
            self.shell.fileno(),
        )

    def keep(self, descriptor):
        self.addCleanup(self.close, descriptor)
        return descriptor

    @staticmethod
    def close(descriptor):
        with suppress(OSError):
            os.close(descriptor)

    def gate(self, path):
        descriptor = self.keep(os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600))
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return descriptor

    def listener(self, address="127.0.0.1"):
        server = self.enterContext(socket.socket())
        server.bind((address, 0))
        server.listen(1)
        return server

    def validate(self, handles=None):
        return self.api.branespace_validate_update_custody(*(handles or self.handles))

    def test_retained_locks_private_control_and_distinct_loopback_listeners(self):
        self.assertEqual(self.validate(), 1)
        home = ctypes.create_string_buffer(4096)
        self.assertEqual(self.api.branespace_update_home(self.directory, home, len(home)), 1)
        self.assertEqual(os.fsdecode(home.value), str(self.home))
        for path in ("installed-runtime.lock", "core-runtime.lock"):
            with (
                (self.home / "config" / path).open("rb") as probe,
                self.assertRaises(BlockingIOError),
            ):
                fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_unlocked_and_shared_locks_cannot_be_upgraded_by_validation(self):
        for state in (fcntl.LOCK_UN, fcntl.LOCK_SH):
            with self.subTest(state=state):
                fcntl.flock(self.runtime, state)
                self.assertEqual(self.validate(), -9)
                with (self.home / "config/installed-runtime.lock").open("rb") as probe:
                    # A validation attempt did not acquire exclusive custody.
                    fcntl.flock(probe.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        fcntl.flock(self.runtime, fcntl.LOCK_EX)
        self.assertEqual(self.validate(), 1)

    def test_changed_or_indirect_lock_names_are_not_current_handles(self):
        path = self.home / "config/installed-runtime.lock"
        path.rename(path.with_name("old.lock"))
        path.touch(mode=0o600)
        self.assertEqual(self.validate(), -3)
        path.unlink()
        path.symlink_to("old.lock")
        self.assertEqual(self.validate(), -3)

    def test_public_control_unbound_socket_and_listener_aliases_are_refused(self):
        path = self.home / "config/installed-runtime.sock"
        path.chmod(0o666)
        self.assertEqual(self.validate(), -8)
        path.chmod(0o600)
        unbound = self.enterContext(socket.socket())
        self.assertNotEqual(
            self.validate((*self.handles[:4], unbound.fileno(), self.shell.fileno())), 1
        )
        wildcard = self.listener("0.0.0.0")
        self.assertNotEqual(
            self.validate((*self.handles[:4], wildcard.fileno(), self.shell.fileno())), 1
        )
        duplicate = self.keep(os.dup(self.core.fileno()))
        self.assertEqual(self.validate((*self.handles[:5], duplicate)), -11)

    def test_one_native_send_transfers_existing_open_file_descriptions(self):
        left, right = socket.socketpair()
        self.enterContext(left)
        self.enterContext(right)
        read_end, write_end = os.pipe()
        self.keep(read_end)
        self.keep(write_end)
        descriptors = (ctypes.c_int * 7)(*self.handles, read_end)
        payload = b"one exact custody frame"
        self.assertEqual(self.api.branespace_update_control_client(left.fileno()), 1)
        self.assertEqual(
            self.api.branespace_send_update_custody(
                left.fileno(),
                payload,
                len(payload),
                descriptors,
                7,
            ),
            1,
        )
        body, ancillary, flags, _ = right.recvmsg(
            4096, socket.CMSG_SPACE(7 * array.array("i").itemsize)
        )
        self.assertEqual((body, flags), (payload, 0))
        self.assertEqual(len(ancillary), 1)
        level, kind, raw = ancillary[0]
        self.assertEqual((level, kind), (socket.SOL_SOCKET, socket.SCM_RIGHTS))
        received = array.array("i")
        received.frombytes(raw)
        self.assertEqual(len(received), 7)
        for descriptor in received:
            self.keep(descriptor)
        self.assertEqual(self.validate(tuple(received[:6])), 1)
        os.close(self.runtime)
        os.close(self.storage)
        self.assertEqual(self.validate(tuple(received[:6])), 1)
        with (
            (self.home / "config/core-runtime.lock").open("rb") as probe,
            self.assertRaises(BlockingIOError),
        ):
            fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def receiver(self):
        read_end, write_end = os.pipe()
        self.keep(write_end)
        script = (
            "import os,socket,sys\n"
            "channel=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)\n"
            "channel.connect(sys.argv[1])\n"
            "print('ready',flush=True)\n"
            "for command in sys.stdin:\n"
            " if command.strip()=='close': os.close(int(sys.argv[2])); print('closed',flush=True)\n"
            " if command.strip()=='quit': break\n"
        )
        child = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                script,
                str(self.home / "config/installed-runtime.sock"),
                str(read_end),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            pass_fds=(read_end,),
        )
        self.addCleanup(self.finish, child)
        client, _ = self.control.accept()
        self.enterContext(client)
        self.assertEqual(child.stdout.readline().strip(), "ready")
        identity = (ctypes.c_uint64 * 3)()
        self.assertEqual(self.api.branespace_update_receiver_identity(client.fileno(), identity), 1)
        self.assertEqual(identity[0], child.pid)
        self.assertGreater(identity[1], 0)
        self.assertEqual(identity[2], 0)
        return child, client, identity, self.keep(read_end), write_end

    @staticmethod
    def finish(child):
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=5)

    def test_closed_socket_and_completion_reader_do_not_prove_live_receiver_departure(self):
        child, client, identity, reader, writer = self.receiver()
        self.close(reader)
        client.close()
        child.stdin.write("close\n")
        child.stdin.flush()
        self.assertEqual(child.stdout.readline().strip(), "closed")
        self.assertEqual(self.api.branespace_update_receiver_departed(identity, writer), 0)
        child.stdin.write("quit\n")
        child.stdin.flush()
        self.assertEqual(child.wait(timeout=5), 0)
        self.assertEqual(self.api.branespace_update_receiver_departed(identity, writer), 1)

    def test_dead_receiver_with_another_completion_reader_is_not_recoverable(self):
        child, _, identity, reader, writer = self.receiver()
        child.stdin.write("quit\n")
        child.stdin.flush()
        self.assertEqual(child.wait(timeout=5), 0)
        self.assertEqual(self.api.branespace_update_receiver_departed(identity, writer), 0)
        self.close(reader)
        self.assertEqual(self.api.branespace_update_receiver_departed(identity, writer), 1)
        self.assertEqual(self.api.branespace_update_receiver_departed(identity, self.runtime), 0)

    def test_native_image_requires_private_exact_copy_and_descriptor_cleanup_uses_real_table(self):
        staged = self.root / "BranespaceUpdateHold"
        shutil.copyfile(self.probe, staged)
        staged.chmod(0o500)
        result = subprocess.run([str(staged), "image"], capture_output=True, timeout=5)
        self.assertEqual((result.returncode, result.stdout), (0, b"1\n"))
        # A macOS bundle component has no special meaning in a Linux path.
        nested = self.root / "Contents/MacOS/BranespaceUpdateHold"
        nested.parent.mkdir(mode=0o700, parents=True)
        shutil.copyfile(staged, nested)
        nested.chmod(0o500)
        result = subprocess.run([str(nested), "image"], capture_output=True, timeout=5)
        self.assertEqual((result.returncode, result.stdout), (0, b"1\n"))
        staged.chmod(0o700)
        result = subprocess.run([str(staged), "image"], capture_output=True, timeout=5)
        self.assertEqual((result.returncode, result.stdout), (0, b"0\n"))
        high = self.keep(fcntl.fcntl(self.directory, fcntl.F_DUPFD, 128))
        result = subprocess.run(
            [str(self.probe), "close", str(self.directory), str(high)],
            capture_output=True,
            timeout=5,
            pass_fds=(self.directory, high),
        )
        self.assertEqual((result.returncode, result.stdout), (0, b"1 1 1\n"))
