"""Native Linux entry and custody checks, with a disposable interpreter fixture."""

import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tools.web_shell.linux.launcher import install_launcher


@unittest.skipUnless(sys.platform == "linux", "Run the native command on Linux")
class LinuxLauncherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="brane-linux-entry-")
        cls.addClassCleanup(cls.build.cleanup)
        workspace = Path(cls.build.name).resolve()
        payload = workspace / "application"
        payload.mkdir(mode=0o700)
        install_launcher(payload, workspace=workspace)
        cls.binary = payload / "bin/branespace"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.application = self.root / "Branespace user's application"
        self.launcher = self.application / "bin/branespace"
        self.launcher.parent.mkdir(parents=True)
        shutil.copyfile(self.binary, self.launcher)
        self.launcher.chmod(0o700)
        self.python = self.application / "runtime/bin/python3.14"
        self.python.parent.mkdir(parents=True)
        self.python.write_text(
            '#!/bin/sh\nprintf "%s\\0" "$PWD" "$@"\n/bin/cat\nexit "${BRANE_TEST_EXIT:-0}"\n'
        )
        self.python.chmod(0o700)
        self.working = self.root / "working directory"
        self.working.mkdir()
        self.environment = {"PATH": "/usr/bin:/bin", "HOME": str(self.root / "unused home")}

    def run_launcher(self, *args, command=None, **kwargs):
        return subprocess.run(
            [str(command or self.launcher), *args],
            cwd=self.working,
            env=self.environment,
            input=b"stdin payload",
            capture_output=True,
            timeout=5,
            **kwargs,
        )

    def test_arguments_working_directory_and_terminal_streams_survive_exec(self):
        args = ("space argument", "", "line\nbreak", "quote'\"", "$(touch never)", "--")
        result = self.run_launcher(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = (str(self.working), "-I", "-B", "-m", "branespace", *args)
        self.assertEqual(
            result.stdout, b"\0".join(v.encode() for v in expected) + b"\0stdin payload"
        )
        self.assertFalse((self.working / "never").exists())
        self.assertFalse(Path(self.environment["HOME"]).exists())

    def test_path_symlink_chain_uses_the_bundled_interpreter_despite_host_path(self):
        commands = self.root / "user bin"
        commands.mkdir()
        (commands / "linked").symlink_to(os.path.relpath(self.launcher, commands))
        (commands / "branespace").symlink_to("linked")
        for name in ("python", "python3", "python3.14", "readlink"):
            path = commands / name
            path.write_text("#!/bin/sh\nexit 91\n")
            path.chmod(0o700)
        self.environment.update(
            PATH=str(commands), PYTHONHOME="/nonexistent", PYTHONPATH="/nonexistent"
        )
        result = self.run_launcher("probe", command="branespace")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"-I\0-B\0-m\0branespace\0probe\0", result.stdout)

    def test_relocated_application_retains_the_cli_exit_status(self):
        moved = self.root / "relocated app"
        self.application.rename(moved)
        self.environment["BRANE_TEST_EXIT"] = "23"
        result = self.run_launcher(command=moved / "bin/branespace")
        self.assertEqual(result.returncode, 23, result.stderr)

    def test_copied_launcher_and_missing_interpreter_fail_actionably(self):
        copied = self.root / "branespace"
        shutil.copyfile(self.launcher, copied)
        copied.chmod(0o700)
        result = self.run_launcher(command=copied)
        self.assertEqual(result.returncode, 126)
        self.assertIn(b"link to it instead of copying it", result.stderr)
        self.python.unlink()
        result = self.run_launcher()
        self.assertEqual(result.returncode, 126)
        self.assertIn(b"bundled Python runtime is missing", result.stderr)

    def test_terminal_signal_reaches_the_same_process(self):
        self.python.write_text('#!/bin/sh\nprintf "%s\\n" "$$"\nexec /bin/sleep 30\n')
        process = subprocess.Popen(
            [str(self.launcher)],
            cwd=self.working,
            env=self.environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            readable, _, _ = select.select([process.stdout], [], [], 5)
            self.assertTrue(readable, "launcher did not reach the interpreter")
            self.assertEqual(int(process.stdout.readline()), process.pid)
            process.send_signal(signal.SIGTERM)
            process.communicate(timeout=5)
            self.assertEqual(process.returncode, -signal.SIGTERM)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def test_pending_update_of_any_file_type_blocks_before_runtime(self):
        marker = self.root / f".{self.application.name}.branespace-update-pending"
        for kind in ("regular", "directory", "symlink"):
            with self.subTest(kind=kind):
                if kind == "regular":
                    marker.write_bytes(b"")
                elif kind == "directory":
                    marker.mkdir()
                else:
                    marker.symlink_to(self.root / "missing")
                try:
                    result = self.run_launcher()
                    self.assertEqual((result.returncode, result.stdout), (126, b""))
                    self.assertIn(b"update is unfinished", result.stderr)
                finally:
                    if kind == "directory":
                        marker.rmdir()
                    else:
                        marker.unlink()

    def test_installer_exclusion_prevents_start_before_python(self):
        import fcntl

        with self.launcher.open("rb") as executable:
            fcntl.flock(executable, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.run_launcher()
            self.assertEqual((result.returncode, result.stdout), (126, b""))
            self.assertIn(b"in use by an installer", result.stderr)

    def test_native_lease_survives_exec_until_runtime_exit(self):
        import fcntl

        self.python.write_text('#!/bin/sh\nprintf "READY\\n"\nexec /bin/cat\n')
        process = subprocess.Popen(
            [str(self.launcher)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.environment,
        )
        try:
            readable, _, _ = select.select([process.stdout], [], [], 5)
            self.assertTrue(readable)
            self.assertEqual(process.stdout.readline(), b"READY\n")
            with self.launcher.open("rb") as executable:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(executable, fcntl.LOCK_EX | fcntl.LOCK_NB)
                process.communicate(timeout=5)
                self.assertEqual(process.returncode, 0)
                fcntl.flock(executable, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def test_runtime_child_keeps_lease_after_parent_closes_its_descriptor(self):
        import fcntl

        core = Path(__file__).resolve().parents[4]
        child = (
            "import os,sys; "
            "os.fstat(int(os.environ['BRANESPACE_APPLICATION_LEASE'].split(':')[0])); "
            "print('READY', flush=True); sys.stdin.read()"
        )
        self.python.write_text(
            f"#!{sys.executable}\n"
            "import os, subprocess, sys\n"
            f"sys.path.insert(0, {str(core)!r})\n"
            "from branespace.app.runtime.custody.application import application_child\n"
            "descriptor = int(os.environ['BRANESPACE_APPLICATION_LEASE'].split(':')[0])\n"
            "options = application_child(dict(os.environ))\n"
            "assert not os.get_inheritable(descriptor)\n"
            f"child = subprocess.Popen([sys.executable, '-I', '-B', '-c', {child!r}], "
            "stdin=subprocess.PIPE, stdout=subprocess.PIPE, **options)\n"
            "try:\n"
            "    os.close(descriptor)\n"
            "    print(child.stdout.readline().decode().strip(), flush=True)\n"
            "    sys.stdin.read()\n"
            "    child.communicate(timeout=5)\n"
            "    assert child.returncode == 0\n"
            "finally:\n"
            "    if child.poll() is None: child.kill()\n"
            "    child.communicate(timeout=5)\n"
        )
        process = subprocess.Popen(
            [str(self.launcher)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.environment,
        )
        try:
            readable, _, _ = select.select([process.stdout], [], [], 5)
            self.assertTrue(readable)
            self.assertEqual(process.stdout.readline(), b"READY\n")
            with self.launcher.open("rb") as executable:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(executable, fcntl.LOCK_EX | fcntl.LOCK_NB)
                _, error = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 0, error)
                fcntl.flock(executable, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def test_hard_linked_or_publicly_writable_command_is_not_admitted(self):
        link = self.root / "other-link"
        os.link(self.launcher, link)
        result = self.run_launcher()
        self.assertEqual((result.returncode, result.stdout), (126, b""))
        link.unlink()
        for mode in (0o720, 0o702):
            with self.subTest(mode=mode):
                self.launcher.chmod(mode)
                result = self.run_launcher()
                self.assertEqual((result.returncode, result.stdout), (126, b""))

    def test_desktop_actions_also_enter_native_custody_before_python(self):
        from tools.web_shell.native.desktop_ui import NativeCommands

        reached = self.root / "runtime-reached"
        self.python.write_text(
            f"#!{sys.executable}\nfrom pathlib import Path\n"
            f"Path({str(reached)!r}).write_text('reached')\n"
            'print(\'{"state":"stopped"}\')\n'
        )
        commands = NativeCommands(self.application, self.root)
        self.assertEqual(
            commands.request("status", self.root / "instance"), {"state": "stopped", "reason": ""}
        )
        self.assertTrue(reached.exists())
        reached.unlink()
        (self.root / f".{self.application.name}.branespace-update-pending").touch()
        result = commands.request("status", self.root / "instance")
        self.assertEqual(result, {"state": "needs_attention", "reason": "operation_unverified"})
        self.assertFalse(reached.exists())

    def test_prelease_old_image_cannot_adopt_a_replacement_after_update(self):
        import fcntl

        source = Path(__file__).resolve().parents[4] / "tools/web_shell/linux/Branespace.c"
        wrapper = self.root / "paused_entry.c"
        wrapper.write_text(
            '#define main branespace_entry\n#include "' + str(source) + '"\n'
            "#undef main\n#include <signal.h>\n"
            "int main(int argc, char **argv) { raise(SIGSTOP); return branespace_entry(argc, argv); }\n"
        )
        compiled = subprocess.run(
            [
                "/usr/bin/cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(wrapper),
                str(source.with_name("application_guard.c")),
                str(source.with_name("fingerprint.c")),
                str(source.parents[1] / "native/application_guard.c"),
                str(source.parents[1] / "native/update_custody.c"),
                str(source.parents[1] / "native/application_lease.c"),
                str(source.parents[1] / "native/update_holder.c"),
                str(source.parents[1] / "package_linux/consumer_registry.c"),
                str(source.parents[1] / "package_linux/consumer_command.c"),
                str(source.parents[1] / "package_linux/owner_inspection.c"),
                str(source.parents[1] / "package_linux/owner_update.c"),
                str(source.parents[1] / "package_linux/transaction.c"),
                "-o",
                str(self.launcher),
            ],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(compiled.returncode, 0, compiled.stderr.decode())
        process = subprocess.Popen(
            [str(self.launcher)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.environment,
        )
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                pid, status = os.waitpid(process.pid, os.WNOHANG | os.WUNTRACED)
                if pid:
                    self.assertTrue(os.WIFSTOPPED(status))
                    break
                time.sleep(0.01)
            else:
                self.fail("fixture did not pause before native lease acquisition")
            with self.launcher.open("rb") as old:
                fcntl.flock(old, fcntl.LOCK_EX | fcntl.LOCK_NB)
                replacement = self.launcher.with_name("replacement")
                shutil.copyfile(self.binary, replacement)
                replacement.chmod(0o700)
                os.replace(replacement, self.launcher)
            process.send_signal(signal.SIGCONT)
            output, _error = process.communicate(timeout=5)
            self.assertEqual((process.returncode, output), (126, b""))
            self.assertEqual(self.run_launcher().returncode, 0)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)


if __name__ == "__main__":
    unittest.main()
