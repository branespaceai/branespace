import json
import plistlib
import shutil
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.custody import registration_update, registrations
from branespace.app.runtime.desktop import (
    application,
    bundles,
    management,
    replacement,
    runner,
    systemd,
)
from branespace.app.runtime.desktop.files import json_bytes, read_json, write_bytes
from branespace.app.runtime.desktop.launchd import LaunchAgent, definition
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, save
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    persist_installed_runtime_metadata,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from tests.unit.release.web_shell_delivery.posix.fixtures import NativeApplicationGuardFixture


def compile_inert_windows_task(script, output):
    # A bounded inert GUI-subsystem executable exercises Task Scheduler itself;
    # it creates no Core, Shell, installation, browser session or database.
    source = r"""
using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
public static class BranespaceTaskFixture {
  public static int Main(string[] args) {
    if (args.Length != 2 || args[0] != "--home") return 2;
    File.WriteAllText(args[1] + ".ready", "ready");
    var clock = Stopwatch.StartNew();
    while (!File.Exists(args[1] + ".stop") && clock.Elapsed.TotalSeconds < 45) Thread.Sleep(100);
    return File.Exists(args[1] + ".stop") ? 0 : 3;
  }
}
"""
    return script(
        r"""$ErrorActionPreference='Stop'
$request=[Console]::In.ReadToEnd()|ConvertFrom-Json
Add-Type -TypeDefinition $request.source -OutputAssembly $request.output -OutputType WindowsApplication
""",
        input_value=json.dumps({"source": source, "output": str(output)}),
    )


def prepared(test, *, platform="darwin"):
    root = Path(test.enterContext(tempfile.TemporaryDirectory())).resolve()
    home = ensure_home(root / "instance")
    user = root / "user"
    user.mkdir(mode=0o700)
    metadata = persist_installed_runtime_metadata(
        home,
        InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued(),
    )
    paths = ServicePaths(home, user, platform)
    paths.prepare()
    selection = DesktopSelection(
        WebShellLaunchSpec(
            compatibility_record_path=root / "release.json",
            expected_compatibility_record_sha256="sha256:" + "a" * 64,
            compatibility_lock_path=root / "lock.json",
            shell_archive_path=root / "shell.tar.gz",
            core_wheel_path=root / "core.whl",
            integration_contract_path=root / "contract.md",
            app_home=home,
        ),
        metadata.installation_id,
        Path(sys.executable).absolute(),
    )
    save(paths, selection)
    return paths, selection


class AppReplacementFixture:
    def setUp(self):
        self.paths, original = prepared(self)
        self.target = replacement.destination(self.paths)
        self.target.parent.mkdir(mode=0o700)
        self.source = self.paths.user_home / "Candidate.app"
        self._bundle(self.target, "a")
        self._bundle(self.source, "b")
        self.old_spec = self._spec(original.spec, self.target, "a")
        self.spec = self._spec(original.spec, self.source, "b")
        self.selected = replace(
            original,
            spec=self.old_spec,
            interpreter=self.target / "Contents/Resources/runtime/bin/python3.14",
        )
        write_bytes(self.paths.selection, json_bytes(self.selected.payload()), replace=True)
        LaunchAgent(self.paths).publish(self.selected)
        self.verify = self.enterContext(patch.object(bundles, "verify"))
        self.copy = self.enterContext(
            patch.object(
                bundles,
                "copy",
                side_effect=lambda source, target, **_kw: shutil.copytree(source, target),
            )
        )
        self.stop = self.enterContext(patch.object(management, "_stop"))
        self.foreground = self.enterContext(patch.object(application, "stop_foreground"))
        self.unused = self.enterContext(patch.object(bundles, "require_unused"))
        self.swap = self.enterContext(patch.object(bundles, "swap", side_effect=self.exchange))

    @staticmethod
    def _bundle(root, marker):
        resources = root / "Contents/Resources"
        resources.mkdir(parents=True, mode=0o700)
        native = root / "Contents/MacOS/BranespaceCLI"
        native.parent.mkdir(mode=0o700)
        # Inert native-entry metadata for unit publication; never executed.
        # Actual compiled image custody is exercised by native guard tests.
        native.write_bytes(bytes.fromhex("cffaedfe"))
        native.chmod(0o700)
        (root / "Contents/Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleIdentifier": "ai.branespace.desktop",
                    "CFBundleExecutable": "Branespace",
                    "CFBundlePackageType": "APPL",
                }
            )
        )
        manifest = resources / "desktop.json"
        manifest.write_bytes(
            json_bytes(
                {
                    "schema": application.APP_SCHEMA,
                    "compatibility_sha256": "sha256:" + marker * 64,
                }
            )
        )
        manifest.chmod(0o600)
        (resources / "content").write_text(marker)

    @staticmethod
    def _spec(spec, app, marker):
        resources = app / "Contents/Resources"
        return replace(
            spec,
            **{
                key: resources / "release" / name for key, name in application.RELEASE_FILES.items()
            },
            plugin_source_roots=(resources / "plugins",),
            expected_compatibility_record_sha256="sha256:" + marker * 64,
        )

    @staticmethod
    def exchange(target, staged):
        # Model a completed exchange. Native atomicity is tested separately on macOS.
        temporary = staged.parent / "exchange"
        target.rename(temporary)
        staged.rename(target)
        temporary.rename(staged)

    def confirm(self):
        return replacement.inspect(self.paths, self.spec)["expected_update"]

    def apply(self, expected=None):
        return replacement.apply(self.paths, self.spec, expected_update=expected or self.confirm())


