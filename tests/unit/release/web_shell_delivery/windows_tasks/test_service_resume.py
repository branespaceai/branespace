"""Windows update continuation: closed protocol and real same-user resource handoff.

Native tests substitute package/release admission and Task Scheduler dispatch;
private pipes, process identity, sockets, runtime/storage locks, journals and the
service runner are real. Resource-only tests use inert sessions. The separate
running continuation starts real Core/Shell against a fresh private SQLite home;
its release bytes/HTML and Scheduler dispatch remain explicit fixture substitutes.
"""

import hashlib
import http.client
import json
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import branespace
from branespace.app.runtime.custody import (
    adoption,
    application,
    application_guard,
    native_resume,
    registration_update,
)
from branespace.app.runtime.custody.handoff import WindowsListenerCustody
from branespace.app.runtime.desktop import runner, windows
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    directory,
    json_bytes,
    locked,
    write_bytes,
)
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, load, save
from branespace.app.runtime.web_shell import control, supervisor, windows_control
from branespace.app.runtime.web_shell.installed_endpoints import (
    _acquire_installed_runtime_lock,
    _reserve_loopback_listener,
)
from branespace.app.runtime.web_shell.processes import (
    WebShellLaunchError,
    WebShellLaunchSpec,
    WebShellRuntimeAlreadyActiveError,
)
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    load_installed_runtime_metadata,
    persist_installed_runtime_metadata,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage import runtime
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class ResumeProtocolTests(unittest.TestCase):
    def setUp(self):
        self.home = Path.cwd() / "inert-resume-protocol"
        self.paths = SimpleNamespace(home=self.home)
        self.selected = SimpleNamespace(
            installation_id=str(uuid4()), spec=SimpleNamespace(app_home=self.home)
        )
        self.evidence = {"phase": "selected", "after_sha256": "a" * 64}
        self.plan = SimpleNamespace(
            after=self.selected,
            was_running=True,
            update_id=str(uuid4()),
            evidence=lambda: {"after_sha256": "a" * 64},
        )
        self.events = []
        self.preparation = SimpleNamespace(
            snapshot=SimpleNamespace(
                _current_consumers=(SimpleNamespace(paths=self.paths, selection=self.selected),),
                require_current=Mock(),
            ),
            transfers={self.home: Mock()},
            storage={self.home: object()},
            runtimes={self.home: Mock()},
            runner_gates={self.home: Mock()},
        )
        self.receipt = SimpleNamespace(state="retired", listeners=Mock())
        self.message = {
            "schema": native_resume._WINDOWS_RESUME_SCHEMA,
            "request_id": str(uuid4()),
            "update_id": self.plan.update_id,
            "installation_id": self.selected.installation_id,
            "selection_sha256": "a" * 64,
        }
        self.channel = Mock()
        self.channel.__enter__ = Mock(return_value=self.channel)
        self.channel.__exit__ = Mock(return_value=False)
        self.channel.share_listeners.return_value = (b"core", b"shell")
        self.listener = Mock()
        self.listener.accept.return_value = (self.channel, None)
        self.enterContext(
            patch.object(windows_control, "WindowsControlListener", return_value=self.listener)
        )
        self.agent = self.enterContext(patch.object(windows, "WindowsUserTask")).return_value
        self.enterContext(
            patch.object(
                native_resume,
                "_windows_selected",
                return_value=(self.selected, self.evidence, object(), "b" * 64),
            )
        )
        self.enterContext(patch.object(runtime, "require_storage_maintenance"))
        self.proof = Mock()
        self.enterContext(
            patch.object(
                registration_update,
                "_windows_registration_completion",
                return_value=nullcontext(self.proof),
            )
        )
        self.enterContext(
            patch.object(
                native_resume, "_read", return_value={**self.plan.evidence(), "phase": "completed"}
            )
        )
        self.incoming = self.enterContext(patch.object(control, "receive_control_payload"))
        self.incoming.side_effect = [
            self.message,
            *[
                self.message | {"phase": phase}
                for phase in ("received", "reserved", "held", "running")
            ],
        ]
        self.outgoing = self.enterContext(
            patch.object(
                control,
                "send_control_payload",
                side_effect=lambda channel, value: self.events.append(value["phase"]),
            )
        )
        for owner, method, label in (
            (self.preparation.transfers[self.home], "offer_runtime", "offer"),
            (self.preparation.transfers[self.home], "yield_runtime", "yield"),
            (self.preparation.runtimes[self.home], "close", "runtime-close"),
            (self.preparation.runner_gates[self.home], "close", "runner-close"),
        ):
            getattr(owner, method).side_effect = lambda label=label: self.events.append(label)

    def invoke(self):
        return native_resume.restart_windows_registered_consumer(
            self.preparation,
            self.plan,
            self.receipt,
            b"exact-request",
            deadline=time.monotonic() + 5,
        )

    def test_exact_restart_reserves_receiver_before_yielding_and_requires_ready(self):
        self.assertEqual(self.invoke(), "completed")
        self.assertEqual(
            self.events,
            ["listeners", "offer", "reserve", "yield", "runtime-close", "runner-close", "released"],
        )
        self.agent.start.assert_called_once_with()
        self.agent.require_retirement_ready.assert_called_once_with(self.selected)
        self.assertEqual(self.proof.call_count, 2)
        self.listener.close.assert_called_once()

    def test_foreign_update_or_extra_process_field_cannot_receive_listeners(self):
        for changed in (self.message | {"update_id": str(uuid4())}, self.message | {"pid": 123}):
            with self.subTest(changed=changed):
                self.incoming.side_effect = [changed]
                with self.assertRaises(DesktopServiceError):
                    self.invoke()
        self.channel.share_listeners.assert_not_called()
        self.preparation.transfers[self.home].offer_runtime.assert_not_called()
        self.preparation.runtimes[self.home].close.assert_not_called()

    def test_lost_reservation_ack_keeps_exclusive_storage_and_runtime(self):
        self.incoming.side_effect = [
            self.message,
            self.message | {"phase": "received"},
            OSError("lost peer"),
        ]
        with self.assertRaises(OSError):
            self.invoke()
        self.preparation.transfers[self.home].yield_runtime.assert_not_called()
        self.preparation.runtimes[self.home].close.assert_not_called()
        self.agent.start.assert_called_once()

    def test_lost_ready_ack_never_stops_or_relaunches_the_new_service(self):
        self.incoming.side_effect = [
            self.message,
            *[self.message | {"phase": phase} for phase in ("received", "reserved", "held")],
            OSError("lost ready reply"),
        ]
        with self.assertRaises(OSError):
            self.invoke()
        self.agent.start.assert_called_once()
        self.agent.stop.assert_not_called()
        self.agent.remove.assert_not_called()
        self.preparation.runtimes[self.home].close.assert_called_once()

    def test_uncertain_scheduler_dispatch_never_waits_or_dispatches_again(self):
        self.agent.start.side_effect = OSError("unknown Scheduler outcome")
        with self.assertRaises(OSError):
            self.invoke()
        self.agent.start.assert_called_once()
        self.listener.accept.assert_not_called()
        self.preparation.transfers[self.home].offer_runtime.assert_not_called()

    def test_resume_endpoint_is_distinct_and_rejects_unregistered_purposes(self):
        api = SimpleNamespace(security=SimpleNamespace(user="S-1-5-21-1"))
        directory = Mock()
        directory.require.return_value.identity = (7, b"identity")
        normal = windows_control._address(api, directory)
        resume = windows_control._address(api, directory, "update-resume")
        self.assertNotEqual(normal, resume)
        self.assertEqual(normal, windows_control._address(api, directory, "runtime"))
        with self.assertRaises(OSError):
            windows_control._address(api, directory, "other")


