"""Closed native protocol through the actual distributed Linux launcher."""

import array
import os
import subprocess
import sys
import time

from .fixtures import NativePackageFixture

if sys.platform == "linux":
    import fcntl
    import termios


class NativeConsumerCommandTests(NativePackageFixture):
    def test_lifecycle_and_observation_work_without_python_or_instance_data(self):
        self.assertFalse((self.application / "runtime").exists())
        self.assertEqual(self.native("observe", self.registration), b"2\n")
        self.assertEqual(self.change(None, "active"), b"-1\n")
        self.assertEqual(self.change(None, "preparing"), b"1\n")
        self.assertEqual(self.native("observe", self.registration), b"1\n" + self.raw("preparing"))
        self.assertEqual(self.change("preparing", "active"), b"1\n")
        self.assertEqual(self.change("preparing", "active"), b"-3\n")
        self.assertEqual(self.change("active", None), b"-1\n")
        self.assertEqual(self.change("active", "retiring"), b"1\n")
        self.assertEqual(self.change("retiring", None), b"1\n")
        self.assertEqual(self.native("observe", self.registration), b"2\n")
        self.assertEqual(list(self.registry.iterdir()), [])

    def test_uid_comes_from_process_and_root_cannot_create_user_records(self):
        self.assertEqual(self.native("initialize"), b"-1\n")
        self.assertEqual(self.change(None, "preparing"), b"1\n")
        self.assertEqual(self.native("observe", self.registration, uid=10002), b"2\n")
        self.assertEqual(self.native("observe", self.registration, uid=0), b"-1\n")
        raw = self.raw("preparing")
        for uid in (0, 10002):
            with self.subTest(uid=uid):
                self.assertEqual(
                    self.native("change", "0", str(len(raw)), payload=raw, uid=uid), b"-1\n"
                )
        self.assertEqual(self.native("observe", self.registration), b"1\n" + raw)

    def test_malformed_frames_never_publish_records(self):
        raw = self.raw("preparing")
        cases = [
            (("change", "0", "0"), b""),
            (("change", "0", "-1"), raw),
            (("change", "0", "01"), raw),
            (("change", "0", "512"), raw),
            (("change", "0", "9" * 100), raw),
            (("change", "0", str(len(raw))), raw[:-1]),
            (("change", "0", str(len(raw))), raw + b"x"),
            (("change", "0", str(len(raw))), raw.replace(b"preparing", b"prepar\x00ng")),
            (("change", "0", "511"), b"x" * 511),
            (("change", "0", str(len(raw)), "extra"), raw),
            (("observe", "../another-user"), b""),
            (("initialize", "extra"), b""),
            (("repair",), b""),
        ]
        for arguments, payload in cases:
            with self.subTest(arguments=arguments):
                self.assertEqual(self.native(*arguments, payload=payload), b"-1\n")
                self.assertEqual(list(self.registry.iterdir()), [])

    def test_pending_and_native_exclusion_block_observation_and_mutation(self):
        self.pending.touch(mode=0o600)
        for arguments in (("observe", self.registration), ("initialize",)):
            self.assertEqual(
                self.native(*arguments, uid=0 if arguments[0] == "initialize" else 10001),
                b"-4\n",
            )
        self.assertEqual(self.change(None, "preparing"), b"-4\n")
        self.pending.unlink()
        with self.command.open("rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.native("observe", self.registration), b"-2\n")
            self.assertEqual(self.change(None, "preparing"), b"-2\n")
        descriptor = os.open(self.registry, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.native("observe", self.registration), b"-2\n")
        finally:
            os.close(descriptor)
        self.assertEqual(list(self.registry.iterdir()), [])

    def test_inflight_native_request_retains_application_lease(self):
        raw = self.raw("preparing")
        process = subprocess.Popen(
            [str(self.command), "--branespace-package-consumers", "change", "0", str(len(raw))],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin"},
            preexec_fn=self.as_user(10001),
        )
        try:
            # Consumption of a single byte proves the child passed admission
            # and holds its lease while waiting for the rest of the frame.
            process.stdin.write(raw[:1])
            process.stdin.flush()
            deadline, consumed = time.monotonic() + 3, False
            while time.monotonic() < deadline:
                unread = array.array("i", [0])
                fcntl.ioctl(process.stdin, termios.FIONREAD, unread, True)
                if unread[0] == 0:
                    consumed = True
                    break
                time.sleep(0.01)
            self.assertTrue(consumed)
            self.assertIsNone(process.poll())
            with self.command.open("rb") as stream, self.assertRaises(BlockingIOError):
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(process.communicate(raw[1:], timeout=15), (b"1\n", b""))
            self.assertEqual(process.returncode, 0)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def test_desktop_launcher_does_not_expose_registration_command(self):
        result = subprocess.run(
            [
                str(self.command.with_name("branespace-desktop")),
                "--branespace-package-consumers",
                "initialize",
            ],
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 126)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(list(self.registry.iterdir()), [])
