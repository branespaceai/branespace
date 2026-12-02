"""Join protected installer reservation, listener receipt and exact process exit."""

import json
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import branespace
from branespace.app.runtime.custody import application, handoff
from branespace.app.runtime.custody.handoff import InstanceUpdateObservation
from branespace.app.runtime.web_shell import control
from branespace.app.runtime.web_shell.installed_endpoints import (
    _acquire_installed_runtime_lock,
    _reserve_loopback_listener,
)
from branespace.app.runtime.web_shell.windows_control_security import WindowsControlSecurity
from branespace.bootstrap.home import installed_runtime
from branespace.bootstrap.storage import runtime
from tests.unit.release.web_shell_delivery.windows_tasks import test_listener_transfer as offers

UPDATE_ID = "b9e6149a-8324-4fab-aa59-037e3fe1a955"
SELECTION_DIGEST = "a" * 64


class WindowsRetirementOfferTests(unittest.TestCase):
    def setUp(self):
        offers.WindowsListenerTransferLogicTests.setUp(self)
        self.offer._application = Path.cwd() / "inert-application"
        self.payload = offers.payload(self.request) | {"schema": handoff.WINDOWS_RETIREMENT_SCHEMA}
        self.reservation = self.enterContext(
            patch.object(application, "windows_update_reservation")
        )
        self.send = self.enterContext(patch.object(control, "send_control_payload"))
        self.receive = self.enterContext(
            patch.object(
                control,
                "receive_control_payload",
                return_value=self.payload | {"phase": "received"},
            )
        )

    def test_receipt_and_current_protected_reservation_allow_only_settled_exit(self):
        self.offer.retire(self.channel, self.payload, self.result)
        self.reservation.assert_called_once_with(
            self.offer._application, self.request.update_id, self.request.selection_digest
        )
        self.assertTrue(self.offer.perform(self.result))
        self.assertFalse(
            self.offer.perform(replace(self.result, operation="inspect_update", state="ready"))
        )
        self.assertEqual(self.send.call_args.args[1], self.payload | {"phase": "retiring"})
        with self.assertRaises(control.WebShellControlError):
            self.offer.retire(self.channel, self.payload, self.result)
        for listener in self.listeners:
            listener.close.assert_not_called()

    def test_missing_receipt_keeps_original_supervisor_and_cannot_repeat_offer(self):
        self.receive.side_effect = OSError("fixture disconnected")
        with self.assertRaises(OSError):
            self.offer.retire(self.channel, self.payload, self.result)
        self.assertFalse(self.offer.perform(self.result))
        with self.assertRaises(control.WebShellControlError):
            self.offer.retire(self.channel, self.payload, self.result)
        self.share.assert_called_once()

    def test_wrong_receipt_cannot_retire(self):
        self.receive.return_value = self.payload | {"phase": "received", "update_id": str(uuid4())}
        with self.assertRaises(control.WebShellControlError):
            self.offer.retire(self.channel, self.payload, self.result)
        self.assertFalse(self.offer.perform(self.result))

    def test_unavailable_reservation_does_not_consume_offer(self):
        self.reservation.return_value.__enter__.side_effect = application.ApplicationCustodyError(
            "fixture"
        )
        with self.assertRaises(application.ApplicationCustodyError):
            self.offer.retire(self.channel, self.payload, self.result)
        self.share.assert_not_called()
        self.assertFalse(self.offer.perform(self.result))

    def test_changed_reservation_after_receipt_retains_original_supervisor(self):
        self.reservation.return_value.__exit__.side_effect = application.ApplicationCustodyError(
            "fixture"
        )
        with self.assertRaises(application.ApplicationCustodyError):
            self.offer.retire(self.channel, self.payload, self.result)
        self.assertFalse(self.offer.perform(self.result))
        self.assertEqual(self.send.call_count, 1)

    def test_lost_final_reply_retains_retirement_decision_without_replay(self):
        self.send.side_effect = [None, OSError("fixture lost final reply")]
        with self.assertRaises(OSError):
            self.offer.retire(self.channel, self.payload, self.result)
        self.assertTrue(self.offer.perform(self.result))
        with self.assertRaises(control.WebShellControlError):
            self.offer.retire(self.channel, self.payload, self.result)
        self.share.assert_called_once()


