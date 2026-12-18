"""Inert coordinates and OS-command fixtures; never used by a real installer."""

import atexit
import base64
import hashlib
import json
import os
import platform
import re
import select
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from contextlib import closing
from dataclasses import replace
from functools import cache
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.desktop import bundles

_ALLOWLISTED_STDERR_MARKERS = (
    "RuntimeError",
    "TimeoutError",
    "PermissionError",
    "FileNotFoundError",
    "FileExistsError",
    "ConnectionError",
    "BrokenPipeError",
    "OSError",
    "ValueError",
    "AssertionError",
    "EACCES",
    "EPERM",
    "EADDRINUSE",
    "ENOENT",
    "EEXIST",
    "ETIMEDOUT",
    "ECONNREFUSED",
)
_INNER_PAIR_FAILURE_RE = re.compile(
    r"installed_pair Core ready failed "
    r"\(init=([0-9]+\.[0-9]{2}s), total=([0-9]+\.[0-9]{2}s), exit=(-?[0-9]+|None)"
)


def settle_fixture_process(
    process: subprocess.Popen[bytes],
    *,
    term_timeout: float = 2.0,
    kill_timeout: float = 5.0,
) -> bytes:
    if process.poll() is None:
        process.terminate()
        try:
            _, error = process.communicate(timeout=term_timeout)
            return error or b""
        except subprocess.TimeoutExpired:
            process.kill()
    _, error = process.communicate(timeout=kill_timeout)
    return error or b""


def format_fixture_startup_failure(
    error: bytes,
    *,
    label: str,
    phase: str,
    elapsed_seconds: float,
    returncode: int | None,
) -> str:
    text = (error or b"").decode("utf-8", errors="replace")
    markers = [token for token in _ALLOWLISTED_STDERR_MARKERS if token in text]
    if match := _INNER_PAIR_FAILURE_RE.search(text):
        child_phase = "core_ready_wait"
        inner = f"init={match.group(1)},total={match.group(2)},core_exit={match.group(3)}"
    else:
        child_phase = "child_bootstrap"
        inner = "none"
    return (
        f"{label} (phase={phase}, child_phase={child_phase}, "
        f"elapsed={elapsed_seconds:.2f}s, exit={returncode}, "
        f"inner={inner}, stderr_bytes={len(error or b'')}, markers={markers})"
    )


def await_fixture_startup_line(
    testcase,
    process: subprocess.Popen[bytes],
    *,
    timeout_seconds: float = 35.0,
    term_timeout: float = 2.0,
    timeout_label: str,
    early_exit_label: str,
) -> bytes:
    assert process.stdout is not None
    t_wait = time.monotonic()
    ready, _, _ = select.select([process.stdout], [], [], timeout_seconds)
    raw = process.stdout.readline() if ready else b""
    if not raw:
        error = settle_fixture_process(process, term_timeout=term_timeout)
        testcase.fail(
            format_fixture_startup_failure(
                error,
                label=early_exit_label if ready else timeout_label,
                phase="early_exit" if ready else "startup_timeout",
                elapsed_seconds=time.monotonic() - t_wait,
                returncode=process.returncode,
            )
        )
    return raw


def coordinates(version="0.1.0rc1", architecture="arm64", os_version="27.0.1", *, bounded=False):
    lock = {
        "release": {"version": version},
        "qualified_host": {
            "architecture": architecture,
            "operating_system": "macos",
            "operating_system_version": os_version,
        },
    }
    if bounded:
        lock["qualified_host"].update(python_implementation="CPython", python_version="3.14.5")
    lock_bytes = json.dumps(lock).encode()
    record = {
        "schema_id": "branespace.web_shell_compatibility.v1",
        "schema_version": 1,
        "core": {"compatibility_lock_sha256": "sha256:" + hashlib.sha256(lock_bytes).hexdigest()},
        "envelope": {
            "operating_system": {
                "name": "macos",
                "architecture": architecture,
                "version": os_version,
            }
        },
    }
    if bounded:
        from tests.unit.release.web_shell_distribution.web_shell_fixtures import support_profile

        profile = support_profile()
        profile["architecture"] = architecture
        profile["operating_system"]["versions"] = {"minimum": "27.0", "maximum_exclusive": "28.0"}
        record["schema_id"] = "branespace.web_shell_compatibility.v2"
        record["schema_version"] = 2
        record["envelope"].update(
            support_profile=profile,
            runtime={
                "implementation": "cpython",
                "version": "3.14.5",
                "architecture": architecture,
                "platform": "darwin",
            },
            browser={"name": "safari", "version": "26.5.2"},
        )
    record_bytes = json.dumps(record).encode()
    return record_bytes, lock_bytes, "sha256:" + hashlib.sha256(record_bytes).hexdigest()