class SelectedResumeAuthorityTests(unittest.TestCase):
    def setUp(self):
        temporary = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        root = temporary / "resume-authority"
        directory(root, private=True, create=True)
        self.paths = SimpleNamespace(
            platform="win32", home=root, directory=root, update_only=root / "update-only.json"
        )
        self.selected = SimpleNamespace(
            installation_id=str(uuid4()),
            payload=lambda: {"fixture": "selected"},
            spec=SimpleNamespace(expected_compatibility_record_sha256="sha256:" + "a" * 64),
        )
        binding = SimpleNamespace(to_bytes=lambda: b"binding")
        self.evidence = {
            "schema": registration_update._SCHEMA,
            "update_id": str(uuid4()),
            "installation_id": self.selected.installation_id,
            "was_running": True,
            "before_sha256": "b" * 64,
            "after_sha256": hashlib.sha256(json_bytes(self.selected.payload())).hexdigest(),
            "storage_before_sha256": "c" * 64,
            "storage_after_sha256": hashlib.sha256(b"binding").hexdigest(),
            "phase": "selected",
        }
        write_bytes(root / registration_update._FILENAME, json_bytes(self.evidence))
        self.enterContext(patch.object(native_resume, "load", return_value=self.selected))
        self.enterContext(
            patch.object(native_resume, "capture_settled_binding", return_value=binding)
        )
        self.request = self.enterContext(
            patch.object(native_resume, "read_bytes", return_value=b"original")
        )
        self.shared = self.enterContext(
            patch.object(native_resume.SharedPackageRegistration, "for_selection")
        ).return_value
        self.shared._command = root / "application/bin/Branespace.exe"
        record = (
            b"fixture\nsid\nlabel\ninstallation\n"
            + self.evidence["after_sha256"].encode()
            + b"\ndefinition\nactive\n"
        )
        self.shared._record.return_value = record
        before = record.replace(self.evidence["after_sha256"].encode(), b"b" * 64)
        self.decoded = self.enterContext(
            patch.object(
                application_guard,
                "windows_package_request",
                return_value=(None, root / "application", (before,), "a" * 64, "d" * 64),
            )
        )
        self.completed = self.enterContext(
            patch.object(
                application, "windows_update_completion", side_effect=lambda *args: nullcontext()
            )
        )
        self.task = self.enterContext(patch.object(windows, "WindowsUserTask")).return_value

    def test_exact_selected_record_requires_protected_completion_and_active_task_definition(self):
        selection, evidence, application_path, digest = native_resume._windows_selected(
            self.paths, request=b"original"
        )
        self.assertIs(selection, self.selected)
        self.assertEqual(evidence, self.evidence)
        self.completed.assert_called_once_with(application_path, evidence["update_id"], digest)
        self.shared.require_active.assert_called_once()
        self.task.require_definition.assert_called_once_with(self.selected)

    def test_final_selection_waits_for_transient_native_storage_binding_contention(self):
        from branespace.app.runtime.custody.registrations import _owner_preflight_temporary
        from branespace.app.runtime.storage.selection import initialize_selected_core
        from branespace.bootstrap.storage.files import _directory
        from branespace.bootstrap.storage.maintenance import capture_settled_binding

        # CI's credentialed launch clears TEMP; use the native owner's private scratch.
        if sys.platform == "win32":
            self.enterContext(_owner_preflight_temporary(purpose="package-update"))
        self.paths.home = ensure_home(self.paths.home / "contended-home")
        initialize_selected_core(self.paths.home)
        binding = capture_settled_binding(self.paths.home)
        self.evidence["storage_after_sha256"] = hashlib.sha256(binding.to_bytes()).hexdigest()
        write_bytes(
            self.paths.directory / registration_update._FILENAME,
            json_bytes(self.evidence),
            replace=True,
        )
        entered, released = threading.Event(), threading.Event()

        def hold_binding():
            with _directory(self.paths.home):
                entered.set()
                released.wait(5)

        def read_binding(home, **options):
            timer = threading.Timer(0.1, released.set)
            timer.start()
            try:
                return capture_settled_binding(home, **options)
            finally:
                timer.join()

        holder = threading.Thread(target=hold_binding)
        holder.start()
        try:
            self.assertTrue(entered.wait(5), "Binding lock was not acquired")
            with patch.object(native_resume, "capture_settled_binding", side_effect=read_binding):
                selected, evidence, _, _ = native_resume._windows_selected(self.paths)
            self.assertIs(selected, self.selected)
            self.assertEqual(evidence, self.evidence)
            self.assertEqual(capture_settled_binding(self.paths.home), binding)
        finally:
            released.set()
            holder.join(5)
        self.assertFalse(holder.is_alive())

    def test_changed_original_request_refuses_completion_before_public_checks(self):
        with self.assertRaises(DesktopServiceError):
            native_resume._windows_selected(self.paths, request=b"other")
        self.completed.assert_not_called()
        self.shared.require_active.assert_not_called()

    def test_original_public_subset_must_contain_this_exact_prior_selection(self):
        values = list(self.decoded.return_value)
        values[2] = (b"unrelated-record",)
        self.decoded.return_value = tuple(values)
        with self.assertRaises(DesktopServiceError):
            native_resume._windows_selected(self.paths)
        self.completed.assert_not_called()

    def test_already_completed_or_previously_stopped_journal_cannot_resume(self):
        for change in (
            {"phase": "completed"},
            {"was_running": False},
            {"after_sha256": "e" * 64},
            {"storage_after_sha256": "e" * 64},
        ):
            write_bytes(
                self.paths.directory / registration_update._FILENAME,
                json_bytes(self.evidence | change),
                replace=True,
            )
            with self.subTest(change=change), self.assertRaises(DesktopServiceError):
                native_resume._windows_selected(self.paths)
        self.completed.assert_not_called()

    def test_missing_native_completion_does_not_use_ordinary_start_as_repair(self):
        self.completed.side_effect = DesktopServiceError("update_incomplete")
        with self.assertRaises(DesktopServiceError):
            native_resume._windows_selected(self.paths)
        self.shared.require_active.assert_not_called()
        self.task.start.assert_not_called()


