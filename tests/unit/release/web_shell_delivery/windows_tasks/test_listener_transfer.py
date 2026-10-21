"""Exact stopped-update listener copies across native ordinary Windows processes."""

import base64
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
from branespace.app.runtime.custody import handoff
from branespace.app.runtime.custody.handoff import InstanceUpdateObservation
from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellUpdateRequest,
    WebShellUpdateResult,
    bind_installed_runtime_control,
)
from branespace.app.runtime.web_shell.installed_endpoints import _reserve_loopback_listener
from branespace.app.runtime.web_shell.windows_control import WindowsControlChannel
from branespace.app.runtime.web_shell.windows_control_security import WindowsControlSecurity
from branespace.bootstrap.storage import runtime
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def selection():
    return WebShellUpdateRequest(str(uuid4()), "stop_update", str(uuid4()), str(uuid4()), "a" * 64)


def payload(request):
    return {
        "schema": handoff.WINDOWS_LISTENER_SCHEMA,
        **{
            name: getattr(request, name)
            for name in ("request_id", "generation_id", "update_id", "selection_digest")
        },
    }


class WindowsListenerTransferLogicTests(unittest.TestCase):
    def setUp(self):
        self.request = selection()
        self.result = WebShellUpdateResult.for_request(
            self.request, generation_id=self.request.generation_id, state="stopped"
        )
        self.channel = WindowsControlChannel(Mock(), deadline=time.monotonic() + 2, listener=Mock())
        self.share = self.enterContext(
            patch.object(WindowsControlChannel, "share_listeners", return_value=(b"core", b"shell"))
        )
        self.listeners = (Mock(), Mock())
        self.enterContext(patch.object(handoff, "os", SimpleNamespace(name="nt", getpid=os.getpid)))
        self.enterContext(
            patch.object(
                handoff,
                "_windows_listener",
                side_effect=lambda item: ("127.0.0.1", 40001 + self.listeners.index(item)),
            )
        )
        self.offer = handoff.WindowsUpdateHandoff(self.listeners)

    def test_exact_offer_is_one_shot_and_never_closes_originals(self):
        request = payload(self.request)
        response = self.offer.exchange(self.channel, request, self.result)
        self.assertEqual(
            response,
            request
            | {
                "core": base64.b64encode(b"core").decode(),
                "shell": base64.b64encode(b"shell").decode(),
            },
        )
        with self.assertRaises(WebShellControlError):
            self.offer.exchange(self.channel, request, self.result)
        self.offer.close()
        for listener in self.listeners:
            listener.close.assert_not_called()
        self.share.assert_called_once_with(self.listeners)

    def test_changed_generation_selection_state_or_fields_cannot_consume_offer(self):
        for request, result in (
            (payload(replace(self.request, generation_id=str(uuid4()))), self.result),
            (payload(replace(self.request, update_id=str(uuid4()))), self.result),
            (payload(replace(self.request, selection_digest="b" * 64)), self.result),
            (
                payload(self.request),
                replace(self.result, operation="inspect_update", state="ready"),
            ),
            (payload(self.request) | {"pid": 42}, self.result),
        ):
            with self.assertRaises(WebShellControlError):
                self.offer.exchange(self.channel, request, result)
        self.share.assert_not_called()
        self.offer.exchange(self.channel, payload(self.request), self.result)
        self.share.assert_called_once()

    def test_partial_native_duplication_cannot_replay(self):
        self.share.side_effect = OSError("second native duplication failed")
        with self.assertRaises(OSError):
            self.offer.exchange(self.channel, payload(self.request), self.result)
        self.share.side_effect = None
        with self.assertRaises(WebShellControlError):
            self.offer.exchange(self.channel, payload(self.request), self.result)
        self.share.assert_called_once()
        for listener in self.listeners:
            listener.close.assert_not_called()

    def test_nonwindows_or_closed_or_nonverified_channel_is_refused(self):
        with self.assertRaises(WebShellControlError):
            self.offer.exchange(Mock(), payload(self.request), self.result)
        with (
            patch.object(handoff, "os", SimpleNamespace(name="posix", getpid=os.getpid)),
            self.assertRaises(WebShellControlError),
        ):
            self.offer.exchange(self.channel, payload(self.request), self.result)
        self.offer.close()
        with self.assertRaises(WebShellControlError):
            self.offer.exchange(self.channel, payload(self.request), self.result)
        self.share.assert_not_called()

    def test_receipt_rejects_changed_binding_and_cleans_partial_native_import(self):
        from branespace.app.runtime.web_shell import control
        from branespace.bootstrap.home import installed_runtime

        home = Path.cwd() / "inert-listener-fixture"
        transfer = runtime.WindowsStorageTransfer(home, Mock(), _key=runtime._MAINTENANCE_KEY)
        self.addCleanup(transfer.close)
        observation = InstanceUpdateObservation(
            home,
            self.request.generation_id,
            self.request.update_id,
            self.request.selection_digest,
            "stopped",
        )
        metadata = SimpleNamespace(initial_pairing_issued=True, shell_port=40002)
        request = {}

        def send(channel, value):
            request.update(value)

        def response(channel):
            return request | {"core": "Y29yZQ==", "shell": "c2hlbGw="}

        with (
            patch.object(control, "_connect_control") as connect,
            patch.object(control, "send_control_payload", side_effect=send),
            patch.object(control, "receive_control_payload", side_effect=response) as receive,
            patch.object(
                installed_runtime, "load_installed_runtime_metadata", return_value=metadata
            ) as load,
            patch.object(handoff.socket, "fromshare", create=True) as restore,
        ):
            connect.return_value.__enter__.return_value = self.channel
            receive.side_effect = lambda channel: response(channel) | {"update_id": str(uuid4())}
            with self.assertRaises(WebShellControlError):
                handoff.receive_windows_update_listeners(observation, transfer)
            restore.assert_not_called()
            receive.side_effect = response
            restore.side_effect = [self.listeners[0], OSError("invalid second socket")]
            with self.assertRaises(WebShellControlError):
                handoff.receive_windows_update_listeners(observation, transfer)
            self.listeners[0].close.assert_called_once()
            self.listeners[0].reset_mock()
            restore.side_effect = self.listeners
            load.side_effect = [metadata, SimpleNamespace(shell_port=50000)]
            with self.assertRaises(WebShellControlError):
                handoff.receive_windows_update_listeners(observation, transfer)
            for listener in self.listeners:
                listener.close.assert_called_once()

    def test_os_peer_remains_held_through_duplication_and_is_rechecked(self):
        security = WindowsControlSecurity.__new__(WindowsControlSecurity)
        security.user = "expected-user"
        security.require_process_principal = Mock()
        security.process_user = Mock(return_value=security.user)
        security.kernel = Mock()
        security.kernel.OpenProcess.return_value = 35
        security.kernel.WaitForSingleObject.return_value = 258
        identity = [21]

        def identify(handle, pid):
            self.assertEqual(handle, 42)
            pid._obj.value = identity[0]
            return True

        security.kernel.GetNamedPipeClientProcessId = identify
        with security.peer_process(42, server=True) as pid:
            self.assertEqual(pid, 21)
            security.kernel.CloseHandle.assert_not_called()
        security.kernel.CloseHandle.assert_called_once_with(35)
        security.kernel.CloseHandle.reset_mock()
        with self.assertRaises(OSError), security.peer_process(42, server=True):
            identity[0] = 22
        security.kernel.CloseHandle.assert_called_once_with(35)

    def test_channel_uses_verified_peer_pid_and_retains_process_until_both_shares(self):
        held = []

        @contextmanager
        def peer(handle, *, server):
            self.assertEqual((handle, server), (42, True))
            held.append(True)
            try:
                yield 123
            finally:
                held.pop()

        @contextmanager
        def exclusive(deadline):
            self.assertGreater(deadline, time.monotonic())
            yield

        def share(pid):
            self.assertEqual((pid, held), (123, [True]))
            return b"protocol-info"

        listeners = (SimpleNamespace(share=share), SimpleNamespace(share=share))
        self.channel.pipe = SimpleNamespace(
            handle=42,
            exclusive=exclusive,
            api=SimpleNamespace(security=SimpleNamespace(peer_process=peer)),
        )
        # Use the actual channel method, not this class's exchange-boundary stub.
        with patch.object(WindowsControlChannel, "share_listeners", _SHARE_LISTENERS):
            self.assertEqual(
                self.channel.share_listeners(listeners), (b"protocol-info", b"protocol-info")
            )
        self.assertFalse(held)