COMMAND_FIXTURE = r"""
import json, os, sys

def read_json(path):
    with open(path) as stream:
        return json.load(stream)

name, *args = sys.argv
name = os.path.basename(name)
state = read_json(os.environ['DELIVERY_FIXTURE'])
with open(state['journal'], 'a') as log:
    log.write(json.dumps([name, *args]) + '\n')
if name == 'uname': print('Darwin' if args == ['-s'] else state.get('machine', 'arm64'))
elif name == 'id': print(state.get('uid', 501))
elif name == 'sysctl': print(state.get('arm64', 1))
elif name == 'sw_vers': print(state.get('os_version', '27.0.1'))
elif name == 'stat': print(os.stat(args[-1]).st_size)
elif name == 'mktemp':
    from tempfile import mkdtemp
    print(mkdtemp(prefix='installer-', dir=state['root']))
elif name == 'curl':
    if state.get('download_error'): sys.exit(18)
    from shutil import copyfile
    copyfile(state['image'], args[args.index('--output') + 1])
    print(state.get('http_status', '200'), end='')
elif name == 'codesign':
    stage = 'app_signature' if args[-1].endswith('.app') else 'image_signature'
    if state.get(stage) == 'reject': sys.exit(1)
elif name == 'spctl':
    if args == ['--status']:
        print(state.get('policy', 'assessments enabled'))
    else:
        if state.get('assessment_error'): sys.exit(1)
        print(json.dumps({'assessment:verdict': state.get('verdict', True),
            'assessment:authority': {'assessment:authority:source': state.get('authority', 'Notarized Developer ID')}}))
elif name == 'hdiutil':
    if args[0] == 'detach':
        sys.exit(1 if state.get('detach_error') else 0)
    if state.get('attach_error'): sys.exit(1)
    from pathlib import Path
    mount = Path(args[args.index('-mountpoint') + 1])
    if state.get('missing_app'): sys.exit(0)
    app = mount / 'Branespace.app'
    resources = app / 'Contents/Resources/release'
    resources.mkdir(parents=True)
    (app / 'Contents/Info.plist').write_text(json.dumps(state['plist']))
    (resources / 'shell-compatibility.json').write_text(state['record'] + (' ' if state.get('changed_record') else ''))
elif name == 'plutil':
    value = read_json(args[-1])
    for part in args[args.index('-extract') + 1].split('.'): value = value[part]
    if '-expect' in args and not isinstance(value, str): sys.exit(1)
    print(str(value).lower() if isinstance(value, bool) else value)
elif name == 'open':
    with open(state['opened'], 'w') as marker: marker.write('opened')
    if state.get('open_error'): sys.exit(1)
else: raise AssertionError(name)
"""


@cache
def _restart_archive():
    """Share only immutable Shell files. Each test owns its state, processes and mocks."""
    from tests.unit.release.web_shell_distribution.web_shell_fixtures import WebShellArtifactFixture

    with closing(WebShellArtifactFixture()) as fixture:
        artifact = fixture.build_artifact(
            replace(
                fixture.spec("restart-fixture.tar.gz"),
                server_runtime={
                    "architecture": platform.machine(),
                    "implementation": "cpython",
                    "platform": sys.platform,
                    "version": platform.python_version(),
                },
                operating_systems=(
                    {
                        "architecture": platform.machine(),
                        "name": "linux" if sys.platform == "linux" else "macos",
                        "version": platform.release()
                        if sys.platform == "linux"
                        else platform.mac_ver()[0],
                    },
                ),
            )
        )
        with tarfile.open(artifact.path, "r:gz") as archive:
            payloads = tuple(
                (member.name, archive.extractfile(member).read())
                for member in archive.getmembers()
                if member.isfile()
            )
        return artifact.manifest_bytes, payloads


