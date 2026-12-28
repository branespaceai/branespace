import hashlib
import json
import os
import platform
import plistlib
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.unit.release.web_shell_delivery.posix.fixtures import await_fixture_startup_line
from tools.web_shell.distribution import desktop_app


class DesktopAppPackagingTests(unittest.TestCase):
    def root(self):
        return Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_runtime_links_must_be_relocatable_and_contained(self):
        root = self.root()
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        (runtime / "python3.14").write_text("runtime")
        link = runtime / "python3"
        link.symlink_to("python3.14")
        desktop_app.check_runtime_tree(runtime)
        for target in (root / "runtime/python3.14", Path("../outside")):
            link.unlink()
            link.symlink_to(target)
            with self.assertRaises((desktop_app.AppBuildError, FileNotFoundError)):
                desktop_app.check_runtime_tree(runtime)

    def prepared_runtime(self, *, with_library=False):
        root = self.root()
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        resources = root / "resources"
        resources.mkdir(mode=0o700)
        starter = resources / "starter-plugins.json"
        starter.write_bytes(b"starter inventory")
        starter.chmod(0o600)
        files = {}
        if with_library:
            library = runtime / "library.dylib"
            library.write_bytes(b"prepared signed bytes")
            library.chmod(0o600)
            files[library.name] = {
                "sha256": hashlib.sha256(library.read_bytes()).hexdigest(),
                "size": library.stat().st_size,
                "mode": 0o600,
            }
        marker = runtime / "desktop-runtime.json"
        marker.write_text(
            json.dumps(
                {
                    "schema": "branespace.desktop_runtime_preparation.v1",
                    "release_qualified": False,
                    "starter_inventory_sha256": hashlib.sha256(starter.read_bytes()).hexdigest(),
                    "files": files,
                }
            )
        )
        marker.chmod(0o600)
        desktop_app.check_prepared_starter_inventory(runtime, resources)
        return runtime, resources

    def test_prepared_runtime_cannot_be_combined_with_different_starter_requirements(self):
        runtime, resources = self.prepared_runtime()
        starter = resources / "starter-plugins.json"
        starter.write_bytes(b"different requirements")
        with self.assertRaisesRegex(desktop_app.AppBuildError, "inputs differ"):
            desktop_app.check_prepared_starter_inventory(runtime, resources)

    def test_prepared_runtime_rejects_changed_bytes_without_normalizing_permissions(self):
        runtime, resources = self.prepared_runtime(with_library=True)
        library = runtime / "library.dylib"
        library.chmod(0o644)
        with self.assertRaisesRegex(desktop_app.AppBuildError, "inventory"):
            desktop_app.check_prepared_starter_inventory(runtime, resources)
        self.assertEqual(library.stat().st_mode & 0o777, 0o644)
        library.chmod(0o600)
        library.write_bytes(b"changed native bytes")
        with self.assertRaisesRegex(desktop_app.AppBuildError, "inventory"):
            desktop_app.check_prepared_starter_inventory(runtime, resources)

    def test_fifo_and_hardlink_are_rejected(self):
        runtime = self.root()
        path = runtime / "entry"
        os.mkfifo(path, 0o600)
        with self.assertRaises(desktop_app.AppBuildError):
            desktop_app.check_runtime_tree(runtime)
        path.unlink()
        path.write_text("binary")
        os.link(path, runtime / "alias")
        with self.assertRaises(desktop_app.AppBuildError):
            desktop_app.check_runtime_tree(runtime)

    def test_existing_app_is_never_overwritten(self):
        root = self.root()
        app = root / "Branespace.app"
        app.mkdir()
        sentinel = app / "existing"
        sentinel.write_text("preserve")
        with self.assertRaises(desktop_app.AppBuildError):
            desktop_app.build_app(
                runtime=root / "runtime",
                release=root / "release",
                expected_digest="",
                bundle_build=1,
                output=app,
                plugin_sources=(),
            )
        self.assertEqual(sentinel.read_text(), "preserve")

    def test_bundle_verification_uses_its_bundled_command_launcher(self):
        root = self.root()
        workspace = root / ("deep-build-directory-" * 8)
        app = workspace / "Branespace.app"
        with patch.object(
            desktop_app,
            "_run",
            side_effect=[platform.machine().encode(), b"{}", b'{"state":"verified"}'],
        ) as run:
            desktop_app.verify_app(app, environment={"HOME": str(root)}, workspace=workspace)
        command = run.call_args.args[0]
        self.assertEqual(
            command[:4],
            [
                str(app / "Contents/MacOS/BranespaceCLI"),
                "shell",
                "desktop",
                "verify",
            ],
        )
        self.assertNotIn("PYTHONPATH", run.call_args.kwargs["environment"])
        unused_home = Path(command[command.index("--home") + 1])
        self.assertFalse(unused_home.is_relative_to(workspace))
        self.assertLessEqual(len(os.fsencode(unused_home / "config/installed-runtime.sock")), 103)
        self.assertFalse(unused_home.parent.exists())

    def test_incomplete_release_cannot_be_reported_as_verified(self):
        root = self.root()
        for response in ({"state": "needs_attention"}, {"state": "verified", "extra": True}):
            with (
                patch.object(
                    desktop_app,
                    "_run",
                    side_effect=[platform.machine().encode(), b"{}", json.dumps(response).encode()],
                ),
                self.assertRaises(desktop_app.AppBuildError),
            ):
                desktop_app.verify_app(root / "App.app", environment={}, workspace=root)

    def test_mixed_native_and_python_architectures_are_rejected_before_launch(self):
        root = self.root()
        other = b"x86_64" if platform.machine() == "arm64" else b"arm64"
        with (
            patch.object(desktop_app, "_run", return_value=other) as run,
            self.assertRaisesRegex(desktop_app.AppBuildError, "architectures differ"),
        ):
            desktop_app.verify_app(root / "App.app", environment={}, workspace=root)
        run.assert_called_once()

    @unittest.skipUnless(sys.platform == "darwin", "macOS app packaging")
    def test_complete_assembly_preserves_both_launchers_on_case_insensitive_volumes(self):
        root = self.root()
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        release = root / "release"
        release.mkdir(mode=0o700)
        for name in desktop_app.RELEASE_FILES.values():
            path = release / name
            path.write_bytes(b"inert packaging input")
            path.chmod(0o600)
        output = root / "Branespace.app"

        def compile_launcher(command, **kwargs):
            if command[1] == "swiftc":
                linked = [arg for arg in command if arg.endswith(".o")]
                self.assertEqual(len(set(linked)), 20)
                self.assertTrue(all(Path(obj).is_file() for obj in linked))
            self.assertIn(
                command[:2],
                (
                    ["/usr/bin/xcrun", "swiftc"],
                    ["/usr/bin/xcrun", "clang"],
                    ["/usr/bin/xcrun", "clang++"],
                ),
            )
            Path(command[-1]).write_bytes(Path(command[-3]).name.encode())
            return b""

        def verify_launchers(app, **kwargs):
            binaries = app / "Contents/MacOS"
            info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
            icon = app / "Contents/Resources" / info["CFBundleIconFile"]
            self.assertEqual(
                icon.read_bytes(),
                (desktop_app.ROOT / "shell/desktop/icons/Branespace.icns").read_bytes(),
            )
            self.assertEqual(
                (binaries / info["CFBundleExecutable"]).read_bytes(), b"DesktopApp.swift"
            )
            self.assertEqual((binaries / "BranespaceCLI").read_bytes(), b"DesktopCLI.swift")
            self.assertEqual(len({path.name.casefold() for path in binaries.iterdir()}), 2)
            self.assertFalse(
                os.path.samefile(binaries / info["CFBundleExecutable"], binaries / "BranespaceCLI")
            )

        with (
            patch.object(desktop_app, "capture_starter_plugins"),
            patch.object(
                desktop_app,
                "release_coordinates",
                return_value=SimpleNamespace(
                    architecture=platform.machine(),
                    plist_values=lambda: {"CFBundleVersion": "1"},
                ),
            ),
            patch.object(desktop_app, "_run", side_effect=compile_launcher),
            patch.object(desktop_app, "verify_app", side_effect=verify_launchers) as verify,
        ):
            desktop_app.build_app(
                runtime=runtime,
                release=release,
                expected_digest="sha256:" + hashlib.sha256(b"inert packaging input").hexdigest(),
                bundle_build=1,
                output=output,
                plugin_sources=(),
            )
        self.assertEqual(verify.call_count, 2)
        verify_launchers(output)
        self.assertEqual(
            (output / "Contents/Resources/package-bootstrap.txt").read_text(),
            desktop_app.package_root_template(),
        )