class WindowsRetirementReceiptTests(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(handoff.time, "monotonic", return_value=100))
        self.metadata = object()
        self.observation = SimpleNamespace(home=Path.cwd() / "inert-home")
        self.transfer, self.listeners, self.channel, self.stack = Mock(), Mock(), Mock(), Mock()
        self.listeners.metadata = self.metadata
        self.wait = Mock(return_value=True)
        self.request = offers.payload(offers.selection()) | {
            "schema": handoff.WINDOWS_RETIREMENT_SCHEMA
        }
        self.receipt = handoff.WindowsUpdateRetirement(
            self.observation,
            self.transfer,
            self.listeners,
            self.channel,
            self.stack,
            self.wait,
            self.request,
        )
        self.load = self.enterContext(
            patch.object(
                installed_runtime, "load_installed_runtime_metadata", return_value=self.metadata
            )
        )
        self.send = self.enterContext(patch.object(control, "send_control_payload"))
        self.receive = self.enterContext(
            patch.object(
                control,
                "receive_control_payload",
                return_value=self.request | {"phase": "retiring"},
            )
        )

    def test_confirmed_exit_keeps_listeners_and_admission_for_later_storage_claim(self):
        self.receipt.retire(deadline=130)
        self.assertEqual(self.receipt.state, "retired")
        self.wait.assert_called_once_with(30)
        self.channel.close.assert_called_once()
        self.listeners.close.assert_not_called()
        self.transfer.claim.assert_not_called()
        self.stack.close.assert_not_called()
        with self.assertRaises(control.WebShellControlError):
            self.receipt.retire(deadline=130)
        self.send.assert_called_once()
        self.receipt.close()
        self.stack.close.assert_called_once()
        self.listeners.close.assert_called_once()

    def test_clean_exit_after_five_seconds_uses_the_shutdown_budget(self):
        self.wait.side_effect = lambda seconds: seconds >= 7
        self.receipt.retire(deadline=130)
        self.assertEqual(self.receipt.state, "retired")
        self.send.assert_called_once()
        self.transfer.claim.assert_not_called()

    def test_expired_shutdown_budget_cannot_acknowledge_retirement(self):
        self.clock.return_value = 131
        with self.assertRaises(control.WebShellControlError):
            self.receipt.retire(deadline=130)
        self.send.assert_not_called()
        self.wait.assert_not_called()
        self.assertEqual(self.receipt.state, "received")

    def test_receipt_exchange_cannot_refresh_the_shared_shutdown_deadline(self):
        def receive(_channel):
            self.clock.return_value = 112
            return self.request | {"phase": "retiring"}

        self.receive.side_effect = receive
        self.receipt.retire(deadline=130)
        self.wait.assert_called_once_with(18)

    def test_budget_expiring_after_acknowledgement_keeps_uncertain_custody(self):
        def receive(_channel):
            self.clock.return_value = 131
            return self.request | {"phase": "retiring"}

        self.receive.side_effect = receive
        with self.assertRaises(control.WebShellControlError):
            self.receipt.retire(deadline=130)
        self.wait.assert_not_called()
        self.assertEqual(self.receipt.state, "retirement_requested")
        self.listeners.close.assert_not_called()
        self.transfer.claim.assert_not_called()

    def test_uncertain_reply_or_live_process_retains_custody_and_cannot_retry(self):
        for scenario in ("lost", "wrong", "alive"):
            with self.subTest(scenario=scenario):
                self.receipt.state = "received"
                self.receive.side_effect = OSError("fixture") if scenario == "lost" else None
                self.receive.return_value = self.request | {
                    "phase": "unexpected" if scenario == "wrong" else "retiring"
                }
                self.wait.return_value = False
                with self.assertRaises((OSError, control.WebShellControlError)):
                    self.receipt.retire(deadline=130)
                self.assertEqual(self.receipt.state, "retirement_requested")
                self.stack.close.assert_not_called()
                self.listeners.close.assert_not_called()
                self.transfer.close.assert_not_called()
                with self.assertRaises(control.WebShellControlError):
                    self.receipt.retire(deadline=130)

    def test_changed_origin_or_unreserved_admission_cannot_acknowledge(self):
        self.load.return_value = object()
        with self.assertRaises(control.WebShellControlError):
            self.receipt.retire(deadline=130)
        self.send.assert_not_called()
        self.assertEqual(self.receipt.state, "received")
        self.load.return_value = self.metadata
        self.transfer.require_reserved.side_effect = OSError("fixture")
        with self.assertRaises(OSError):
            self.receipt.retire(deadline=130)
        self.send.assert_not_called()