_SHARE_LISTENERS = WindowsControlChannel.share_listeners


def native_source(home, state):
    """Real supervisor control loop with inert settled children; no Core or DB."""
    from branespace.app.runtime.web_shell.supervisor import WebShellSession
    from branespace.bootstrap.home.installed_runtime import (
        InstalledRuntimeMetadata,
        persist_installed_runtime_metadata,
    )
    from branespace.bootstrap.home.paths import ensure_home

    home = ensure_home(Path(home))
    with ExitStack() as stack:
        stack.enter_context(runtime.personal_storage_runtime(home))
        core = stack.enter_context(_reserve_loopback_listener())
        shell = stack.enter_context(_reserve_loopback_listener())
        core.listen(8)
        shell.listen(8)
        persist_installed_runtime_metadata(
            home,
            InstalledRuntimeMetadata.create(
                shell_port=shell.getsockname()[1]
            ).mark_initial_pairing_issued(),
        )
        listener = bind_installed_runtime_control(home)
        stack.callback(listener.close)
        request = selection()
        result = WebShellUpdateResult.for_request(
            replace(request, operation="inspect_update"),
            generation_id=request.generation_id,
            state=state,
        )
        session = object.__new__(WebShellSession)
        session._control_listener = listener
        session._shutdown_requested = threading.Event()
        session._lifecycle_lock = threading.Lock()
        session._closed = False
        session._update_shutdown = SimpleNamespace(result=lambda: result)
        session._native_handoff = handoff.WindowsUpdateHandoff((core, shell))
        thread = threading.Thread(target=session._serve_control, daemon=True)
        thread.start()
        print(
            json.dumps(
                {
                    "request": payload(request),
                    "ports": [core.getsockname()[1], shell.getsockname()[1]],
                }
            ),
            flush=True,
        )
        try:
            if input() != "release":
                raise AssertionError("Unexpected inert listener fixture instruction")
        finally:
            session._shutdown_requested.set()
            thread.join(3)
            if thread.is_alive():
                raise AssertionError("Native control fixture did not settle")
            session._native_handoff.close()
    print("source-released", flush=True)