class NormalDirectUpdateFixture(NativeApplicationGuardFixture):
    def setUp(self):
        from branespace.app.runtime.custody import direct_update, registration_update
        from branespace.app.runtime.desktop import systemd
        from branespace.app.runtime.desktop.selection import DesktopSelection, save
        from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
        from branespace.bootstrap.home.installed_runtime import (
            InstalledRuntimeMetadata,
            persist_installed_runtime_metadata,
        )

        with patch("tempfile.tempdir", "/tmp" if sys.platform == "linux" else "/private/tmp"):
            super().setUp()
        self.user = self.root / "user"
        self.user.mkdir(mode=0o700)
        target = self.user / (
            ".local/share/branespace/application"
            if sys.platform == "linux"
            else "Applications/Branespace.app"
        )
        target.parent.mkdir(mode=0o700, parents=True)
        self.app.rename(target)
        self.app, self.binaries = (
            target,
            target / ("bin" if sys.platform == "linux" else "Contents/MacOS"),
        )
        self.relative_resources = (
            Path(".") if sys.platform == "linux" else Path("Contents/Resources")
        )
        self.resources = target / self.relative_resources
        self.native_command = (
            Path("bin/branespace")
            if sys.platform == "linux"
            else Path("Contents/MacOS/BranespaceCLI")
        )
        self.home = self.initialize_home()
        self.paths = ServicePaths(self.home, self.user, sys.platform)
        self.paths.prepare()
        self.metadata = persist_installed_runtime_metadata(
            self.home,
            InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued(),
        )
        self.old_spec = WebShellLaunchSpec(
            **{
                key: self.resources / "release" / name
                for key, name in application.RELEASE_FILES.items()
            },
            expected_compatibility_record_sha256="sha256:" + "a" * 64,
            app_home=self.home,
            plugin_source_roots=(self.resources / "plugins",),
        )
        self.selected = DesktopSelection(
            self.old_spec,
            self.metadata.installation_id,
            self.resources / "runtime/bin/python3.14",
        )
        save(self.paths, self.selected)
        self.publish_definition(self.paths, self.selected)
        runner.record(self.paths, "stopped", attempts=[])
        self.spec = replace(
            self.old_spec,
            **{
                key: self.candidate / self.relative_resources / "release" / name
                for key, name in application.RELEASE_FILES.items()
            },
            expected_compatibility_record_sha256="sha256:" + "b" * 64,
            plugin_source_roots=(self.candidate / self.relative_resources / "plugins",),
        )
        self.verify = self.enterContext(patch.object(direct_update, "verify_web_shell_release"))
        self.enterContext(patch.object(registration_update, "verify_web_shell_release"))
        # The test process stands in for the portable candidate interpreter.
        # No storage, file guard, native exchange or registration gate is mocked.
        self.enterContext(
            patch.object(application, "app_spec", side_effect=lambda *_args: self.spec)
        )
        if sys.platform == "linux":
            # Offline fixture: exact saved unit bytes are real; only the loaded
            # manager readback is supplied here. Real systemd is rehearsed separately.
            self.enterContext(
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
                )
            )

    def initialize_home(self):
        from branespace.app.runtime.storage.selection import initialize_selected_core

        home = self.root / "home"
        initialize_selected_core(home)
        return home

    def publish_definition(self, paths, selected):
        from branespace.app.runtime.desktop import systemd
        from branespace.app.runtime.desktop.files import write_bytes

        if sys.platform == "linux":
            write_bytes(paths.unit, systemd.definition(paths, selected))
        else:
            LaunchAgent(paths).publish(selected)

    def inspect(self):
        from branespace.app.runtime.custody.direct_update import inspect_update

        return inspect_update(self.paths, self.spec)

    def apply(self, expected=None):
        from branespace.app.runtime.custody.direct_update import apply_update

        return apply_update(
            self.paths,
            self.spec,
            expected_update=expected or self.inspect()["expected_update"],
        )

    def prepare_real_service(self, *, capture_logs=False):
        import base64
        import shlex
        import socket
        from pathlib import Path

        from branespace.bootstrap.home.installed_runtime import replace_installed_runtime_metadata
        from tests.unit.release.web_shell_delivery.posix.test_native_custody_restart import (
            NativeCustodyRestartTests,
        )

        # A real available origin is selected once, before the first service.
        original_metadata = self.metadata
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.metadata = replace(self.metadata, shell_port=listener.getsockname()[1])
        replace_installed_runtime_metadata(
            self.home, expected=original_metadata, replacement=self.metadata
        )
        source = Path(__file__).resolve().parents[4]
        driver = (
            f"import sys;sys.path.insert(0,{str(source)!r});"
            "from tests.unit.release.web_shell_delivery.posix.fixtures import native_resume_fixture;"
            f"native_resume_fixture({str(self.root)!r},{sys.executable!r})"
        )
        for bundle in (self.app, self.candidate):
            runtime = bundle / self.relative_resources / "runtime/bin/python3.14"
            runtime.write_text(
                "#!/bin/sh\nexec "
                + shlex.join([sys.executable, "-I", "-B", "-c", driver])
                + ' "$@"'
                + (
                    " >> " + shlex.quote(str(self.root / "service.log")) + " 2>&1"
                    if capture_logs
                    else ""
                )
                + "\n"
            )
        release = NativeCustodyRestartTests.prepare_release(self)
        (self.root / "fixture-release.json").write_text(
            json.dumps(
                {
                    "manifest": release.manifest,
                    "payloads": {
                        key: base64.b64encode(value).decode()
                        for key, value in release.archive_payloads.items()
                    },
                    "interpreter": str(self.selected.interpreter),
                }
            )
        )
        self.service_log = (self.root / "service.log").open("w+b")
        self.addCleanup(self.service_log.close)

    def start_real_service(self):
        import subprocess
        import time

        self.prepare_real_service()
        self.service = subprocess.Popen(
            [
                str(self.app / self.native_command),
                "shell",
                "service",
                "run",
                "--home",
                str(self.home),
            ],
            stdin=subprocess.DEVNULL,
            stdout=self.service_log,
            stderr=self.service_log,
            env={"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
        )
        self.addCleanup(self.stop_real_service)
        deadline = time.monotonic() + 95  # Match desktop.management._wait_ready.
        while not (origin := management._origin(self.paths)):
            if (code := self.service.poll()) is not None or time.monotonic() >= deadline:
                state = runner.read_state(self.paths)
                failure = "timeout" if code is None else f"exit {code}"
                self.fail(f"Service startup {failure}: {state['state']} ({state['reason']})")
            time.sleep(0.05)
        self.assertEqual(origin, self.metadata.shell_origin)
        self.assertTrue(management._runner_active(self.paths))

    def stop_real_service(self):
        if self.service.poll() is None:
            self.service.terminate()
        self.service.wait(timeout=10)

    def add_consumer(self, *, previous_core=False):
        import subprocess
        from pathlib import Path

        from branespace.app.runtime.desktop.selection import save
        from branespace.app.runtime.storage.selection import initialize_selected_core
        from branespace.bootstrap.home.installed_runtime import (
            InstalledRuntimeMetadata,
            persist_installed_runtime_metadata,
        )

        home = self.root / "second-home"
        if previous_core:
            source = self.root / "previous-core"
            shutil.copytree(
                Path(__file__).resolve().parents[4] / "branespace",
                source / "branespace",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            (source / "branespace/disposable_previous_revision.py").write_text(
                "# Prior fixture revision.\n"
            )
            result = subprocess.run(
                [sys.executable, "-B", "-m", "branespace", "init", "--home", str(home)],
                cwd=source,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            initialize_selected_core(home)
        metadata = persist_installed_runtime_metadata(
            home, InstalledRuntimeMetadata.create(shell_port=49153).mark_initial_pairing_issued()
        )
        paths = ServicePaths(home, self.user, sys.platform)
        paths.prepare()
        selected = replace(
            self.selected,
            spec=replace(self.old_spec, app_home=home),
            installation_id=metadata.installation_id,
        )
        save(paths, selected)
        self.publish_definition(paths, selected)
        runner.record(paths, "needs_attention", attempts=[1.0], reason="recovery_limit")
        return paths


def packaged_selection(test):
    paths, selected = prepared(test)
    bundle = paths.home.parent / "Branespace with spaces.app"
    resources = bundle / "Contents/Resources"
    executable = bundle / "Contents/MacOS/BranespaceCLI"
    executable.parent.mkdir(parents=True, mode=0o700)
    executable.write_bytes(b"\xcf\xfa\xed\xfe" + bytes(16))
    executable.chmod(0o700)
    selected = replace(
        selected,
        interpreter=resources / "runtime/bin/python3.14",
        spec=replace(
            selected.spec,
            compatibility_record_path=resources / "release/shell-compatibility.json",
        ),
    )
    write_bytes(paths.selection, json.dumps(selected.payload()).encode("utf-8"), replace=True)
    return paths, selected, executable


def startup_file(paths):
    return paths.unit if paths.platform == "linux" else paths.plist


def startup_definition(paths, selected):
    return (
        systemd.definition(paths, selected)
        if paths.platform == "linux"
        else definition(paths, selected)
    )


class RegisteredConsumerInventoryFixture:
    platform = "darwin"

    def setUp(self):
        self.paths, old = prepared(self, platform=self.platform)
        self.application = self.paths.user_home / "Applications/Branespace.app"
        resources = self._resources(self.application)
        resources.mkdir(parents=True)
        self.selection = self._selection(old, resources)
        write_bytes(self.paths.selection, json_bytes(self.selection.payload()), replace=True)
        write_bytes(startup_file(self.paths), startup_definition(self.paths, self.selection))

    def _resources(self, app):
        return app if self.platform == "linux" else app / "Contents/Resources"

    def _selection(self, old, resources):
        release_files = {
            field: resources / "release" / filename
            for field, filename in application.RELEASE_FILES.items()
        }
        return replace(
            old,
            interpreter=resources / "runtime/bin/python3.14",
            spec=replace(old.spec, **release_files, plugin_source_roots=(resources / "plugins",)),
        )

    def add_consumer(self, name="other", *, different_app=False):
        home = ensure_home(self.paths.home.parent / name)
        metadata = persist_installed_runtime_metadata(
            home, InstalledRuntimeMetadata.create(shell_port=49153).mark_initial_pairing_issued()
        )
        paths = replace(self.paths, home=home)
        paths.prepare()
        selected = replace(
            self.selection,
            installation_id=metadata.installation_id,
            spec=replace(self.selection.spec, app_home=home),
        )
        if different_app:
            selected = self._selection(
                selected, self._resources(self.application.with_name("Another.app"))
            )
        write_bytes(paths.selection, json_bytes(selected.payload()))
        write_bytes(startup_file(paths), startup_definition(paths, selected))
        return paths, selected

    def snapshot(self):
        return registrations.registered_consumers(self.paths, self.application)


class NormalUpdateRegistrationFixture(RegisteredConsumerInventoryFixture):
    def setUp(self):
        super().setUp()
        self.binding = CoreStorageBinding(
            provider_id="storage.sqlite",
            profile="personal",
            contract_id="core.storage.v1",
            artifact_digest="a" * 64,
            destination="instance.sqlite3",
            store_id=str(uuid4()),
            history_id=str(uuid4()),
            initialization_id=str(uuid4()),
            initial_artifact_digest="a" * 64,
        )
        self.journal_path = self.paths.directory / "registration-update.json"
        self.plan = self.plan_for(self.selection)
        self.verify = self.enterContext(
            patch.object(registration_update, "verify_web_shell_release")
        )
        self.capture = self.enterContext(
            patch.object(
                registration_update, "capture_settled_binding", return_value=self.plan.storage_after
            )
        )
        self.select = self.enterContext(
            patch.object(
                registration_update, "selected_core_binding", return_value=self.plan.storage_after
            )
        )

    @contextmanager
    def custody_snapshot(self):
        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            yield snapshot, custody

    def plan_for(self, selected):
        after_spec = replace(
            selected.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64
        )
        return registration_update.RegistrationUpdatePlan(
            str(uuid4()),
            selected,
            replace(selected, spec=after_spec),
            self.binding,
            replace(self.binding, artifact_digest="b" * 64, selection_revision=2),
            False,
        )

    def publish(self, snapshot, custody, plan=None):
        return registration_update.publish_registration_update(
            snapshot, plan or self.plan, custody=custody
        )

    def journal(self):
        return read_json(self.journal_path)
