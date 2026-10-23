"""Windows builder custody: portable orchestration plus explicit native scenarios."""

import ctypes as c
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation import commands


class FakeApi:
    """Inert Win32 results over real local pipes; never launches a process."""

    def __init__(self, *, mode="success", output=b'{"ok":true}\n', errors=b"diagnostic\n", code=0):
        self.mode, self.output, self.errors, self.code = mode, output, errors, code
        self.closed, self.attributes = [], {}
        self.terminated = False
        self.launch = None

    def create_job(self, security, name):
        assert security is None and name is None
        return 103

    def set_job(self, job, kind, limits, size):
        assert job == 103 and kind == 9 and limits._obj.basic.flags == 0x2000
        return True

    def init_attributes(self, buffer, count, flags, size):
        assert count == 2 and flags == 0
        size._obj.value = 64
        return buffer is not None

    def last_error(self):
        return 122

    def update_attributes(self, buffer, flags, key, value, size, previous, returned):
        self.attributes[key] = tuple(value)
        return True

    def delete_attributes(self, buffer):
        pass

    def windows_directory(self, value, size):
        value.value = r"C:\Windows"
        return len(value.value)

    def system_directory(self, value, size):
        value.value = r"C:\Windows\System32"
        return len(value.value)

    def create_process(
        self,
        application,
        command,
        security,
        thread_security,
        inherit,
        flags,
        environment,
        cwd,
        startup,
        info,
    ):
        data = startup._obj.startup
        self.launch = {
            "application": application,
            "command": command.value,
            "inherit": inherit,
            "flags": flags,
            "environment": environment[:],
            "cwd": cwd,
            "startup_flags": data.flags,
            "inherited": tuple(
                os.get_inheritable(fd) for fd in (data.stdin, data.stdout, data.stderr)
            ),
        }
        info._obj.process, info._obj.thread, info._obj.pid = 101, 102, 123
        os.write(data.stdout, self.output)
        os.write(data.stderr, self.errors)
        if self.mode == "interrupt":
            raise KeyboardInterrupt()
        return True

    def close(self, handle):
        self.closed.append(handle)
        return True

    def active(self, job):
        if self.mode == "lost-accounting":
            raise RuntimeError("accounting unavailable")
        return int(self.mode in {"timeout", "descendant", "interrupt"} and not self.terminated)

    def wait(self, handle, timeout):
        return 258 if self.mode == "timeout" and not self.terminated else 0

    def exit_code(self, handle, value):
        value._obj.value = self.code
        return True

    def terminate_job(self, job, code):
        assert job == 103
        self.terminated = True
        return True