def prepare_restart_release(test):
    from branespace.app.runtime.web_shell import processes, supervisor
    from branespace.app.runtime.web_shell.release_custody import VerifiedWebShellRelease

    manifest, payloads = _restart_archive()
    release = VerifiedWebShellRelease(
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        dict(payloads),
        json.loads(manifest),
        "0.1.0rc1",
    )
    test.enterContext(patch.object(supervisor, "verify_web_shell_release", return_value=release))
    spawn = processes._popen
    source = Path(__file__).resolve().parents[5]

    def from_source(command, **kwargs):
        # Exercise the actual changed source, not the development venv's
        # separately installed package. Child isolation/custody stay intact.
        if "--core-child" in command:
            command = [
                sys.executable,
                "-I",
                "-B",
                "-c",
                f"import sys;sys.path.insert(0,{str(source)!r});"
                "from branespace.app.runtime.web_shell.core_child import _core_child_main;"
                "sys.exit(_core_child_main(sys.argv[1:]))",
                *command[command.index("--core-child") + 1 :],
            ]
        return spawn(command, **kwargs)

    test.enterContext(patch.object(processes, "_popen", side_effect=from_source))
    return release


def write_restart_release(test, path, *, interpreter=None):
    release = prepare_restart_release(test)
    settings = {
        "manifest": release.manifest,
        "payloads": {
            name: base64.b64encode(data).decode() for name, data in release.archive_payloads.items()
        },
    }
    if interpreter is not None:
        settings["interpreter"] = str(interpreter)
    path.write_text(json.dumps(settings))


def native_core_fixture(arguments):
    """Preserve a disposable Core startup cause before its ready pipe closes."""
    import traceback
    from unittest.mock import patch

    from branespace.app.runtime.web_shell import core_child

    close = core_child._close_quietly

    def observed_close(descriptor):
        # The supervisor settles a failed child as soon as readiness ends. Emit
        # the fixture-only cause before that race can discard its traceback.
        if sys.exception() is not None:
            traceback.print_exc(limit=12)
            sys.stderr.flush()
        close(descriptor)

    with patch.object(core_child, "_close_quietly", side_effect=observed_close):
        return core_child._core_child_main(arguments)