def native_paths(root):
    return ServicePaths(root / "instance", root, "win32", root / "local-state")


def fixture_selected(paths, **_):
    return (
        load(paths),
        registration_update._read(paths),
        paths.home.parent / "application",
        "a" * 64,
    )


class InertSession:
    def __init__(self, home, custody):
        self.adopted = adoption.adopt_native_runtime(home, custody)
        self.stack = ExitStack()
        for resource in (
            self.adopted.storage_gate,
            self.adopted.runtime_lock,
            self.adopted.control,
            self.adopted.core,
            self.adopted.shell,
        ):
            self.stack.callback(resource.close)
        # Same continuation is not reusable, including after successful adoption.
        with unittest.TestCase().assertRaises(WebShellLaunchError):
            adoption.adopt_native_runtime(home, custody)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.stack.close()

    def wait(self):
        print("resumed-service-ready", flush=True)
        if input() != "probe":
            raise AssertionError("Unexpected inert continuation command")
        for listener in (self.adopted.core, self.adopted.shell):
            listener.settimeout(10)
            client, _ = listener.accept()
            with client:
                client.settimeout(5)
                if client.recv(7) != b"fixture":
                    raise AssertionError("Listener traffic changed")
        print("retained-listeners-reached", flush=True)
        if input() != "release":
            raise AssertionError("Unexpected inert stop command")
        return 0