class WindowsRetirementIdentityTests(unittest.TestCase):
    def setUp(self):
        self.security = WindowsControlSecurity.__new__(WindowsControlSecurity)
        self.security.user = "expected-user"
        self.security.require_process_principal = Mock()
        self.security.process_user = Mock(return_value=self.security.user)
        self.security.kernel = Mock()
        self.security.kernel.OpenProcess.return_value = 35
        self.security.kernel.WaitForSingleObject.side_effect = [258, 0]
        self.identities = iter((21, 21))

        def identify(handle, pid):
            self.assertEqual(handle, 42)
            pid._obj.value = next(self.identities)
            return True

        self.security.kernel.GetNamedPipeServerProcessId = identify

    def test_retained_process_exit_is_observed_without_reopening_a_pid(self):
        with self.security.peer_exit(42) as wait:
            self.assertTrue(wait(5))
            self.security.kernel.CloseHandle.assert_not_called()
        self.security.kernel.CloseHandle.assert_called_once_with(35)
        self.security.kernel.OpenProcess.assert_called_once_with(0x101000, False, 21)
        with self.assertRaises(OSError):
            wait(5)

    def test_changed_pid_or_foreign_user_never_produces_an_exit_observer(self):
        for changed in (True, False):
            with self.subTest(changed=changed):
                self.identities = iter((21, 22 if changed else 21))
                self.security.process_user.return_value = "foreign-user"
                with self.assertRaises(OSError), self.security.peer_exit(42):
                    self.fail("Invalid peer was admitted")
        self.assertEqual(self.security.kernel.CloseHandle.call_count, 2)

    def test_unbounded_wait_is_refused(self):
        with self.security.peer_exit(42) as wait:
            for seconds in (0, -1, 31, float("inf"), True):
                with self.assertRaises(OSError):
                    wait(seconds)


def native_source(home, app, digest, cleanup_seconds=0):
    """Real supervisor lifetime/locks, inert settled children, no Core or database."""
    from branespace.app.runtime.web_shell.supervisor import WebShellSession
    from branespace.bootstrap.home.paths import ensure_home
    from branespace.bootstrap.windows.custody import create_private_directory

    home = ensure_home(Path(home))
    runtime_parent = home / "retirement-runtime"
    create_private_directory(runtime_parent)
    with ExitStack() as setup:
        storage = runtime.personal_storage_runtime(home)
        setup.enter_context(storage)
        lock = _acquire_installed_runtime_lock(home)
        setup.callback(lock.close)
        core, shell = (setup.enter_context(_reserve_loopback_listener()) for _ in range(2))
        core.listen(8)
        shell.listen(8)
        metadata = installed_runtime.InstalledRuntimeMetadata.create(
            shell_port=shell.getsockname()[1]
        ).mark_initial_pairing_issued()
        installed_runtime.persist_installed_runtime_metadata(home, metadata)
        listener = control.bind_installed_runtime_control(home)
        setup.callback(listener.close)
        session = WebShellSession(
            children=[],
            materialized=SimpleNamespace(close=lambda: time.sleep(cleanup_seconds)),
            runtime_parent=runtime_parent,
            core_listener=core,
            shell_listener=shell,
            runtime_lock=lock,
            control_listener=listener,
            shell_origin=f"http://127.0.0.1:{metadata.shell_port}",
            spec=SimpleNamespace(
                compatibility_record_path=Path(app) / "release/fixture", app_home=home
            ),
            release=None,
            installation_id=metadata.installation_id,
            supervisor_lifetime_id=str(uuid4()),
            storage_runtime_gate=storage,
        )
        setup.pop_all()  # Session now owns all cleanup, including on failure.
    request = replace(offers.selection(), update_id=UPDATE_ID, selection_digest=digest)
    result = control.WebShellUpdateResult.for_request(
        request, generation_id=request.generation_id, state="stopped"
    )
    session._update_shutdown = SimpleNamespace(result=lambda: result)

    def abort_inert_fixture():
        while not session._shutdown_requested.wait(0.05):
            if (home / "fixture-release").exists():
                session._shutdown_requested.set()

    thread = threading.Thread(target=abort_inert_fixture, daemon=True)
    thread.start()
    with session:
        print(
            json.dumps(
                {
                    "request": offers.payload(request),
                    "ports": [core.getsockname()[1], shell.getsockname()[1]],
                }
            ),
            flush=True,
        )
        assert session.wait() == 0
    thread.join(1)
    print("source-released", flush=True)