def native_resume_fixture(root_path, real_python, bootstrap):
    """Synthetic release authentication around real native exec/Core/Shell.

    This substitutes installed-package coordinates, user-home lookup and Linux
    systemd's loaded-unit/login readback. Native exec, file custody, unit bytes and
    Core/Shell readiness remain real. No OS-manager activation is claimed here.
    It is never included in an application or called by an installer.
    """
    args = sys.argv[1:]
    prefix = ["-I", "-B", "-m", "branespace.app.runtime.custody.native_resume"]
    service = args[:7] == ["-I", "-B", "-m", "branespace", "shell", "service", "run"]
    if args[:4] != prefix and not service:
        if args[:4] == ["-I", "-B", "-m", "branespace"]:
            driver = (
                f"{bootstrap}import runpy;"
                "sys.argv[0]='branespace';runpy.run_module('branespace',run_name='__main__')"
            )
            os.execv(real_python, [real_python, "-I", "-B", "-c", driver, *args[4:]])
        os.execv(real_python, [real_python, *args])  # The packaged Shell bootstrap.

    from branespace.app.runtime.custody import native_resume
    from branespace.app.runtime.desktop import runner, systemd
    from branespace.app.runtime.desktop.selection import ServicePaths
    from branespace.app.runtime.web_shell import processes, supervisor
    from branespace.app.runtime.web_shell.release_custody import VerifiedWebShellRelease

    root = Path(root_path)
    settings = json.loads((root / "fixture-release.json").read_text())
    release = VerifiedWebShellRelease(
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        {key: base64.b64decode(value) for key, value in settings["payloads"].items()},
        settings["manifest"],
        "0.1.0rc1",
    )
    spawn = processes._popen
    resume = native_resume.resume
    start = runner.start_web_shell
    wrap_child = processes._child
    children = []

    def observed_child(*args, **kwargs):
        child = wrap_child(*args, **kwargs)
        children.append(child)
        return child

    def observed_resume(raw):
        try:
            return resume(raw)
        except Exception:
            import traceback

            traceback.print_exc(limit=6)
            raise

    def observed_start(*args, **kwargs):
        try:
            return start(*args, **kwargs)
        except BaseException:
            import traceback

            # This fixture contains only disposable state. Preserve the cause
            # even when the service records its bounded public startup status.
            traceback.print_exc(limit=6)
            for child in children:
                sys.stderr.write(f"\n{child.role} exit={child.process.poll()}\n")
                sys.stderr.write(child.errors.private_tail().decode(errors="replace"))
                sys.stderr.write(child.output.private_tail().decode(errors="replace"))
            raise

    def from_source(command, **kwargs):
        if "--core-child" in command:
            command = [
                real_python,
                "-I",
                "-B",
                "-c",
                f"{bootstrap}"
                "from tests.unit.release.web_shell_delivery.posix.fixtures import native_core_fixture;"
                "sys.exit(native_core_fixture(sys.argv[1:]))",
                *command[command.index("--core-child") + 1 :],
            ]
        return spawn(command, **kwargs)

    def login_readback(_service, program, *arguments):
        if (program, arguments) != (
            "/usr/bin/loginctl",
            ("show-user", str(os.getuid()), "--property=Linger", "--value"),
        ):
            raise AssertionError("Unexpected OS-manager command in native resume fixture")
        return subprocess.CompletedProcess([program, *arguments], 0, "no\n", "")

    if not service:
        (root / "resume-process.json").write_text(
            json.dumps({"pid": os.getpid(), "args": args[:4]})
        )
    sys.executable = settings["interpreter"]
    sys.argv = [prefix[-1], *args[4:]]
    with (
        patch.object(
            native_resume,
            "paths_for",
            return_value=ServicePaths(root / "home", root / "user", sys.platform),
        ),
        patch.object(supervisor, "verify_web_shell_release", return_value=release),
        patch.object(processes, "_popen", side_effect=from_source),
        patch.object(processes, "_child", side_effect=observed_child),
        patch.object(native_resume, "resume", side_effect=observed_resume),
        patch.object(runner, "start_web_shell", side_effect=observed_start),
        patch.object(
            systemd.SystemdUserService, "_command", autospec=True, side_effect=login_readback
        ),
        patch.object(
            systemd.SystemdUserService,
            "_state",
            autospec=True,
            side_effect=lambda service: {
                "LoadState": "loaded",
                "FragmentPath": str(service.paths.unit),
                "DropInPaths": "",
                "NeedDaemonReload": "no",
            },
        ),
    ):
        if service:
            raise SystemExit(runner.run(ServicePaths(root / "home", root / "user", sys.platform)))
        raise SystemExit(native_resume.main())


@cache
def _guard_build(platform):
    """Compile once per process. Tests only receive independent copies."""
    build = tempfile.TemporaryDirectory(prefix="brane-guard-cache-")
    root = Path(build.name)
    try:
        if platform == "linux":
            from tools.web_shell.linux.launcher import install_launcher

            install_launcher(root, workspace=root)
            binary, objects = root / "bin/branespace", ()
        else:
            binary, objects = _build_macos_guard(root)
    except BaseException:
        build.cleanup()
        raise
    atexit.register(build.cleanup)
    return binary, objects


def _build_macos_guard(cache_root):
    from tools.web_shell.distribution import desktop_app

    native = Path(desktop_app.__file__).resolve().parent.parent / "native"
    objects = []
    for implementation in (
        native / "application_lease.c",
        native / "update_custody.c",
        native / "application_guard.c",
        native.parent / "package_linux/consumer_registry.c",
        native.parent / "package_linux/consumer_command.c",
        native.parent / "package_linux/owner_inspection.c",
        native.parent / "package_linux/owner_update.c",
        native.parent / "package_linux/transaction.c",
        native.parent / "package_retirement/owners.c",
        native.parent / "package_retirement/guard.c",
        native.parent / "package_retirement/recovery_files.c",
        native.parent / "package_retirement/macos.c",
        native.parent / "linux/fingerprint.c",
        native.parent / "package_linux/manager_session.cpp",
        native.parent / "homebrew/native/files.cpp",
        native.parent / "homebrew/native/authentication.cpp",
        native.parent / "homebrew/native/replacement.cpp",
        native.parent / "homebrew/native/handoff_store.cpp",
        native.parent / "homebrew/native/handoff_ticket.cpp",
        native.parent / "homebrew/native/handoff.cpp",
    ):
        output = cache_root / (implementation.stem + ".o")
        compiler = ["clang++", "-std=c++20"] if implementation.suffix == ".cpp" else ["clang"]
        flags = ["-Wall", "-Wextra", "-Werror", "-O2"]
        subprocess.run(
            ["/usr/bin/xcrun", *compiler, *flags, "-c", implementation, "-o", output],
            capture_output=True,
            check=True,
            timeout=30,
        )
        objects.append((output, implementation.suffix == ".c"))
    binary = cache_root / "native-cli"
    subprocess.run(
        [
            "/usr/bin/xcrun",
            "swiftc",
            "-swift-version",
            "5",
            "-lc++",
            "-module-cache-path",
            str(cache_root / "module-cache"),
            "-import-objc-header",
            str(native / "application_lease.h"),
            *(obj for obj, _ in objects),
            str(Path(desktop_app.__file__).with_name("DesktopCLI.swift")),
            "-o",
            str(binary),
        ],
        capture_output=True,
        check=True,
        timeout=60,
    )
    return binary, tuple(objects)


