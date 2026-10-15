"""Native Linux process checks for the command shim, without a system Python dependency."""

import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(sys.platform == "linux", "Run the command shim on native Linux")
class LinuxLauncherTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.application = self.root / "Branespace user's application"
        self.launcher = self.application / "bin/branespace"
        self.launcher.parent.mkdir(parents=True)
        source = Path(__file__).resolve().parents[4] / "tools/web_shell/linux/branespace.sh"
        shutil.copyfile(source, self.launcher)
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


if __name__ == "__main__":
    unittest.main()