def local_directory(path, *, private, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    assert path.is_dir()


def local_attempt(workspace, label):
    result = workspace / label
    result.mkdir(mode=0o700)
    return result


def local_log(path, raw):
    if raw:
        path.write_bytes(raw)


def local_write(path, raw, *, replace=False):
    with path.open("wb" if replace else "xb") as stream:
        stream.write(raw)


class WindowsCommandsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.command = [r"C:\prepared app\runtime\python.exe", "-I", "-B", "-c", "print('Čeněk')"]

    def run_fixture(self, api, **options):
        with (
            patch.object(commands.sys, "platform", "win32"),
            patch.object(commands, "BuildApi", return_value=api),
            patch.object(commands, "_native_handle", side_effect=lambda fd: fd),
            patch.object(commands, "directory", side_effect=local_directory),
            patch.object(commands, "write_bytes", side_effect=local_write),
            patch.object(commands, "_attempt_directory", side_effect=local_attempt),
            patch.object(commands, "_write_log", side_effect=local_log),
        ):
            return commands.run_step(self.command, workspace=self.root, label="fixture", **options)

    def record(self):
        return json.loads((self.root / "progress.json").read_bytes())

    def test_fixed_native_creation_uses_closed_environment_handles_and_atomic_job(self):
        api = FakeApi()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-only", "PYTHONPATH": "injected"}):
            self.assertEqual(self.run_fixture(api), api.output)
        launch = api.launch
        self.assertEqual(launch["application"], self.command[0])
        self.assertEqual(launch["command"], subprocess.list2cmdline(self.command))
        self.assertEqual(launch["flags"], 0x08080400)
        self.assertTrue(launch["inherit"])
        self.assertEqual(launch["startup_flags"], 0x100)
        self.assertEqual(launch["inherited"], (True, True, True))
        environment = dict(item.split("=", 1) for item in launch["environment"].split("\0") if item)
        self.assertEqual(set(environment), {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"})
        self.assertEqual(environment["TEMP"], str(self.root / "fixture/temporary"))
        self.assertEqual(environment["PATH"], r"C:\Windows\System32")
        self.assertEqual(set(api.attributes), {0x20002, 0x2000D})
        self.assertEqual(len(api.attributes[0x20002]), 3)
        self.assertEqual(api.attributes[0x2000D], (103,))
        self.assertCountEqual(api.closed, [101, 102, 103])
        self.assertFalse(api.terminated)
        self.assertEqual((self.root / "fixture/stderr.log").read_bytes(), api.errors)
        self.assertEqual(self.record()["state"], "passed")
        self.assertTrue(self.record()["cleanup_confirmed"])

    def test_verbatim_local_path_reaches_the_exact_process_without_losing_quoting(self):
        self.command[0] = "\\\\?\\" + self.command[0]
        api = FakeApi()
        self.assertEqual(self.run_fixture(api), api.output)
        self.assertEqual(api.launch["application"], self.command[0])
        self.assertEqual(api.launch["command"], subprocess.list2cmdline(self.command))

    def test_empty_streams_have_zero_counts_and_still_reserve_the_attempt(self):
        api = FakeApi(output=b"", errors=b"")
        self.assertEqual(self.run_fixture(api), b"")
        self.assertFalse((self.root / "fixture/stdout.log").exists())
        self.assertFalse((self.root / "fixture/stderr.log").exists())
        self.assertEqual(self.record()["stdout_bytes"], 0)
        previous = (self.root / "fixture/progress.json").read_bytes()
        retry = FakeApi()
        with self.assertRaises(FileExistsError):
            self.run_fixture(retry)
        self.assertIsNone(retry.launch)
        self.assertEqual((self.root / "fixture/progress.json").read_bytes(), previous)

    def test_failed_exit_preserves_both_streams_without_reporting_success(self):
        api = FakeApi(code=7)
        with self.assertRaises(ReleaseValidationError):
            self.run_fixture(api)
        record = self.record()
        self.assertEqual((record["state"], record["returncode"]), ("failed", 7))
        self.assertTrue(record["cleanup_confirmed"])
        self.assertEqual((self.root / "fixture/stdout.log").read_bytes(), api.output)
        self.assertCountEqual(api.closed, [101, 102, 103])

    def test_capture_limit_retains_only_bounded_output_then_cleans_up(self):
        api = FakeApi(output=b"x" * 128)
        with (
            patch.object(commands, "MAX_OUTPUT", 16),
            self.assertRaisesRegex(ReleaseValidationError, "output exceeded"),
        ):
            self.run_fixture(api)
        self.assertEqual((self.root / "fixture/stdout.log").read_bytes(), b"x" * 16)
        self.assertEqual(self.record()["stdout_bytes"], 16)
        self.assertEqual(self.record()["state"], "failed")
        self.assertCountEqual(api.closed, [101, 102, 103])

    def test_timeout_terminates_only_the_owned_job_and_keeps_partial_logs(self):
        api = FakeApi(mode="timeout")
        with self.assertRaises(TimeoutError):
            self.run_fixture(api, timeout=0.04)
        self.assertTrue(api.terminated)
        self.assertTrue(self.record()["cleanup_confirmed"])
        self.assertEqual(self.record()["error_type"], "TimeoutError")
        self.assertEqual((self.root / "fixture/stdout.log").read_bytes(), api.output)
        self.assertCountEqual(api.closed, [101, 102, 103])

    def test_lingering_descendant_is_not_a_successful_command(self):
        api = FakeApi(mode="descendant")
        instant = 0

        def now():
            nonlocal instant
            instant += 0.2
            return instant

        with (
            patch.object(commands.time, "monotonic", side_effect=now),
            self.assertRaisesRegex(ReleaseValidationError, "left a descendant"),
        ):
            self.run_fixture(api)
        self.assertTrue(api.terminated)
        self.assertEqual(self.record()["state"], "failed")
        self.assertTrue(self.record()["cleanup_confirmed"])

    def test_interruption_after_native_handle_return_still_cleans_up(self):
        api = FakeApi(mode="interrupt")
        with self.assertRaises(KeyboardInterrupt):
            self.run_fixture(api)
        self.assertTrue(api.terminated)
        self.assertCountEqual(api.closed, [101, 102, 103])
        self.assertEqual(self.record()["error_type"], "KeyboardInterrupt")
        self.assertTrue(self.record()["cleanup_confirmed"])

    def test_lost_accounting_cannot_confirm_cleanup_but_closes_every_handle(self):
        api = FakeApi(mode="lost-accounting")
        with self.assertRaisesRegex(RuntimeError, "accounting unavailable"):
            self.run_fixture(api)
        self.assertTrue(api.terminated)
        self.assertFalse(self.record()["cleanup_confirmed"])
        self.assertEqual(self.record()["state"], "failed")
        self.assertCountEqual(api.closed, [101, 102, 103])

    def test_existing_logs_are_preserved_without_spawning_or_retrying(self):
        path = self.root / "fixture/stdout.log"
        path.parent.mkdir()
        path.write_bytes(b"previous failure")
        api = FakeApi()
        with self.assertRaises(FileExistsError):
            self.run_fixture(api)
        self.assertIsNone(api.launch)
        self.assertEqual(path.read_bytes(), b"previous failure")
        self.assertFalse((self.root / "progress.json").exists())

    def test_bad_commands_and_deadlines_fail_before_native_or_file_operations(self):
        cases = [
            ([], "step", 1),
            (["python.exe"], "step", 1),
            ([r"\\server\share\python.exe"], "step", 1),
            ([r"\\?\UNC\server\share\python.exe"], "step", 1),
            ([r"\\.\C:\runtime\python.exe"], "step", 1),
            ([r"C:\runtime\..\python.exe"], "step", 1),
            ([r"C:\tool.cmd"], "step", 1),
            (self.command, "../escape", 1),
            (self.command, "step", 0),
            (self.command, "step", float("nan")),
            (self.command, "step", 601),
            (self.command + ["\0"], "step", 1),
            (self.command + ["😀" * 20000], "step", 1),
        ]
        with patch.object(commands, "directory") as directory:
            for args, label, timeout in cases:
                with self.subTest(args=args[:1]), self.assertRaises(ReleaseValidationError):
                    commands.run_step(args, workspace=self.root, label=label, timeout=timeout)
            directory.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    @unittest.skipIf(sys.platform == "win32", "Requires a non-Windows host")
    def test_non_windows_refusal_precedes_workspace_mutation(self):
        with self.assertRaisesRegex(ReleaseValidationError, "native 64-bit Windows"):
            commands.run_step(self.command, workspace=self.root, label="fixture")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_logs_use_the_explicit_large_native_bound_and_skip_empty_streams(self):
        parent = Mock()
        context = Mock()
        context.__enter__ = Mock(return_value=parent)
        context.__exit__ = Mock(return_value=False)
        target = self.root / "stdout.log"
        data = b"x" * (128 * 1024)
        with patch.object(commands, "private_directory", return_value=context) as opened:
            commands._write_log(target, b"")
            opened.assert_not_called()
            commands._write_log(target, data)
        parent.publish.assert_called_once_with("stdout.log", data, 1024 * 1024, replace=True)

    def test_job_accounting_uses_exact_handle_and_checks_returned_structure(self):
        api = commands.BuildApi.__new__(commands.BuildApi)
        self.assertEqual(c.sizeof(commands._Accounting), 48)

        def query(handle, kind, value, size, returned):
            self.assertEqual((handle, kind, size), (103, 1, 48))
            value._obj.total, value._obj.active = 2, 1
            returned._obj.value = size
            return True

        api.query_job = query
        self.assertEqual(api.active(103), 1)
        api.query_job = lambda *args: False
        with self.assertRaises(RuntimeError):
            api.active(103)


@unittest.skipUnless(sys.platform == "win32", "Native Windows preparation test")
class WindowsCommandsNativeTests(unittest.TestCase):
    def setUp(self):
        parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = parent / "private-build"
        commands.directory(self.root, private=True, create=True)

    def execute(self, script, *, timeout=5):
        return commands.run_step(
            [sys.executable, "-I", "-B", "-c", script],
            workspace=self.root,
            label="native",
            timeout=timeout,
        )

    def record(self):
        return json.loads((self.root / "progress.json").read_bytes())

    def test_verbatim_local_interpreter_starts_under_native_custody(self):
        executable = sys.executable
        if not executable.startswith("\\\\?\\"):
            executable = "\\\\?\\" + executable
        result = commands.run_step(
            [executable, "-I", "-B", "-c", "print(42)"],
            workspace=self.root,
            label="verbatim",
            timeout=5,
        )
        self.assertEqual(result.strip(), b"42")
        self.assertTrue(self.record()["cleanup_confirmed"])

    def test_real_capture_and_environment_have_no_inherited_credentials(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-only", "PYTHONPATH": "injected"}):
            raw = self.execute(
                "import json,os,sys; print(json.dumps({'clean':not any(k in os.environ "
                "for k in ('OPENAI_API_KEY','PYTHONPATH'))})); print('diagnostic',file=sys.stderr)"
            )
        self.assertEqual(json.loads(raw), {"clean": True})
        self.assertEqual((self.root / "native/stderr.log").read_text().strip(), "diagnostic")
        self.assertTrue(self.record()["cleanup_confirmed"])

    def test_real_nonzero_exit_retains_diagnostics(self):
        with self.assertRaises(ReleaseValidationError):
            self.execute("import sys; print('before failure',flush=True); sys.exit(7)")
        self.assertEqual(self.record()["returncode"], 7)
        self.assertIn(b"before failure", (self.root / "native/stdout.log").read_bytes())
        self.assertTrue(self.record()["cleanup_confirmed"])

    def test_real_timeout_cleans_parent_and_inherited_descendant_job(self):
        script = (
            "import subprocess,sys,time; subprocess.Popen([sys.executable,'-I','-B','-c',"
            "'import time;time.sleep(30)']); print('child created',flush=True); time.sleep(30)"
        )
        with self.assertRaises(TimeoutError):
            self.execute(script, timeout=2)
        self.assertIn(b"child created", (self.root / "native/stdout.log").read_bytes())
        self.assertTrue(self.record()["cleanup_confirmed"])

    def test_real_capture_overflow_remains_bounded(self):
        with (
            patch.object(commands, "MAX_OUTPUT", 1024),
            self.assertRaisesRegex(ReleaseValidationError, "output exceeded"),
        ):
            self.execute("import sys; sys.stdout.write('x'*100000); sys.stdout.flush()")
        self.assertEqual((self.root / "native/stdout.log").stat().st_size, 1024)
        self.assertTrue(self.record()["cleanup_confirmed"])


if __name__ == "__main__":
    unittest.main()