def real_release(root, home):
    """Synthetic release admission; actual Shell server and child execution."""
    from branespace.app.runtime.web_shell.installed_core import capture_release_file
    from branespace.app.runtime.web_shell.release_custody import VerifiedWebShellRelease
    from tests.unit.release.web_shell_runtime import shell_asset_fixture

    assets = root / "assets"
    if not assets.exists():
        shell_asset_fixture.write_fixture(assets)
    payloads = {
        "branespace-web-shell/" + path.relative_to(assets).as_posix(): path.read_bytes()
        for path in assets.rglob("*")
        if path.is_file()
    }
    for name in (
        "server.py",
        "_web_shell_artifact.py",
        "_web_shell_http.py",
        "_web_shell_windows.py",
    ):
        payloads["branespace-web-shell/" + name] = (
            shell_asset_fixture.RUNTIME_ROOT / name
        ).read_bytes()
    marker = root / "synthetic-release.txt"
    if not marker.exists():
        write_bytes(marker, b"Disposable continuation fixture; no release qualification.\n")
    captured = capture_release_file(marker, role="synthetic continuation release")
    release = VerifiedWebShellRelease(
        *(captured,) * 5, archive_payloads=payloads, manifest={}, core_version="synthetic"
    )
    spec = WebShellLaunchSpec(captured.path, captured.sha256, *([captured.path] * 4), app_home=home)
    return release, spec


def real_session(paths, spec, **kwargs):
    release, _ = real_release(paths.home.parent, paths.home)
    try:
        with patch.object(supervisor, "verify_web_shell_release", return_value=release):
            session = supervisor.start_web_shell(spec, **kwargs)
    except BaseException:
        # Only this fresh synthetic instance; preserve startup failure evidence.
        traceback.print_exc(file=sys.stderr)
        raise
    if session is None:
        raise AssertionError("Continuation unexpectedly entered setup")
    write_bytes(
        paths.home / "fixture-children.json",
        json_bytes(
            {
                "children": [
                    {"role": child.role, "pid": child.process.pid} for child in session._children
                ]
            }
        ),
    )
    return session


def native_child(root, mode):
    paths = native_paths(Path(root))
    original_send = control.send_control_payload

    def send(channel, value):
        if mode == "disconnect" and value.get("phase") == "reserved":
            raise OSError("Fixture disconnected before acknowledging reservation")
        return original_send(channel, value)

    def start(spec, **kwargs):
        if mode == "core":
            return real_session(paths, spec, **kwargs)
        return InertSession(paths.home, kwargs["native_custody"])

    with ExitStack() as scope:
        scope.enter_context(
            patch.object(native_resume, "_windows_selected", side_effect=fixture_selected)
        )
        if mode != "core":
            scope.enter_context(
                patch.object(
                    native_resume,
                    "selected_core_binding",
                    return_value=SimpleNamespace(to_bytes=lambda: b"fixture-storage"),
                )
            )
        scope.enter_context(
            patch.object(application, "windows_update_completion", return_value=nullcontext())
        )
        scope.enter_context(patch.object(DesktopSelection, "require_runtime"))
        scope.enter_context(
            patch(
                "branespace.app.runtime.custody.registrations.SharedPackageRegistration.for_selection",
                return_value=None,
            )
        )
        scope.enter_context(patch.object(runner, "start_web_shell", side_effect=start))
        scope.enter_context(patch.object(control, "send_control_payload", side_effect=send))
        result = runner.run(paths)
    print("resumed-service-exit:" + str(result), flush=True)


