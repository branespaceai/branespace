"""Native service-entry R&D checks; no Core, real instance or task is started."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "tools/web_shell/windows/launchers"


class WindowsArgumentEncodingTests(unittest.TestCase):
    @unittest.skipUnless(
        os.name != "nt" and shutil.which("cc"), "Windows uses the prepared native argument probe"
    )
    def test_actual_encoder_golden_vectors_and_capacity_guards(self):
        with tempfile.TemporaryDirectory(prefix="bs-argument-test-") as directory:
            binary = Path(directory) / "arguments"
            command = [
                shutil.which("cc"),
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Wconversion",
                "-I",
                str(SOURCE),
                str(Path(__file__).with_name("quiet_arguments.c")),
                "-o",
                str(binary),
            ]
            result = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run([str(binary)], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(
    sys.platform == "win32" and os.environ.get("BRANESPACE_QUIET_LAUNCHER_FIXTURES"),
    "An explicit native Windows launcher fixture bundle is required",
)
class WindowsQuietLauncherNativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = Path(os.environ["BRANESPACE_QUIET_LAUNCHER_FIXTURES"]).resolve(strict=True)
        manifest = json.loads((cls.bundle / "native-fixtures.json").read_bytes())
        if (
            manifest.get("schema") != "branespace.windows_quiet_probe.v1"
            or manifest.get("release_qualified") is not False
            or manifest.get("test_source_sha256")
            != hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
            or set(manifest.get("files", {}))
            != {"BranespaceService.exe", "QuietProbe.exe", "QuietArguments.exe"}
        ):
            raise AssertionError("Unexpected native fixture manifest")
        for name, digest in manifest["files"].items():
            if hashlib.sha256((cls.bundle / name).read_bytes()).hexdigest() != digest:
                raise AssertionError("Native fixture bytes changed")
        cls.api = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = ctypes.c_void_p
        dword = ctypes.c_uint32
        for name, args, result in (
            ("OpenProcess", [dword, ctypes.c_int, dword], handle),
            ("CloseHandle", [handle], ctypes.c_int),
            ("TerminateProcess", [handle, dword], ctypes.c_int),
            ("WaitForSingleObject", [handle, dword], dword),
            ("CreateEventW", [handle, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p], handle),
            ("SetEvent", [handle], ctypes.c_int),
            (
                "QueryFullProcessImageNameW",
                [handle, dword, ctypes.c_wchar_p, ctypes.POINTER(dword)],
                ctypes.c_int,
            ),
        ):
            method = getattr(cls.api, name)
            method.argtypes, method.restype = args, result

    def setUp(self):
        self.root = Path(
            self.enterContext(
                tempfile.TemporaryDirectory(prefix="bs-quiet-", dir=os.environ["LOCALAPPDATA"])
            )
        ).resolve()
        self.app = self.root / "application Čeněk & café"
        from branespace.app.runtime.plugins.artifact_windows_native import WindowsArtifactApi

        api = WindowsArtifactApi()
        for path in (self.app, self.app / "bin", self.app / "runtime"):
            with (
                api.root(path.parent) as parent,
                api.security.descriptor("mutable") as descriptor,
                api.opened(parent, path.name, directory=True, create=True, descriptor=descriptor),
            ):
                pass
        self.launcher = self.app / "bin/BranespaceService.exe"
        self.interpreter = self.app / "runtime/python.exe"
        for path, source_name in (
            (self.launcher, "BranespaceService.exe"),
            (self.interpreter, "QuietProbe.exe"),
        ):
            with (
                api.root(path.parent) as parent,
                api.security.descriptor("mutable") as descriptor,
                api.opened(
                    parent, path.name, directory=False, create=True, descriptor=descriptor
                ) as handle,
            ):
                api.write(handle, (self.bundle / source_name).read_bytes())
                api.flush(handle)
        self.report = self.root / "requested instance 尾.json"
        self.environment = {
            key: value
            for key, value in os.environ.items()
            if key not in {"BRANESPACE_TEST_HOLD", "BRANESPACE_TEST_RELEASE"}
        }

    def start(self, arguments=None, *, launcher=None, environment=None, flags=0):
        process = subprocess.Popen(
            [
                str(launcher or self.launcher),
                *(arguments if arguments is not None else ["--home", str(self.report)]),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment or self.environment,
            creationflags=flags,
        )

        def cleanup():
            if process.poll() is None:
                process.terminate()  # Retained handle to this disposable launcher only.
            process.wait(timeout=5)
            process.stdout.close()
            process.stderr.close()

        self.addCleanup(cleanup)
        return process

    def facts(self, path):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                return json.loads(path.read_bytes())
            except FileNotFoundError, json.JSONDecodeError:
                time.sleep(0.01)
        self.fail("The native fixture did not report readiness")

    def retain_probe(self, pid):
        handle = self.api.OpenProcess(0x00100000 | 0x1000 | 0x0001, False, pid)
        self.assertTrue(handle)

        def cleanup():
            if self.api.WaitForSingleObject(handle, 0) == 258:
                self.api.TerminateProcess(handle, 99)
                self.api.WaitForSingleObject(handle, 5000)
            self.api.CloseHandle(handle)

        size = ctypes.c_uint32(32768)
        path = ctypes.create_unicode_buffer(size.value)
        try:
            self.assertTrue(
                self.api.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))
            )
            self.assertEqual(Path(path.value).resolve(), self.interpreter)
        except BaseException:
            self.api.CloseHandle(handle)
            raise
        self.addCleanup(cleanup)  # Cleanup only after exact fixture image identity was checked.
        return handle

    def test_gui_image_flags_and_native_argv_vectors(self):
        raw = self.launcher.read_bytes()
        pe = struct.unpack_from("<I", raw, 0x3C)[0]
        self.assertEqual(raw[pe : pe + 4], b"PE\0\0")
        self.assertEqual(struct.unpack_from("<H", raw, pe + 4)[0], 0x8664)
        optional = pe + 24
        self.assertEqual(struct.unpack_from("<H", raw, optional)[0], 0x20B)
        self.assertEqual(struct.unpack_from("<H", raw, optional + 68)[0], 2)
        self.assertEqual(struct.unpack_from("<H", raw, optional + 70)[0] & 0x160, 0x160)
        result = subprocess.run(
            [str(self.bundle / "QuietArguments.exe")], capture_output=True, timeout=5
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_exact_unicode_arguments_quiet_child_wait_and_exit_status(self):
        name = "Local\\BranespaceQuietProbe-" + uuid.uuid4().hex
        event = self.api.CreateEventW(None, True, False, name)
        self.assertTrue(event)
        self.addCleanup(self.api.CloseHandle, event)
        process = self.start(environment={**self.environment, "BRANESPACE_TEST_RELEASE": name})
        facts = self.facts(self.report)
        self.assertTrue(facts["arguments_exact"])
        self.assertTrue(facts["in_job"])
        self.assertTrue(facts["application_lease"])
        self.assertFalse(facts["console_attached"])
        self.assertFalse(facts["stdout_console"])
        self.assertIsNone(process.poll())
        self.assertTrue(self.api.SetEvent(event))
        self.assertEqual(process.wait(timeout=5), 42)
        self.assertFalse((self.app / "config").exists())

    def test_pending_update_stops_actual_service_entry_before_child_creation(self):
        marker = self.app.parent / f".{self.app.name}.branespace-update-pending"
        marker.write_bytes(b"retained interrupted update")
        self.assertEqual(self.start().wait(timeout=5), 75)
        self.assertFalse(self.report.exists())
        self.assertEqual(marker.read_bytes(), b"retained interrupted update")
        marker.unlink()  # Fixture cleanup, never a runtime repair action.
        self.assertEqual(self.start().wait(timeout=5), 42)
        self.assertTrue(self.facts(self.report)["arguments_exact"])

    def test_reparse_application_entry_never_starts_the_interpreter(self):
        junction = self.root / "application-junction"
        result = subprocess.run(
            [os.environ["COMSPEC"], "/d", "/c", "mklink", "/J", str(junction), str(self.app)],
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        try:
            self.assertEqual(
                self.start(launcher=junction / "bin/BranespaceService.exe").wait(timeout=5), 71
            )
            self.assertFalse(self.report.exists())
        finally:
            junction.rmdir()

    def test_direct_console_control_distinguishes_the_quiet_case(self):
        process = self.start(
            ["-I", "-B", "-m", "branespace", "shell", "service", "run", "--home", str(self.report)],
            launcher=self.interpreter,
            flags=subprocess.CREATE_NEW_CONSOLE,
        )
        self.assertEqual(process.wait(timeout=5), 42)
        self.assertTrue(self.facts(self.report)["console_attached"])

    def test_launcher_loss_terminates_its_child_and_grandchild(self):
        process = self.start(environment={**self.environment, "BRANESPACE_TEST_HOLD": "1"})
        child = self.retain_probe(self.facts(self.report)["pid"])
        grandchild = self.retain_probe(self.facts(Path(str(self.report) + ".child"))["pid"])
        self.assertEqual(self.api.WaitForSingleObject(child, 0), 258)
        self.assertEqual(self.api.WaitForSingleObject(grandchild, 0), 258)
        process.terminate()
        process.wait(timeout=5)
        self.assertEqual(self.api.WaitForSingleObject(child, 5000), 0)
        self.assertEqual(self.api.WaitForSingleObject(grandchild, 5000), 0)

    def test_closed_arguments_missing_runtime_and_misplaced_launcher_never_start_child(self):
        for args in (
            [],
            ["--help"],
            ["--home", ""],
            ["--home", "x\ny"],
            ["--home", "x" * 4097],
            ["--home", str(self.report), "--extra"],
        ):
            with self.subTest(args_length=len(args)):
                self.assertEqual(self.start(args).wait(timeout=5), 71)
                self.assertFalse(self.report.exists())
        misplaced = self.app / "BranespaceService.exe"
        shutil.copyfile(self.launcher, misplaced)
        self.assertEqual(self.start(launcher=misplaced).wait(timeout=5), 71)
        self.interpreter.rename(self.interpreter.with_name("retained-probe.exe"))
        self.assertEqual(self.start().wait(timeout=5), 71)
        self.assertFalse(self.report.exists())


if __name__ == "__main__":
    unittest.main()