class NativeApplicationGuardFixture:
    """Disposable compiled native helper and application bytes, without test cases."""

    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="brane-guard-build-")
        cls.addClassCleanup(cls.build.cleanup)
        cls.sources = {}
        root = Path(cls.build.name)
        binary, objects = _guard_build(sys.platform)
        if sys.platform == "linux":
            shutil.copytree(binary.parent.parent, root, dirs_exist_ok=True)
            cls.binary = root / "bin/branespace"
            return
        cls.binary = root / binary.name
        shutil.copy2(binary, cls.binary)
        cls.c_objects = []
        for obj, is_c in objects:
            destination = root / obj.name
            shutil.copyfile(obj, destination)
            if is_c:
                cls.c_objects.append(str(destination))

    def fixture_source(self, *, previous=False):
        """Share only precompiled code. Each service starts cold with its own home."""
        if previous not in self.sources:
            source = Path(tempfile.mkdtemp(dir=self.build.name))
            package = source / "branespace"
            shutil.copytree(
                Path(__file__).resolve().parents[5] / "branespace",
                package,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            if previous:
                (package / "disposable_previous_revision.py").write_text(
                    "# Prior fixture revision.\n"
                )
            command = [sys.executable, "-IB", "-m", "compileall", "-qq", package]
            subprocess.run(command, check=True, timeout=30)
            self.sources[previous] = source
        return self.sources[previous]

    def resume_script(self, *, capture_logs=False):
        roots = [str(self.fixture_source()), str(Path(__file__).resolve().parents[5])]
        bootstrap = f"import sys;sys.path[:0]={roots!r};"
        driver = (
            f"{bootstrap}from {__name__} import native_resume_fixture;"
            f"native_resume_fixture({str(self.root)!r},{sys.executable!r},{bootstrap!r})"
        )
        command = shlex.join([sys.executable, "-I", "-B", "-c", driver])
        redirect = f" >> {shlex.quote(str(self.root / 'service.log'))} 2>&1" if capture_logs else ""
        return f'#!/bin/sh\nexec {command} "$@"{redirect}\n'

    def setUp(self):
        self.root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="brane-guard-"))
        ).resolve()
        runtime = self._application_files("Branespace with spaces.app")
        runtime.write_text('#!/bin/sh\nprintf "RUNTIME_READY\\n"\nexec /bin/cat\n')
        runtime.chmod(0o700)
        self._guard_candidate(str(uuid4()), "candidate-version.txt", "next-version")

    def _application_files(self, name):
        self.app = self.root / name
        self.binaries = self.app / ("bin" if sys.platform == "linux" else "Contents/MacOS")
        self.binaries.mkdir(parents=True)
        names = (
            ("branespace-desktop", "branespace")
            if sys.platform == "linux"
            else ("Branespace", "BranespaceCLI")
        )
        for name in names:
            target = self.binaries / name
            shutil.copyfile(self.binary, target)
            target.chmod(0o700)
        self.resources = self.app if sys.platform == "linux" else self.app / "Contents/Resources"
        runtime = self.resources / "runtime/bin/python3.14"
        runtime.parent.mkdir(parents=True)
        self.guard = self.root / "BranespacePackageGuard"
        shutil.copyfile(self.binary, self.guard)
        self.guard.chmod(0o500)
        self.marker = self.root / f".{self.app.name}.branespace-update-pending"
        return runtime

    def _guard_candidate(self, update_id, filename, version):
        self.candidate = self.root / "Candidate.app"
        shutil.copytree(self.app, self.candidate)
        self.version_path = self.resources.relative_to(self.app) / filename
        (self.candidate / self.version_path).write_text(version)
        self.request = {
            "schema": "branespace.application_guard_request.v1",
            "mode": "begin",
            "application": str(self.app),
            "owner": "direct",
            "update_id": update_id,
            "previous_sha256": bundles.fingerprint(self.app),
            "candidate_sha256": bundles.fingerprint(self.candidate),
            "registrations_sha256": "c" * 64,
        }

    def request_bytes(self, **changes):
        return json.dumps(
            self.request | changes, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()

    def settle(self, process):
        settle_fixture_process(process)

    def start_guard(self, **changes):
        payload = self.request_bytes(**changes)
        process = subprocess.Popen(
            [str(self.guard), "--branespace-application-guard", str(len(payload))],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.settle, process)
        process.stdin.write(payload)
        process.stdin.flush()
        ready, _, _ = select.select([process.stdout], [], [], 10)
        self.assertTrue(ready, "native guard must return a bounded result")
        response = process.stdout.readline(4096)
        if not response:
            _, error = process.communicate(timeout=5)
            self.fail("guard could not retain custody: " + error.decode(errors="replace"))
        self.assertEqual(
            json.loads(response),
            {
                "schema": "branespace.application_guard_result.v1",
                "update_id": self.request["update_id"],
                "state": "held",
                "resumed": changes.get("mode") == "resume",
            },
        )
        self.assertIsNone(process.poll())
        return process

    def guard_result(self, **changes):
        payload = self.request_bytes(**changes)
        return subprocess.run(
            [str(self.guard), "--branespace-application-guard", str(len(payload))],
            input=payload,
            capture_output=True,
            timeout=10,
        )

    def reject_guard(self, **changes):
        result = self.guard_result(**changes)
        self.assertEqual(result.returncode, 126, result.stderr.decode(errors="replace"))
        self.assertEqual(result.stdout, b"")
        return result

    def guard_command(self, action, **changes):
        request = {
            "schema": "branespace.application_guard_command.v1",
            "operation": action,
            "update_id": self.request["update_id"],
        } | changes
        payload = json.dumps(request, sort_keys=True, separators=(",", ":")).encode()
        return len(payload).to_bytes(4, "big") + payload

    def inspect_candidate(self, process, operation="verify_candidate"):
        process.stdin.write(self.guard_command(operation))
        process.stdin.flush()
        ready, _, _ = select.select([process.stdout], [], [], 10)
        self.assertTrue(ready, "native candidate inspection must return a bounded result")
        response = json.loads(process.stdout.readline(4096))
        self.assertEqual(response["update_id"], self.request["update_id"])
        self.assertEqual(response["schema"], "branespace.application_guard_result.v1")
        return response["state"]

    def completion_receipt(self):
        return self.root / (
            f".{self.app.name}.branespace-update-completed-{self.request['update_id']}"
        )

    def replace_candidate(self, *, symlinks=True):
        self.app.rename(self.root / "Retained.app")
        shutil.copytree(self.candidate, self.app, symlinks=symlinks)

    def assert_completed_readback(self):
        result = self.guard_result(mode="resume")
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertEqual(
            json.loads(result.stdout),
            {
                "schema": "branespace.application_guard_result.v1",
                "update_id": self.request["update_id"],
                "state": "completed",
                "resumed": True,
            },
        )

    def finish_guard(self, process):
        self.assertEqual(self.inspect_candidate(process, "complete_update"), "completed")
        output, error = process.communicate(timeout=5)
        self.assertEqual((process.returncode, output, error), (0, b"", b""))

    def close_guard(self, process):
        process.stdin.close()
        process.stdin = None
        _, error = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 75, error.decode(errors="replace"))

    def assert_entry_held(self):
        result = subprocess.run(
            [str(self.binaries / "BranespaceCLI")],
            input=b"",
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 126)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"update is unfinished", result.stderr)