@unittest.skipUnless(os.name == "nt", "Native Windows socket duplication is required")
class WindowsListenerTransferNativeTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.directory / "instance"

    @contextmanager
    def source(self, state="stopped"):
        root = str(Path(branespace.__file__).resolve().parent.parent)
        code = (
            "import sys;sys.path.insert(0,sys.argv[1]);"
            "from tests.unit.release.web_shell_delivery.windows_tasks.test_listener_transfer "
            "import native_source;native_source(sys.argv[2],sys.argv[3])"
        )
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", code, root, str(self.home), state],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        lines = queue.Queue()
        thread = threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True)
        thread.start()
        try:
            first = lines.get(timeout=15)
            if not first:
                _, error = process.communicate(timeout=3)
                self.fail("Inert source did not start: " + error)
            info = json.loads(first)
            request = info["request"]
            observation = InstanceUpdateObservation(
                self.home,
                request["generation_id"],
                request["update_id"],
                request["selection_digest"],
                "stopped",
            )
            yield process, observation, info["ports"]
        finally:
            if process.poll() is None:
                try:
                    process.communicate("release\n", timeout=5)
                except subprocess.TimeoutExpired:
                    # This fixture has no Core, database or effect ownership.
                    process.kill()
                    process.communicate(timeout=5)
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()
            thread.join(1)

    def release(self, source):
        out, error = source.communicate("release\n", timeout=5)
        self.assertEqual((source.returncode, out.strip(), error), (0, "source-released", ""))

    def test_exact_supervisor_offer_keeps_ports_after_source_exit_and_blocks_other_bind(self):
        with (
            self.source() as (source, observation, ports),
            runtime.windows_storage_transfer(self.home) as transfer,
        ):
            with self.assertRaises(WebShellControlError):
                handoff.receive_windows_update_listeners(
                    replace(observation, update_id=str(uuid4())), transfer
                )
            with handoff.receive_windows_update_listeners(observation, transfer) as received:
                listeners = received.require(self.home)
                self.assertEqual([item.getsockname()[1] for item in listeners], ports)
                self.assertTrue(all(not item.get_inheritable() for item in listeners))
                with self.assertRaises(WebShellControlError):
                    handoff.receive_windows_update_listeners(observation, transfer)
                self.release(source)
                proof = transfer.claim()
                runtime.require_storage_maintenance(proof, self.home)
                for listener, port in zip(listeners, ports, strict=True):
                    with self.assertRaises(OSError):
                        _reserve_loopback_listener(port)
                    listener.settimeout(2)
                    with socket.create_connection(("127.0.0.1", port), timeout=2) as client:
                        client.sendall(b"fixture")
                        accepted, _ = listener.accept()
                        with accepted:
                            accepted.settimeout(2)
                            self.assertEqual(accepted.recv(7), b"fixture")
            with self.assertRaises(OSError):
                received.require(self.home)
        self.assertFalse((self.home / "data/branespace.sqlite3").exists())

    def test_running_generation_cannot_export_and_originals_remain_reserved(self):
        with self.source("ready") as (source, observation, ports):
            with runtime.windows_storage_transfer(self.home) as transfer:
                with self.assertRaises(WebShellControlError):
                    handoff.receive_windows_update_listeners(observation, transfer)
                for port in ports:
                    with self.assertRaises(OSError):
                        _reserve_loopback_listener(port)
                with self.assertRaises(CoreStorageUnavailable):
                    transfer.claim()
            self.release(source)


def exercise_native_listeners():
    from tests.unit.app.runtime.test_web_shell_control import WindowsNativeControlTests

    suite = unittest.TestSuite(
        (
            unittest.defaultTestLoader.loadTestsFromTestCase(WindowsListenerTransferNativeTests),
            unittest.defaultTestLoader.loadTestsFromTestCase(WindowsNativeControlTests),
        )
    )
    expected = suite.countTestCases()
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
    if result.testsRun != expected or result.skipped or not result.wasSuccessful():
        raise AssertionError("Native Windows listener transfer checks did not pass")


if __name__ == "__main__":
    unittest.main()