class RunningPackageFixtureTests(unittest.TestCase):
    def setUp(self):
        from tests.unit.release.web_shell_delivery.windows_tasks import running_package_support

        self.support = running_package_support
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = ensure_home(self.root / "home")
        self.paths = SimpleNamespace(home=self.home)

        def request(_paths, _operation, _selection):
            return subprocess.run(
                ["fixture-powershell.exe", "-EncodedCommand", "inert"],
                stderr=subprocess.DEVNULL,
                encoding="utf-8",
            )

        self.windows = SimpleNamespace(_TASK_SCRIPT=windows._TASK_SCRIPT, _task_request=request)

    def test_inert_catalog_keeps_normal_update_registration_coordinates(self):
        from dataclasses import replace

        from branespace.app.runtime.custody import direct_update
        from branespace.app.runtime.desktop.application import RELEASE_FILES
        from branespace.bootstrap.storage.binding import CoreStorageBinding

        app, candidate = self.root / "application", self.root / "candidate"
        for resources in (app, candidate):
            (resources / "plugins").mkdir(parents=True)
        spec = WebShellLaunchSpec(
            **{key: app / "release" / name for key, name in RELEASE_FILES.items()},
            expected_compatibility_record_sha256="sha256:" + "a" * 64,
            app_home=self.home,
            plugin_source_roots=self.support.catalog_roots(app),
        )
        selected = DesktopSelection(spec, str(uuid4()), app / "runtime/python.exe")
        proposed = replace(
            spec,
            **{key: candidate / "release" / name for key, name in RELEASE_FILES.items()},
            expected_compatibility_record_sha256="sha256:" + "b" * 64,
            plugin_source_roots=self.support.catalog_roots(candidate),
        )
        binding = CoreStorageBinding(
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
        with patch.object(direct_update, "sys", SimpleNamespace(platform="win32")):
            after = direct_update._replacement(selected, proposed, app)
        plan = registration_update.RegistrationUpdatePlan(
            str(uuid4()), selected, after, binding, binding, True
        )
        self.assertEqual(plan.before.spec.plugin_source_roots, plan.after.spec.plugin_source_roots)
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
            registration_update.RegistrationUpdatePlan(
                str(uuid4()),
                replace(selected, spec=replace(spec, plugin_source_roots=())),
                after,
                binding,
                binding,
                True,
            )

    def test_owner_preflight_failure_retains_location_without_raw_error_or_retry(self):
        from contextlib import contextmanager

        error = DesktopServiceError("private diagnostic input")
        calls = []

        @contextmanager
        def inspect():
            calls.append("inspect")
            raise error
            yield  # pragma: no cover -- create the context-manager generator

        owner = SimpleNamespace(inspect_package_update=inspect)
        self.support._owner_preflight_diagnostics(self.home, owner)
        with self.assertRaises(DesktopServiceError) as caught, owner.inspect_package_update():
            self.fail("Failed preflight yielded")
        self.assertIs(caught.exception, error)
        self.assertEqual(calls, ["inspect"])
        files = list((self.home / "logs").glob("fixture-update-*.json"))
        self.assertEqual(len(files), 1)
        record = json.loads(files[0].read_bytes())
        self.assertEqual(record["stage"], "inspection")
        self.assertEqual(record["exception"], "DesktopServiceError")
        self.assertEqual(record["frames"][-1]["function"], "inspect")
        self.assertNotIn("private diagnostic input", files[0].read_text())

    def test_participant_failure_survives_unwritable_diagnostic(self):
        from branespace.app.runtime.desktop import files

        error = DesktopServiceError("retained participant failure")
        inspect = Mock(side_effect=lambda: nullcontext("inspected"))
        owner = SimpleNamespace(inspect_package_update=inspect)
        with patch.object(files, "write_bytes", side_effect=OSError("unavailable")) as write:
            self.support._owner_preflight_diagnostics(self.home, owner)
            with (
                self.assertRaises(DesktopServiceError) as caught,
                owner.inspect_package_update() as value,
            ):
                self.assertEqual(value, "inspected")
                raise error
        self.assertIs(caught.exception, error)
        inspect.assert_called_once_with()
        write.assert_called_once()
        record = json.loads(write.call_args.args[1])
        self.assertEqual(record["stage"], "participant")
        self.assertNotIn("retained participant failure", write.call_args.args[1].decode())

    def test_task_diagnostics_keep_only_closed_phases_and_preserve_result(self):
        expected = SimpleNamespace(
            stderr="fixture-task:script-entered:2\nprivate request content\nfixture-task:unknown:3\n"
        )
        with patch.object(subprocess, "run", return_value=expected) as execute:
            self.support._task_diagnostics(self.home, self.windows)
            result = self.windows._task_request(self.paths, "publish", object())
        self.assertIs(result, expected)
        execute.assert_called_once()
        files = list((self.home / "logs").glob("fixture-task-*.json"))
        self.assertEqual(len(files), 1)
        record = json.loads(files[0].read_bytes())
        self.assertEqual(
            set(record), {"operation", "elapsed_seconds", "phases", "phase_milliseconds"}
        )
        self.assertEqual(record["operation"], "publish")
        self.assertEqual(record["phases"], ["script-entered"])
        self.assertEqual(record["phase_milliseconds"], {"script-entered": 2})
        self.assertNotIn("private request content", files[0].read_text())

    def test_task_timeout_is_preserved_without_replay_or_raw_diagnostics(self):
        error = subprocess.TimeoutExpired(
            ["inert"],
            15,
            stderr=b"fixture-task:registration-dispatch:14200\nprivate request content",
        )
        with patch.object(subprocess, "run", side_effect=error) as execute:
            self.support._task_diagnostics(self.home, self.windows)
            with self.assertRaises(subprocess.TimeoutExpired) as caught:
                self.windows._task_request(self.paths, "publish", object())
        self.assertIs(caught.exception, error)
        execute.assert_called_once()
        files = list((self.home / "logs").glob("fixture-task-*.json"))
        self.assertEqual(len(files), 1)
        record = json.loads(files[0].read_bytes())
        self.assertEqual(record["phases"], ["registration-dispatch"])
        self.assertEqual(record["phase_milliseconds"], {"registration-dispatch": 14200})
        self.assertNotIn("private request content", files[0].read_text())


@unittest.skipUnless(os.name == "nt", "Native ordinary Windows account required")
class WindowsServiceResumeNativeFixture(unittest.TestCase):
    def setUp(self):
        temporary = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        # tempfile inherits the Windows profile ACL; operational fixture files
        # require a newly created private directory, like the installed runtime.
        self.root = temporary / "continuation"
        directory(self.root, private=True, create=True)
        self.paths = native_paths(self.root)
        ensure_home(self.paths.home)
        self.prepare_home()
        self.paths.prepare()
        with runtime.personal_storage_runtime(self.paths.home):
            pass
        self.listeners = tuple(self.enterContext(_reserve_loopback_listener()) for _ in range(2))
        self._ports = tuple(listener.getsockname()[1] for listener in self.listeners)
        for listener in self.listeners:
            listener.listen(4)
        self.metadata = persist_installed_runtime_metadata(
            self.paths.home,
            InstalledRuntimeMetadata.create(
                shell_port=self.listeners[1].getsockname()[1]
            ).mark_initial_pairing_issued(),
        )
        self.selected = DesktopSelection(
            self.selection_spec(),
            self.metadata.installation_id,
            Path(sys.executable).absolute(),
        )
        save(self.paths, self.selected)
        self.update = str(uuid4())
        self.evidence = {
            "schema": registration_update._SCHEMA,
            "update_id": self.update,
            "installation_id": self.selected.installation_id,
            "before_sha256": "b" * 64,
            "after_sha256": hashlib.sha256(json_bytes(self.selected.payload())).hexdigest(),
            "storage_before_sha256": "c" * 64,
            "storage_after_sha256": hashlib.sha256(self.storage_bytes()).hexdigest(),
            "was_running": True,
        }
        write_bytes(
            self.paths.directory / registration_update._FILENAME,
            json_bytes(self.evidence | {"phase": "selected"}),
        )
        self.plan = SimpleNamespace(
            after=self.selected,
            was_running=True,
            update_id=self.update,
            evidence=lambda: self.evidence,
        )
        self.stack = self.enterContext(ExitStack())
        self.transfer = self.stack.enter_context(runtime.windows_storage_transfer(self.paths.home))
        self.preparation = SimpleNamespace(
            snapshot=SimpleNamespace(
                _current_consumers=(SimpleNamespace(paths=self.paths, selection=self.selected),),
                require_current=Mock(),
            ),
            transfers={self.paths.home: self.transfer},
            storage={self.paths.home: self.transfer.claim()},
            runtimes={
                self.paths.home: self.stack.enter_context(
                    _acquire_installed_runtime_lock(self.paths.home)
                )
            },
            runner_gates={},
        )
        gate = self.stack.enter_context(ExitStack())
        gate.enter_context(locked(self.paths.directory / "runner.lock"))
        self.preparation.runner_gates[self.paths.home] = gate
        self.receipt = SimpleNamespace(
            state="retired",
            listeners=WindowsListenerCustody(self.paths.home, self.listeners, self.metadata),
        )
        self.enterContext(
            patch.object(native_resume, "_windows_selected", side_effect=fixture_selected)
        )
        self.enterContext(
            patch.object(
                registration_update,
                "_windows_registration_completion",
                return_value=nullcontext(lambda: None),
            )
        )
        # Recovery and continuation import WindowsUserTask through different modules.
        # Both must inspect and start only this fixture's task.
        self.start_task = Mock()
        self.scheduler = self.enterContext(
            patch.object(windows, "_task_request", side_effect=self.scheduler_request)
        )
        self.process = None
        self.addCleanup(self.cleanup_child)

    def scheduler_request(self, paths, operation, selected):
        self.assertEqual((paths, selected), (self.paths, self.selected))
        if operation == "inspect":
            return {"registered": True, "enabled": True, "state": 3, "instances": 0}
        self.assertEqual(operation, "start")
        self.start_task()
        return {"registered": True, "enabled": True, "state": 4, "instances": 1}

    def prepare_home(self):
        pass

    def selection_spec(self):
        return WebShellLaunchSpec(
            compatibility_record_path=self.root / "release.json",
            expected_compatibility_record_sha256="sha256:" + "a" * 64,
            compatibility_lock_path=self.root / "lock.json",
            shell_archive_path=self.root / "shell.tar.gz",
            core_wheel_path=self.root / "core.whl",
            integration_contract_path=self.root / "contract.md",
            app_home=self.paths.home,
        )

    def storage_bytes(self):
        return b"fixture-storage"

    @property
    def ports(self):
        return self._ports

    def tearDown(self):
        self.assertEqual(load_installed_runtime_metadata(self.paths.home), self.metadata)

    def cleanup_child(self):
        process = self.process
        if process is None:
            return
        if process.poll() is None:
            try:
                control.request_installed_runtime_control(
                    self.paths.home, control.WebShellControlRequest.create("shutdown")
                )
                process.wait(20)
            except OSError, control.WebShellControlError, subprocess.TimeoutExpired:
                # Exact disposable fixture process only; no user instance.
                process.kill()
                process.wait(5)
        if not process.stderr.closed:
            diagnostic = process.stderr.read(8192)
            if diagnostic:
                print(diagnostic, file=sys.stderr, flush=True)
        for stream in (process.stdin, process.stdout, process.stderr):
            stream.close()

    def start(self, mode):
        source = str(Path(branespace.__file__).resolve().parent.parent)
        code = (
            "import sys;sys.path.insert(0,sys.argv[1]);"
            "from tests.unit.release.web_shell_delivery.windows_tasks.test_service_resume "
            "import native_child;native_child(sys.argv[2],sys.argv[3])"
        )
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", code, source, str(self.root), mode],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def line(self):
        lines = queue.Queue()
        reader = threading.Thread(
            target=lambda: lines.put(self.process.stdout.readline()), daemon=True
        )
        reader.start()
        value = lines.get(timeout=15).strip()
        reader.join(1)
        if not value:
            self.fail("Native service ended: " + self.process.stderr.read())
        return value

    def invoke(self, mode="normal"):
        self.start_task.side_effect = lambda: self.start(mode)
        return native_resume.restart_windows_registered_consumer(
            self.preparation,
            self.plan,
            self.receipt,
            b"fixture-public-request",
            deadline=time.monotonic() + native_resume.WINDOWS_PACKAGE_COMPLETION_SECONDS,
        )


class WindowsServiceResumeNativeTests(WindowsServiceResumeNativeFixture):
    def test_runner_adopts_own_locks_and_preserves_listeners_after_updater_releases_custody(self):
        self.assertEqual(self.invoke(), "completed")
        self.assertEqual(self.line(), "resumed-service-ready")
        self.assertEqual(registration_update._read(self.paths)["phase"], "completed")
        self.assertEqual(runner.read_state(self.paths)["state"], "running")
        self.stack.close()
        self.receipt.listeners.close()
        with (
            self.assertRaises(CoreStorageUnavailable),
            runtime.personal_storage_maintenance(self.paths.home),
        ):
            self.fail("Maintenance entered a running continuation")
        with (
            self.assertRaises(WebShellRuntimeAlreadyActiveError),
            _acquire_installed_runtime_lock(self.paths.home),
        ):
            self.fail("Second runtime entered the continuation")
        with self.assertRaises(DesktopServiceError), locked(self.paths.directory / "runner.lock"):
            self.fail("Second runner entered the continuation")
        self.process.stdin.write("probe\n")
        self.process.stdin.flush()
        for listener in (self.metadata.shell_port,):
            with self.assertRaises(OSError):
                _reserve_loopback_listener(listener)
        for port in self.ports:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
                client.sendall(b"fixture")
        self.assertEqual(self.line(), "retained-listeners-reached")
        output, error = self.process.communicate("release\n", timeout=15)
        self.assertEqual(
            (self.process.returncode, output.strip(), error), (0, "resumed-service-exit:0", "")
        )
        self.assertEqual(runner.read_state(self.paths)["state"], "stopped")
        with runtime.personal_storage_maintenance(self.paths.home):
            pass
        self.start_task.assert_called_once()
        self.assertFalse((self.paths.home / "data/branespace.sqlite3").exists())

    def test_peer_loss_before_reserved_ack_preserves_hold_and_does_not_restart(self):
        with self.assertRaises((OSError, control.WebShellControlError)):
            self.invoke("disconnect")
        output, error = self.process.communicate(timeout=15)
        self.assertEqual(
            (self.process.returncode, output.strip(), error), (0, "resumed-service-exit:0", "")
        )
        self.assertEqual(registration_update._read(self.paths)["phase"], "selected")
        runtime.require_storage_maintenance(
            self.preparation.storage[self.paths.home], self.paths.home
        )
        self.preparation.runtimes[self.paths.home].require_windows(self.paths.home)
        with (
            self.assertRaises(CoreStorageUnavailable),
            runtime.personal_storage_runtime(self.paths.home),
        ):
            self.fail("Unfinished update admitted a runtime")
        self.start_task.assert_called_once()


class WindowsRunningResumeNativeTests(WindowsServiceResumeNativeFixture):
    def prepare_home(self):
        from branespace.app.runtime.custody.registrations import _owner_preflight_temporary
        from branespace.app.runtime.storage.selection import initialize_selected_core

        # The fixture's credentialed launch deliberately clears inherited TEMP.
        # Match the real native owner's private temporary-file environment.
        self.enterContext(_owner_preflight_temporary(purpose="package-update"))
        initialize_selected_core(self.paths.home)

    def selection_spec(self):
        return real_release(self.root, self.paths.home)[1]

    def storage_bytes(self):
        from branespace.bootstrap.storage.maintenance import capture_settled_binding

        return capture_settled_binding(self.paths.home).to_bytes()

    def test_real_core_shell_ready_before_completion_and_same_origin_after_handoff(self):
        from branespace.app.runtime.desktop.files import read_json
        from branespace.bootstrap.storage.files import read_bindings

        before = read_bindings(self.paths.home)
        self.assertEqual(self.invoke("core"), "completed")
        self.assertEqual(registration_update._read(self.paths)["phase"], "completed")
        self.assertEqual(runner.read_state(self.paths)["state"], "running")
        children = read_json(self.paths.home / "fixture-children.json")["children"]
        self.assertEqual({child["role"] for child in children}, {"Core", "Shell"})
        self.assertTrue(all(type(child["pid"]) is int and child["pid"] > 0 for child in children))
        self.stack.close()
        self.receipt.listeners.close()
        connection = http.client.HTTPConnection("127.0.0.1", self.metadata.shell_port, timeout=10)
        try:
            connection.request("GET", "/")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), b"<!doctype html><p>asset fixture</p>")
        finally:
            connection.close()
        status = control.request_installed_runtime_control(
            self.paths.home, control.WebShellControlRequest.create("status")
        )
        self.assertEqual((status.state, status.shell_origin), ("ok", self.metadata.shell_origin))
        self.assertIsNone(status.trusted_launch)
        with (
            self.assertRaises(CoreStorageUnavailable),
            runtime.personal_storage_maintenance(self.paths.home),
        ):
            self.fail("Maintenance entered live Core")
        stopped = control.request_installed_runtime_control(
            self.paths.home, control.WebShellControlRequest.create("shutdown")
        )
        self.assertEqual(stopped.state, "ok")
        output, error = self.process.communicate(timeout=30)
        self.assertEqual(
            (self.process.returncode, output.strip(), error), (0, "resumed-service-exit:0", "")
        )
        self.assertEqual(runner.read_state(self.paths)["state"], "stopped")
        with runtime.personal_storage_maintenance(self.paths.home):
            self.assertEqual(read_bindings(self.paths.home), before)
        self.start_task.assert_called_once()


def exercise_native_resume(*, running=False):
    case = WindowsRunningResumeNativeTests if running else WindowsServiceResumeNativeTests
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(case)
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
    if result.testsRun != (1 if running else 2) or result.skipped or not result.wasSuccessful():
        raise AssertionError("Native Windows service continuation did not pass")


if __name__ == "__main__":
    unittest.main()
