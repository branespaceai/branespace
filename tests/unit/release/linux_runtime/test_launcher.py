"""Native Linux entry and custody checks, with a disposable interpreter fixture."""

import os
import platform
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.web_shell.linux.launcher import install_launcher
from tools.web_shell.native.commands import run_step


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

    def build_test_launcher(self, amend_command):
        payload = self.root / "fixture-launcher"
        payload.mkdir(mode=0o700)

        def run_fixture_build(command, **kwargs):
            return run_step(amend_command(command), **kwargs)

        with patch("tools.web_shell.linux.launcher.run_step", side_effect=run_fixture_build):
            install_launcher(payload, workspace=self.root)
        shutil.copyfile(payload / "bin/branespace", self.launcher)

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

    @unittest.skipUnless(platform.machine() == "aarch64", "AArch64 Linux auxiliary vector")
    def test_numeric_runtime_selection_uses_kernel_sme_and_sve_for_cli_and_desktop(self):
        auxv = self.root / "auxv.c"
        auxv.write_text(
            "#include <stdlib.h>\n#include <sys/auxv.h>\n"
            "unsigned long __wrap_getauxval(unsigned long key) {\n"
            '  if (key == AT_HWCAP) return strtoul(getenv("TEST_HWCAP"), NULL, 0);\n'
            '  if (key == AT_HWCAP2) return strtoul(getenv("TEST_HWCAP2"), NULL, 0);\n'
            "  return 0;\n}\n"
        )
        self.build_test_launcher(lambda command: [*command, "-Wl,--wrap=getauxval", str(auxv)])
        desktop = self.launcher.with_name("branespace-desktop")
        shutil.copy2(self.launcher, desktop)
        (self.application / "desktop").mkdir()
        (self.application / "desktop/desktop_ui.py").touch()
        self.python.write_text('#!/bin/sh\nprintf "%s" "${OPENBLAS_CORETYPE-unset}"\n')
        for sve, sme in ((False, False), (True, False), (False, True), (True, True)):
            self.environment.update(TEST_HWCAP=str(int(sve) << 22), TEST_HWCAP2=str(int(sme) << 23))
            for entry in self.launcher, desktop:
                for inherited in (None, "NEOVERSEN1"):
                    with self.subTest(sve=sve, sme=sme, entry=entry.name, inherited=inherited):
                        if inherited is None:
                            self.environment.pop("OPENBLAS_CORETYPE", None)
                        else:
                            self.environment["OPENBLAS_CORETYPE"] = inherited
                        result = self.run_launcher(command=entry)
                        expected = "ARMV8" if sme and not sve else inherited or "unset"
                        self.assertEqual((result.returncode, result.stdout), (0, expected.encode()))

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

    def test_only_inherited_desktop_wake_capability_is_released_before_python(self):
        source = Path(__file__).resolve().parents[4] / "tools/web_shell/linux/Branespace.c"
        fixture = Path(__file__).resolve().parents[3] / "support/release/linux_capability_entry.c"
        self.build_test_launcher(
            lambda command: (
                [
                    f'-DBRANESPACE_TEST_ENTRY="{source}"' if arg == str(source) else arg
                    for arg in command
                ]
                + [str(fixture)]
            )
        )
        self.python.write_text('#!/bin/sh\nprintf "%s" "${TEST_CAPSET_OBSERVED-0}"\n')
        wake = 1 << 35
        # A permitted or effective bit in either word, another inherited bit,
        # or a privileged saved identity must never be treated as ordinary.
        for identity, inherited, permitted, effective, dropped in (
            ("ordinary", wake, 0, 0, True),
            ("ordinary", 0, 0, 0, False),
            ("ordinary", 1, 0, 0, False),
            ("ordinary", wake | 1, 0, 0, False),
            ("ordinary", wake | (1 << 36), 0, 0, False),
            ("ordinary", wake, 1, 0, False),
            ("ordinary", wake, wake, 0, False),
            ("ordinary", wake, 1, 1, False),
            ("ordinary", wake, wake, wake, False),
            ("root", wake, 0, 0, False),
            ("saved-root", wake, 0, 0, False),
            ("saved-root-group", wake, 0, 0, False),
        ):
            with self.subTest(identity=identity, capabilities=(inherited, permitted, effective)):
                self.environment.update(
                    TEST_IDENTITY=identity,
                    TEST_INHERITED=str(inherited),
                    TEST_PERMITTED=str(permitted),
                    TEST_EFFECTIVE=str(effective),
                )
                result = self.run_launcher()
                self.assertEqual((result.returncode, result.stdout), (0, b"1" if dropped else b"0"))
        self.environment.update(TEST_IDENTITY="ordinary", TEST_CAPGET_FAILURE="1")
        self.assertEqual(self.run_launcher().stdout, b"0")
        self.environment.pop("TEST_CAPGET_FAILURE")
        self.environment["TEST_CAPSET_FAILURE"] = "1"
        refused = self.run_launcher()
        self.assertEqual((refused.returncode, refused.stdout), (126, b""))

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
        self.build_test_launcher(
            lambda command: [str(wrapper) if arg == str(source) else arg for arg in command]
        )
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