@unittest.skipUnless(sys.platform == "darwin", "native macOS command launcher")
class DesktopCommandLauncherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.unit.release.web_shell_delivery.posix.fixtures import (
            NativeApplicationGuardFixture,
            link_test_cli,
        )

        # Reuse the complete native build so launcher tests link the same
        # package/control entries as the production CLI.
        NativeApplicationGuardFixture.setUpClass.__func__(cls)
        cls.binary = Path(cls.build.name) / "branespace"
        # A disposable constructor pauses before production entry so a test can
        # replace the executable while the original native image is mapped.
        pause_source = Path(cls.build.name) / "pause.c"
        pause_source.write_text(
            "#include <signal.h>\n#include <stdlib.h>\n"
            "__attribute__((constructor)) static void pause_entry(void) { "
            'if (getenv("BRANE_TEST_PAUSE_ENTRY")) raise(SIGSTOP); }\n'
        )
        objects = sorted(cls.binary.parent.glob("*.o"))
        pause_object = cls.binary.parent / "pause.o"
        subprocess.run(
            ["/usr/bin/xcrun", "clang", "-c", str(pause_source), "-o", str(pause_object)],
            capture_output=True,
            check=True,
            timeout=30,
        )
        link_test_cli(cls.binary, [*objects, pause_object])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app = self.root / "Branespace with spaces.app"
        self.command = self.app / "Contents/MacOS/BranespaceCLI"
        self.command.parent.mkdir(parents=True)
        shutil.copyfile(self.binary, self.command)
        self.command.chmod(0o700)
        self.runtime = self.app / "Contents/Resources/runtime/bin/python3.14"
        self.runtime.parent.mkdir(parents=True)
        self.runtime.write_text(
            '#!/bin/sh\nprintf "%s\\0" "$@"\nprintf "cwd=%s\\0" "$PWD"\n/bin/cat\nexit 23\n'
        )
        self.runtime.chmod(0o700)
        self.cwd = self.root / "unrelated"
        self.cwd.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()

    def invoke(self, command, *arguments):
        return subprocess.run(
            [str(command), *arguments],
            input=b"terminal input",
            capture_output=True,
            cwd=self.cwd,
            env={"PATH": str(self.bin), "HOME": str(self.root)},
            timeout=10,
            check=False,
        )

    def assert_forwarded(self, result, *arguments):
        expected = ["-I", "-B", "-m", "branespace", *arguments, "cwd=" + str(self.cwd)]
        self.assertEqual(
            result.stdout, b"\0".join(s.encode() for s in expected) + b"\0terminal input"
        )
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.returncode, 23)

    def test_arguments_io_working_directory_and_exit_status_are_preserved(self):
        arguments = ("--name", "two words", "Žluťoučký", "$(not-a-command);*", "")
        self.assert_forwarded(self.invoke(self.command, *arguments), *arguments)

    def test_login_command_reaches_the_same_native_entry_before_python(self):
        from branespace.app.runtime.desktop.launchd import definition

        resources = self.app / "Contents/Resources"
        selected = SimpleNamespace(
            interpreter=self.runtime,
            spec=SimpleNamespace(
                compatibility_record_path=resources / "release/shell-compatibility.json"
            ),
        )
        paths = SimpleNamespace(label="disposable", home=self.root / "home", user_home=self.root)
        command = plistlib.loads(definition(paths, selected))["ProgramArguments"]
        self.assertEqual(command[0], str(self.command))
        self.assert_forwarded(self.invoke(command[0], *command[1:]), *command[1:])

    def test_path_symlink_chain_uses_the_apps_runtime(self):
        alias = self.bin / "relative link"
        alias.symlink_to(os.path.relpath(self.command, self.bin))
        (self.bin / "branespace").symlink_to(alias.name)
        self.assert_forwarded(self.invoke("branespace", "--help"), "--help")

    def test_relocated_app_keeps_its_runtime(self):
        moved = self.root / "Relocated app.app"
        self.app.rename(moved)
        self.assert_forwarded(
            self.invoke(moved / "Contents/MacOS/BranespaceCLI", "status"), "status"
        )

    def start_command(self, **options):
        return subprocess.Popen(
            [str(self.command)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **options,
        )

    def test_python_replaces_launcher_and_receives_termination(self):
        self.runtime.write_text('#!/bin/sh\nprintf "%s\\n" "$$"\nexec /bin/sleep 30\n')
        process = self.start_command(cwd=self.cwd)
        try:
            ready, _, _ = select.select([process.stdout], [], [], 5)
            self.assertTrue(ready, "bundled runtime did not report its PID")
            self.assertEqual(int(process.stdout.readline()), process.pid)
            process.terminate()
            process.communicate(timeout=5)
            self.assertEqual(process.returncode, -15)
        finally:
            self.settle_process(process)

    def assert_rejected(self, command, reason):
        result = self.invoke(command)
        self.assertEqual(result.returncode, 126)
        self.assertEqual(result.stdout, b"")
        self.assertIn(reason, result.stderr)

    def test_missing_runtime_fails_without_searching_path(self):
        self.runtime.unlink()
        fallback = self.bin / "python3.14"
        fallback.write_text("#!/bin/sh\nprintf ambient-python-ran\n")
        fallback.chmod(0o700)
        self.assert_rejected(self.command, b"bundled Python runtime could not start")

    def test_copied_launcher_without_bundle_is_rejected(self):
        stray = self.bin / "branespace"
        shutil.copy2(self.command, stray)
        self.assert_rejected(stray, b"link to it instead of copying it")

    def marker(self):
        return self.app.parent / f".{self.app.name}.branespace-update-pending"

    def test_every_pending_marker_type_blocks_before_python_without_clearing_it(self):
        marker = self.marker()
        for kind in ("file", "directory", "dangling_link", "fifo"):
            with self.subTest(kind=kind):
                if kind == "file":
                    marker.write_bytes(b"interrupted exact update fixture")
                elif kind == "directory":
                    marker.mkdir()
                elif kind == "dangling_link":
                    marker.symlink_to(self.root / "missing-intent")
                else:
                    os.mkfifo(marker, 0o600)
                self.assert_rejected(self.command, b"update is unfinished")
                self.assertTrue(os.path.lexists(marker))
                marker.rmdir() if kind == "directory" else marker.unlink()

    def test_installer_exclusion_blocks_before_replaceable_code(self):
        import fcntl

        with self.command.open("rb") as image:
            fcntl.flock(image, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assert_rejected(self.command, b"in use by an installer")
        self.assert_forwarded(self.invoke(self.command, "status"), "status")

    def hold_runtime(self):
        self.runtime.write_text('#!/bin/sh\nprintf "ready\\n"\nexec /bin/sleep 30\n')
        process = self.start_command()
        self.addCleanup(self.settle_process, process)
        ready, _, _ = select.select([process.stdout], [], [], 5)
        self.assertTrue(ready)
        self.assertEqual(process.stdout.readline(), b"ready\n")
        return process

    @staticmethod
    def settle_process(process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)

    def test_independent_native_readers_all_retain_custody_through_exec(self):
        import fcntl

        first = self.hold_runtime()
        second = self.hold_runtime()
        with self.command.open("rb") as image:
            with self.assertRaises(BlockingIOError):
                fcntl.flock(image, fcntl.LOCK_EX | fcntl.LOCK_NB)
            first.terminate()
            first.communicate(timeout=5)
            with self.assertRaises(BlockingIOError):
                fcntl.flock(image, fcntl.LOCK_EX | fcntl.LOCK_NB)
            second.terminate()
            second.communicate(timeout=5)
            fcntl.flock(image, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_prelease_old_image_cannot_adopt_replacement_after_update_completes(self):
        import fcntl
        import signal
        import time

        process = self.start_command(env={**os.environ, "BRANE_TEST_PAUSE_ENTRY": "1"})
        self.addCleanup(self.settle_process, process)
        deadline = time.monotonic() + 5
        stopped = False
        while time.monotonic() < deadline:
            pid, status = os.waitpid(process.pid, os.WNOHANG | os.WUNTRACED)
            if pid:
                stopped = os.WIFSTOPPED(status)
                break
            time.sleep(0.01)
        self.assertTrue(stopped, "fixture must pause before production lease acquisition")
        with self.command.open("rb") as original:
            fcntl.flock(original, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.marker().write_bytes(b"fixture update pending")
            replacement = self.command.with_name("replacement")
            shutil.copy2(self.binary, replacement)
            os.replace(replacement, self.command)
            self.assertNotEqual(os.fstat(original.fileno()).st_ino, self.command.stat().st_ino)
            self.marker().unlink()  # Exact fixture completion; not a product repair API.
        os.kill(process.pid, signal.SIGCONT)
        output, error = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 126)
        self.assertEqual(output, b"")
        self.assertIn(b"could not retain its application files", error)
        self.assert_forwarded(self.invoke(self.command, "status"), "status")

    def test_child_allowlist_retains_lease_after_native_parent_is_killed(self):
        import fcntl
        import time

        source_root = str(Path(desktop_app.__file__).resolve().parents[3])
        control_read, control_write = os.pipe()
        receipt_read, receipt_write = os.pipe()
        child_code = (
            "import os,sys\n"
            f"sys.path.insert(0, {source_root!r})\n"
            "from branespace.app.runtime.custody.application import application_child\n"
            "application_child({})\n"
            f"os.write({receipt_write}, b'R')\n"
            f"os.read({control_read}, 1)\n"
            f"os.write({receipt_write}, b'X')\n"
            "os._exit(0)\n"
        )
        self.runtime.write_text(
            f"#!{sys.executable}\n"
            "import sys,time\n"
            f"sys.path.insert(0, {source_root!r})\n"
            "from branespace.app.runtime.web_shell.processes import _popen\n"
            f"child = _popen([sys.executable, '-B', '-c', {child_code!r}], "
            f"pass_fds=({control_read}, {receipt_write}), environment={{'LC_ALL': 'C'}})\n"
            "time.sleep(30)\n"
        )
        process = None
        try:
            process = self.start_command(pass_fds=(control_read, receipt_write))
            os.close(control_read)
            control_read = -1
            os.close(receipt_write)
            receipt_write = -1
            ready, _, _ = select.select([receipt_read], [], [], 5)
            self.assertTrue(ready, "controlled child must observe the inherited native lease")
            self.assertEqual(os.read(receipt_read, 1), b"R")
            process.kill()  # Intentional fixture parent loss; never update readiness.
            process.communicate(timeout=5)
            with self.command.open("rb") as image:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(image, fcntl.LOCK_EX | fcntl.LOCK_NB)
                os.write(control_write, b"x")
                ready, _, _ = select.select([receipt_read], [], [], 5)
                self.assertTrue(ready)
                self.assertEqual(os.read(receipt_read, 1), b"X")
                deadline = time.monotonic() + 5
                while True:
                    try:
                        fcntl.flock(image, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            self.fail("exited controlled child still holds the native image")
                        time.sleep(0.01)
        finally:
            for descriptor in (control_read, control_write, receipt_read, receipt_write):
                if descriptor >= 0:
                    os.close(descriptor)
            if process is not None:
                self.settle_process(process)

    def test_inherited_descriptor_identity_cannot_be_rebound_or_forged_by_child_environment(self):
        from branespace.app.runtime.custody.application import (
            LEASE_ENV,
            ApplicationCustodyError,
            application_child,
        )

        with self.command.open("rb") as image:
            value = os.fstat(image.fileno())
            identity = f"{image.fileno()}:{value.st_dev}:{value.st_ino}"
            inputs = {"LC_ALL": "C", LEASE_ENV: "child-supplied-value"}
            with patch.dict(os.environ, {LEASE_ENV: identity}, clear=True):
                result = application_child(inputs, descriptors=(image.fileno(),))
                self.assertEqual(result["pass_fds"], (image.fileno(),))
                self.assertEqual(result["env"][LEASE_ENV], identity)
                self.assertFalse(os.get_inheritable(image.fileno()))
                self.assertEqual(inputs[LEASE_ENV], "child-supplied-value")
            invalid = (
                "",
                "1:2:3",
                identity + "\n",
                f"{image.fileno()}:{value.st_dev}:{value.st_ino + 1}",
            )
            for item in invalid:
                with (
                    patch.dict(os.environ, {LEASE_ENV: item}, clear=True),
                    self.assertRaises(ApplicationCustodyError),
                ):
                    application_child({})
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(
                    application_child(inputs), {"env": {"LC_ALL": "C"}, "pass_fds": ()}
                )

    def test_actual_agent_worker_receives_native_custody_through_clean_environment(self):
        source_root = str(Path(desktop_app.__file__).resolve().parents[3])
        worker = (
            "import os,fcntl\n"
            "identity=os.environ['BRANESPACE_APPLICATION_LEASE']\n"
            "fd,device,inode=map(int,identity.split(':'))\n"
            "value=os.fstat(fd)\n"
            "assert (value.st_dev,value.st_ino)==(device,inode)\n"
            "fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)\n"
            "assert 'PRIVATE_AMBIENT_CANARY' not in os.environ\n"
            "def handle(request,context): return None\n"
        )
        self.runtime.write_text(
            f"#!{sys.executable} -B\n"
            "import os,sys,tempfile\nfrom pathlib import Path\n"
            f"sys.path.insert(0,{source_root!r})\n"
            "from branespace.app.runtime.agent_worker.session import launch_agent_run_sequential_worker\n"
            "from tests.integration.extensions.runtime_agents.sequential_agent_worker_bootstrap_support "
            "import stage_recipe\n"
            "os.environ['PRIVATE_AMBIENT_CANARY']='not inherited'\n"
            "with tempfile.TemporaryDirectory() as root:\n"
            f" home,recipe=stage_recipe(Path(root),{{'sequential.py':{worker!r}}})\n"
            " session=launch_agent_run_sequential_worker(app_home=home,recipe=recipe)\n"
            " try:\n"
            "  assert session.is_ready\n"
            "  assert session.exact_pid!=os.getpid()\n"
            "  print('native-agent-ready')\n"
            " finally: session.close()\n"
        )
        result = self.invoke(self.command)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertEqual(result.stdout, b"native-agent-ready\n")

    def test_stopped_real_core_execs_native_holder_and_preserves_instance_custody(self):
        import fcntl
        import resource
        import socket
        import time
        from dataclasses import replace
        from uuid import uuid4

        from branespace.app.runtime.web_shell.control import (
            WebShellControlUnavailableError,
            WebShellUpdateRequest,
            _connect_control,
            request_installed_runtime_control,
        )
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )
        from branespace.app.runtime.web_shell.processes import WebShellRuntimeAlreadyActiveError
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        home_parent = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="bnh-", dir="/private/tmp"))
        ).resolve()
        _, hard_limit = resource.getrlimit(resource.RLIMIT_NOFILE)
        high_descriptor = (
            1024 if hard_limit == resource.RLIM_INFINITY else min(1024, hard_limit - 1)
        )
        self.assertGreaterEqual(high_descriptor, 255)
        sentinel_read, sentinel_write = os.pipe()
        self.addCleanup(os.close, sentinel_read)
        source_root = str(Path(desktop_app.__file__).resolve().parents[3])
        self.runtime.write_text(
            f"#!{sys.executable}\n"
            "import json,os,resource,sys\n"
            f"sys.path.insert(0,{source_root!r})\n"
            "from tests.integration.onboarding.test_server_update_preparation import NativeUpdateShutdownTests\n"
            "case=NativeUpdateShutdownTests()\n"
            f"with case.installed_pair(start_waiter=False,parent={str(home_parent)!r}) as values:\n"
            " home,session,waiter,core,shell=values\n"
            " _,hard=resource.getrlimit(resource.RLIMIT_NOFILE)\n"
            f" resource.setrlimit(resource.RLIMIT_NOFILE,({high_descriptor + 1},hard))\n"
            f" os.dup2({sentinel_write},{high_descriptor},inheritable=True)\n"
            f" os.close({sentinel_write})\n"
            f" resource.setrlimit(resource.RLIMIT_NOFILE,({min(512, high_descriptor // 2)},hard))\n"
            " print(json.dumps({'home':str(home),'generation':session._supervisor_lifetime_id,"
            "'core_port':session._core_listener.getsockname()[1],"
            "'shell_port':session._shell_listener.getsockname()[1]}),flush=True)\n"
            " session.wait()\n"
        )
        process = self.start_command(pass_fds=(sentinel_write,))
        os.close(sentinel_write)
        self.addCleanup(self.settle_process, process)
        raw = await_fixture_startup_line(
            self,
            process,
            timeout_seconds=35,
            timeout_label="real Core fixture must report its native endpoint",
            early_exit_label="native fixture exited before handoff preparation",
        )
        details = json.loads(raw)
        home = Path(details["home"])
        self.assertTrue(home.is_relative_to(home_parent))
        current = request_installed_runtime_control(
            home, WebShellUpdateRequest(str(uuid4()), "inspect_update")
        )
        request = WebShellUpdateRequest(
            str(uuid4()), "prepare_update", current.generation_id, str(uuid4()), "a" * 64
        )
        request_installed_runtime_control(home, request)
        inspect = replace(request, operation="inspect_update")
        deadline = time.monotonic() + 10
        while request_installed_runtime_control(home, inspect).state != "ready":
            self.assertLess(time.monotonic(), deadline, "Core must finish reversible preparation")
            time.sleep(0.02)
        stop = replace(request, operation="stop_update")
        request_installed_runtime_control(home, stop)
        # Inspection may lose one response when exec retires the Python control
        # thread. Re-observe this read; never replay the shutdown operation.
        with self.command.open("rb") as image:
            deadline = time.monotonic() + 15
            while True:
                self.assertIsNone(process.poll(), "native holder must retain the original process")
                try:
                    fcntl.flock(image, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    self.assertLess(time.monotonic(), deadline, "old application code must exit")
                    time.sleep(0.02)
            while True:
                if process.poll() is not None:
                    _, error = process.communicate(timeout=5)
                    self.fail("native holder exited: " + error.decode(errors="replace")[-1000:])
                try:
                    observed = request_installed_runtime_control(home, inspect, timeout_seconds=0.5)
                    break
                except WebShellControlUnavailableError:
                    self.assertLess(
                        time.monotonic(), deadline, "native inspection must become available"
                    )
                    time.sleep(0.02)
            self.assertEqual(observed.state, "stopped")
            readable, _, _ = select.select([sentinel_read], [], [], 1)
            self.assertTrue(readable, "native holder must close unrelated inherited descriptors")
            self.assertEqual(os.read(sentinel_read, 1), b"")
            self.assertEqual(request_installed_runtime_control(home, stop).state, "stopped")
            self.assertEqual(
                request_installed_runtime_control(
                    home, replace(stop, operation="cancel_update")
                ).state,
                "unavailable",
            )
            self.assertEqual(
                request_installed_runtime_control(
                    home, replace(inspect, generation_id=str(uuid4()))
                ).state,
                "unavailable",
            )
            with self.assertRaises(WebShellRuntimeAlreadyActiveError):
                _acquire_installed_runtime_lock(home)
            with self.assertRaises(CoreStorageUnavailable), personal_storage_maintenance(home):
                self.fail("native holder must still fence storage maintenance")
            for port in (details["core_port"], details["shell_port"]):
                with socket.socket() as competing, self.assertRaises(OSError):
                    competing.bind(("127.0.0.1", port))
            valid = inspect.to_payload()
            corrupt = [
                {**valid, "version": True},
                {**valid, "extra": "rejected"},
                {**valid, "operation": "release_update"},
                {**valid, "request_id": "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"},
            ]
            frames = [
                json.dumps(item, sort_keys=True, separators=(",", ":")).encode() for item in corrupt
            ]
            canonical = json.dumps(valid, sort_keys=True, separators=(",", ":")).encode()
            frames.extend((b"{" + canonical[1:-1] + b',"version":1}', b"\xff", b""))
            for frame in frames:
                with _connect_control(home, 1) as channel:
                    channel.sendall(len(frame).to_bytes(4, "big") + frame)
                    self.assertEqual(channel.recv(1), b"")
            self.assertEqual(request_installed_runtime_control(home, inspect).state, "stopped")
            self.assertIsNone(process.poll())
        process.terminate()  # Owned R&D holder only; not installer completion.
        process.communicate(timeout=5)
        with _acquire_installed_runtime_lock(home), personal_storage_maintenance(home):
            pass

    def test_failed_native_exec_keeps_original_gates_and_does_not_repeat(self):
        import socket
        from contextlib import ExitStack
        from uuid import uuid4

        from branespace.app.runtime.custody.application import LEASE_ENV
        from branespace.app.runtime.custody.handoff import prepare_update_handoff
        from branespace.app.runtime.web_shell.control import (
            WebShellUpdateResult,
            bind_installed_runtime_control,
        )
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )
        from branespace.app.runtime.web_shell.processes import WebShellRuntimeAlreadyActiveError
        from branespace.bootstrap.home.paths import ensure_home
        from branespace.bootstrap.storage.runtime import (
            personal_storage_maintenance,
            personal_storage_runtime,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with ExitStack() as stack:
            directory = Path(
                stack.enter_context(tempfile.TemporaryDirectory(prefix="bnh-", dir="/private/tmp"))
            )
            home = ensure_home(directory / "home")
            runtime = stack.enter_context(_acquire_installed_runtime_lock(home))
            storage = stack.enter_context(personal_storage_runtime(home))
            control = bind_installed_runtime_control(home)
            stack.callback(control.close)
            listeners = [control.socket]
            for _ in range(2):
                listener = stack.enter_context(socket.socket())
                listener.bind(("127.0.0.1", 0))
                listener.listen()
                listeners.append(listener)
            image = stack.enter_context(self.command.open("rb"))
            value = os.fstat(image.fileno())
            identity = f"{image.fileno()}:{value.st_dev}:{value.st_ino}"
            stack.enter_context(patch.dict(os.environ, {LEASE_ENV: identity}))
            holder = prepare_update_handoff(
                directory=directory, runtime_gate=runtime, storage_gate=storage, listeners=listeners
            )
            stack.callback(holder.close)
            result = WebShellUpdateResult(
                str(uuid4()), "stop_update", str(uuid4()), str(uuid4()), "a" * 64, "stopped"
            )
            with patch("os.execve", side_effect=OSError("fixture exec failure")) as execute:
                with self.assertLogs(
                    "branespace.app.runtime.custody.handoff", level="ERROR"
                ) as logged:
                    holder.perform(result)
                holder.perform(result)
                self.assertEqual(execute.call_count, 1)
                self.assertEqual(len(logged.records), 1)
            with self.assertRaises(WebShellRuntimeAlreadyActiveError):
                _acquire_installed_runtime_lock(home)
            with self.assertRaises(CoreStorageUnavailable), personal_storage_maintenance(home):
                self.fail("failed exec released original storage custody")


@unittest.skipUnless(sys.platform == "darwin", "native macOS window presentation")
class DesktopWindowLocationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.unit.release.web_shell_delivery.posix.fixtures import (
            NativeApplicationGuardFixture,
        )

        NativeApplicationGuardFixture.setUpClass.__func__(cls)
        root = Path(cls.build.name)
        source = Path(desktop_app.__file__).with_name("DesktopApp.swift")
        native = source.parent.parent / "native"
        # Compile the whole production window and its real native entries. Do not
        # launch it or acquire a real instance, service, browser or database.
        swiftc = [
            "/usr/bin/xcrun",
            "swiftc",
            "-swift-version",
            "5",
            "-framework",
            "AppKit",
            "-module-cache-path",
            str(root / "module-cache"),
        ]
        compiled = subprocess.run(
            [
                *swiftc,
                "-lc++",
                "-import-objc-header",
                str(native / "application_lease.h"),
                *map(str, sorted(root.glob("*.o"))),
                "-parse-as-library",
                str(native.parent / "delivery/MacOSUpdate.swift"),
                str(source),
                "-o",
                str(root / "native-gui"),
            ],
            capture_output=True,
            timeout=60,
        )
        if compiled.returncode:
            raise RuntimeError(compiled.stderr.decode())
        # Exercise location, reopening and update messages without starting AppKit.
        probe = root / "location.swift"
        probe.write_text(
            source.read_text().split("final class DesktopApp:", 1)[0]
            + """
struct NSApplication {}
final class DesktopApp {
    let installed = true
    var window: DesktopApp { self }
    var fronts = 0, opens = 0
    func makeKeyAndOrderFront(_ sender: Any?) { fronts += 1 }
    func openBranespace() { opens += 1 }
}
if CommandLine.arguments[1] == "message" {
    let data = FileHandle.standardInput.readDataToEndOfFile()
    let value = try JSONSerialization.jsonObject(with: data) as! [String: Any]
    print(desktopUpdateCheckMessage(value, installationOwner: CommandLine.arguments[2]))
    exit(0)
}
if CommandLine.arguments[1] == "reopen" {
    let app = DesktopApp()
    for visible in [true, false, true] {
        _ = app.applicationShouldHandleReopen(NSApplication(), hasVisibleWindows: visible)
    }
    print(app.fronts, app.opens)
    exit(0)
}
"""
            + "\nprint(desktopApplicationIsInstalled(application: "
            + 'URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: CommandLine.arguments[3] == "true"), '
            + 'userHome: URL(fileURLWithPath: CommandLine.arguments[2])) ? "installed" : "installer")\n'
        )
        cls.probe = root / "location-probe"
        subprocess.run(
            [*swiftc, str(probe), "-o", str(cls.probe)],
            capture_output=True,
            check=True,
            timeout=30,
        )

    def observation(self, app, home="/Users/example", *, directory=True):
        result = subprocess.run(
            [str(self.probe), app, home, str(directory).lower()],
            capture_output=True,
            check=True,
            timeout=5,
            env={"PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(result.stderr, b"")
        return result.stdout.strip()

    def test_reopening_the_installed_app_only_brings_its_window_forward(self):
        self.assertEqual(self.observation("reopen"), b"3 0")

    def test_shared_package_app_exposes_installed_controls_for_each_ordinary_user(self):
        for home in ("/Users/example", "/Users/Another Person", "/Users/žluťoučký"):
            with self.subTest(home=home):
                for directory in (True, False):
                    self.assertEqual(
                        self.observation("/Applications/Branespace.app", home, directory=directory),
                        b"installed",
                    )

    def test_personal_install_still_uses_the_current_users_app(self):
        self.assertEqual(
            self.observation("/Users/example/Applications/Branespace.app"), b"installed"
        )
        self.assertEqual(
            self.observation(
                "/Users/Another Person/Applications/Branespace.app", "/Users/Another Person"
            ),
            b"installed",
        )
        self.assertEqual(
            self.observation("/Users/someone-else/Applications/Branespace.app"), b"installer"
        )

    def test_downloaded_and_staged_candidates_remain_installer_windows(self):
        for path in (
            "/Volumes/Branespace/Branespace.app",
            "/Volumes/Branespace/Applications/Branespace.app",
            "/Users/example/Downloads/Branespace.app",
            "/private/tmp/candidates/application",
            "/Applications/Branespace.app.copy",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.observation(path), b"installer")

    def message(self, installation_owner="direct", **changes):
        value = {
            "state": "update_check",
            "status": "available",
            "installed_version": "1.0.0",
            "installed_revision": 1,
            "available_version": "1.1.0",
            "available_revision": 2,
            "checked_at": 1792540000,
            "proposal_sha256": "a" * 64,
            **changes,
        }
        result = subprocess.run(
            [str(self.probe), "message", installation_owner],
            input=json.dumps(value).encode(),
            capture_output=True,
            check=True,
            timeout=5,
        )
        self.assertEqual(result.stderr, b"")
        return result.stdout.decode()

    def test_available_no_newer_and_unconfigured_results_are_distinct(self):
        message = self.message()
        self.assertIn("1.1.0 (build 2) is available", message)
        self.assertIn("Installed: 1.0.0 (build 1)", message)
        self.assertIn("Checked:", message)
        command = "brew upgrade --cask branespaceai/tap/branespace"
        self.assertNotIn(command, message)
        self.assertIn(command, self.message("homebrew"))
        self.assertNotIn(command, self.message("homebrew", status="none"))
        self.assertNotIn(command, self.message("homebrew", available_version="invalid"))
        self.assertIn("No newer compatible version is listed", self.message(status="none"))
        self.assertIn("not configured", self.message(status="not_configured"))
        self.assertIn("does not support", self.message(status="unsupported"))

    def test_invalid_or_failed_checks_never_display_up_to_date_or_arbitrary_text(self):
        for changes in (
            {"status": "failed"},
            {"status": []},
            {"checked_at": True},
            {"available_version": "private/path"},
            {"available_version": "1.0.0\n"},
            {"available_revision": 0},
            {"installed_revision": 1.2},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(
                    self.message(**changes).strip(),
                    "The update check could not finish. Check your connection and try again.",
                )