class NativeRetirementFixture(unittest.TestCase):
    """Reusable real supervisor fixture with inert, already-settled children."""

    application = None

    def setUp(self):
        if self.application is None:
            self.skipTest("Requires the protected administrator fixture")
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.directory / "instance"

    @contextmanager
    def source(self, digest=SELECTION_DIGEST, *, cleanup_seconds=0):
        root = str(Path(branespace.__file__).resolve().parent.parent)
        code = (
            "import sys;sys.path.insert(0,sys.argv[1]);"
            "from tests.unit.release.web_shell_delivery.windows_tasks.test_update_retirement "
            "import native_source;native_source(sys.argv[2],sys.argv[3],sys.argv[4],float(sys.argv[5]))"
        )
        source = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                code,
                root,
                str(self.home),
                str(self.application),
                digest,
                str(cleanup_seconds),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        lines = queue.Queue()
        thread = threading.Thread(target=lambda: lines.put(source.stdout.readline()), daemon=True)
        thread.start()
        try:
            first = lines.get(timeout=15)
            if not first:
                _, error = source.communicate(timeout=3)
                self.fail("Inert supervisor failed to start: " + error)
            info = json.loads(first)
            request = info["request"]
            observation = InstanceUpdateObservation(
                self.home,
                request["generation_id"],
                request["update_id"],
                request["selection_digest"],
                "stopped",
            )
            yield source, observation, info["ports"]
        finally:
            if source.poll() is None:
                (self.home / "fixture-release").touch()
                try:
                    source.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    # Only inert fixture children; no Core, database or effects.
                    source.kill()
                    source.communicate(timeout=5)
            for stream in (source.stdout, source.stderr):
                stream.close()
            thread.join(1)


