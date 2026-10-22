"""Windows update continuation: closed protocol and real same-user resource handoff.

Native tests substitute package/release admission and Task Scheduler dispatch;
private pipes, process identity, sockets, runtime/storage locks, journals and the
service runner are real. The session is inert: no Core, database or external work.
"""

import hashlib
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time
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
    json_bytes,
    locked,
    write_bytes,
)
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, load, save
from branespace.app.runtime.web_shell import control, windows_control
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
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.paths = SimpleNamespace(platform="win32", home=root, directory=root)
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
        for change in ({"phase": "completed"}, {"was_running": False}, {"after_sha256": "e" * 64}):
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


def native_child(root, mode):
    paths = native_paths(Path(root))
    original_send = control.send_control_payload

    def send(channel, value):
        if mode == "disconnect" and value.get("phase") == "reserved":
            raise OSError("Fixture disconnected before acknowledging reservation")
        return original_send(channel, value)

    with (
        patch.object(native_resume, "_windows_selected", side_effect=fixture_selected),
        patch.object(
            native_resume,
            "select_core_storage",
            return_value=SimpleNamespace(
                binding=SimpleNamespace(to_bytes=lambda: b"fixture-storage")
            ),
        ),
        patch.object(application, "windows_update_completion", return_value=nullcontext()),
        patch.object(DesktopSelection, "require_runtime"),
        patch(
            "branespace.app.runtime.custody.registrations.SharedPackageRegistration.for_selection",
            return_value=None,
        ),
        patch.object(
            runner,
            "start_web_shell",
            side_effect=lambda spec, *, native_custody, **_: InertSession(
                paths.home, native_custody
            ),
        ),
        patch.object(control, "send_control_payload", side_effect=send),
    ):
        result = runner.run(paths)
    print("resumed-service-exit:" + str(result), flush=True)


@unittest.skipUnless(os.name == "nt", "Native ordinary Windows account required")
class WindowsServiceResumeNativeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.paths = native_paths(self.root)
        ensure_home(self.paths.home)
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
            WebShellLaunchSpec(
                compatibility_record_path=self.root / "release.json",
                expected_compatibility_record_sha256="sha256:" + "a" * 64,
                compatibility_lock_path=self.root / "lock.json",
                shell_archive_path=self.root / "shell.tar.gz",
                core_wheel_path=self.root / "core.whl",
                integration_contract_path=self.root / "contract.md",
                app_home=self.paths.home,
            ),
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
            "storage_after_sha256": hashlib.sha256(b"fixture-storage").hexdigest(),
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
        self.agent = self.enterContext(patch.object(windows, "WindowsUserTask")).return_value
        self.process = None
        self.addCleanup(self.cleanup_child)

    def cleanup_child(self):
        process = self.process
        if process is None:
            return
        if process.poll() is None:
            # Inert disposable fixture only: no Core, database or effect custody.
            process.kill()
            process.wait(5)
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
        self.agent.start.side_effect = lambda: self.start(mode)
        return native_resume.restart_windows_registered_consumer(
            self.preparation,
            self.plan,
            self.receipt,
            b"fixture-public-request",
            deadline=time.monotonic() + 30,
        )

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
        self.agent.start.assert_called_once()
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
        self.agent.start.assert_called_once()

    @property
    def ports(self):
        return self._ports

    def tearDown(self):
        self.assertEqual(load_installed_runtime_metadata(self.paths.home), self.metadata)


def exercise_native_resume():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(WindowsServiceResumeNativeTests)
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
    if result.testsRun != 2 or result.skipped or not result.wasSuccessful():
        raise AssertionError("Native Windows service continuation did not pass")


if __name__ == "__main__":
    unittest.main()