@unittest.skipUnless(os.name == "nt", "Native Windows retirement is required")
class WindowsRetirementNativeTests(NativeRetirementFixture):
    def test_confirmed_retirement_releases_runtime_and_storage_but_retains_ports(self):
        with (
            self.source() as (source, observation, ports),
            runtime.windows_storage_transfer(self.home) as transfer,
        ):
            receipt = handoff.prepare_windows_update_retirement(observation, transfer)
            try:
                receipt.retire(deadline=time.monotonic() + 30)
                self.assertEqual(receipt.state, "retired")
                output, error = source.communicate(timeout=3)
                self.assertEqual(
                    (source.returncode, output.strip(), error), (0, "source-released", "")
                )
                proof = transfer.claim()
                runtime.require_storage_maintenance(proof, self.home)
                with _acquire_installed_runtime_lock(self.home):
                    pass
                for listener, port in zip(receipt.listeners.require(self.home), ports, strict=True):
                    with self.assertRaises(OSError):
                        _reserve_loopback_listener(port)
                    listener.settimeout(2)
                    with socket.create_connection(("127.0.0.1", port), timeout=2) as client:
                        client.sendall(b"retired")
                        accepted, _ = listener.accept()
                        with accepted:
                            accepted.settimeout(2)
                            self.assertEqual(accepted.recv(7), b"retired")
            finally:
                receipt.close()
        self.assertFalse((self.home / "data/branespace.sqlite3").exists())

    def test_update_participant_joins_receipt_exit_and_private_lock_acquisition(self):
        from branespace.app.runtime.custody import updates
        from branespace.app.runtime.desktop import windows
        from branespace.app.runtime.desktop.files import is_locked, read_json
        from branespace.bootstrap.storage import maintenance
        from branespace.bootstrap.windows.custody import create_private_directory

        with (
            self.source() as (source, observation, _ports),
            runtime.windows_storage_transfer(self.home) as transfer,
        ):
            directory = self.home / "fixture-service"
            attempt = self.home / "fixture-attempt"
            create_private_directory(directory)
            create_private_directory(attempt)
            paths = SimpleNamespace(
                home=self.home,
                directory=directory,
                update_only=directory / "update-only.json",
                platform="win32",
            )
            binding, selection = object(), object()
            group = SimpleNamespace(stop=lambda **kwargs: "stopped", observations=(observation,))
            snapshot = SimpleNamespace(
                consumers=(SimpleNamespace(paths=paths, selection=selection),),
                require_current=lambda: None,
            )
            plan = SimpleNamespace(
                was_running=True,
                before=SimpleNamespace(spec=SimpleNamespace(app_home=self.home)),
                storage_before=binding,
            )
            participant = updates._WindowsPackagePreparation.__new__(
                updates._WindowsPackagePreparation
            )
            participant.owner = os.getpid(), threading.get_ident()
            participant.active, participant.state = True, "prepared"
            participant.installed, participant.received, participant.attempt = (
                self.application,
                {},
                attempt,
            )
            participant.custody = ExitStack()
            participant.preparation = SimpleNamespace(
                snapshot=snapshot,
                plans=(plan,),
                group=group,
                update_id=UPDATE_ID,
                selection_digest=SELECTION_DIGEST,
                transfers={self.home: transfer},
                runner_gates={},
                runtimes={},
                storage={},
            )
            try:
                with (
                    patch.object(windows.WindowsUserTask, "require_retirement_ready") as idle,
                    patch.object(maintenance, "capture_settled_binding", return_value=binding),
                ):
                    self.assertEqual(participant.stop(), "stopped")
                idle.assert_called_once_with(selection)
                self.assertEqual(participant.received[self.home].state, "retired")
                self.assertTrue(is_locked(directory / "runner.lock"))
                runtime.require_storage_maintenance(
                    participant.preparation.storage[self.home], self.home
                )
                self.assertEqual(read_json(attempt / "state.json")["phase"], "stopped")
                self.assertEqual(source.wait(timeout=3), 0)
                from branespace.app.runtime.desktop.files import DesktopServiceError

                with self.assertRaises(DesktopServiceError):
                    participant.stop()
            finally:
                participant.close()
            self.assertFalse(is_locked(directory / "runner.lock"))
            self.assertEqual(read_json(attempt / "state.json")["phase"], "stopped")

    def test_clean_supervisor_cleanup_beyond_five_seconds_is_observed(self):
        with (
            self.source(cleanup_seconds=6.5) as (source, observation, _ports),
            runtime.windows_storage_transfer(self.home) as transfer,
        ):
            receipt = handoff.prepare_windows_update_retirement(observation, transfer)
            try:
                started = time.monotonic()
                receipt.retire(deadline=started + 15)
                self.assertGreater(time.monotonic() - started, 5)
                self.assertEqual(receipt.state, "retired")
                self.assertEqual(source.wait(timeout=3), 0)
                runtime.require_storage_maintenance(transfer.claim(), self.home)
            finally:
                receipt.close()

    def test_missing_receipt_does_not_retire_original_supervisor(self):
        with (
            self.source() as (source, observation, ports),
            runtime.windows_storage_transfer(self.home) as transfer,
        ):
            receipt = handoff.prepare_windows_update_retirement(observation, transfer)
            receipt.close()  # Abandon before acknowledging, not after dispatch.
            time.sleep(0.2)
            self.assertIsNone(source.poll())
            for port in ports:
                with self.assertRaises(OSError):
                    _reserve_loopback_listener(port)
            with self.assertRaises(control.WebShellControlError):
                handoff.prepare_windows_update_retirement(observation, transfer)

    def test_wrong_reserved_selection_refuses_retirement_without_consuming_listeners(self):
        with (
            self.source("b" * 64) as (source, observation, _ports),
            runtime.windows_storage_transfer(self.home) as transfer,
        ):
            with self.assertRaises(control.WebShellControlError):
                handoff.prepare_windows_update_retirement(observation, transfer)
            self.assertIsNone(source.poll())
            with handoff.receive_windows_update_listeners(observation, transfer):
                pass


def exercise_native_retirement(app):
    with patch.object(WindowsRetirementNativeTests, "application", app):
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(WindowsRetirementNativeTests)
        expected = suite.countTestCases()
        result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
        if result.testsRun != expected or result.skipped or not result.wasSuccessful():
            raise AssertionError("Native Windows retirement checks did not pass")


if __name__ == "__main__":
    unittest.main()
