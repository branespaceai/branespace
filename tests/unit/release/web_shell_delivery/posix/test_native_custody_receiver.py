"""Actual macOS/Linux holder-to-updater transfer, without a release build."""

import array
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.custody import receiver
from branespace.app.runtime.custody.updates import InstanceUpdateObservation
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    _connect_control,
    bind_installed_runtime_control,
    send_control_payload,
)
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.bootstrap.storage.runtime import (
    borrow_native_storage_maintenance,
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.unit.release.web_shell_delivery.posix import (
    test_native_application_guard as guard_fixture,
)


@unittest.skipUnless(sys.platform in {"darwin", "linux"}, "Native POSIX custody transport")
class NativeHolderFixture:
    setUpClass = classmethod(guard_fixture.NativeApplicationGuardTests.setUpClass.__func__)

    def setUp(self):
        self.root = Path(
            self.enterContext(
                tempfile.TemporaryDirectory(
                    prefix="bnr-", dir="/private/tmp" if sys.platform == "darwin" else "/tmp"
                )
            )
        ).resolve()
        self.home = self.root / "home"
        initialize_selected_core(self.home)
        image = self.root / "BranespaceUpdateHold"
        shutil.copyfile(self.binary, image)
        image.chmod(0o500)
        with ExitStack() as stack:
            storage = stack.enter_context(personal_storage_runtime(self.home))
            directory, database = storage.duplicate_native_update_handles()
            stack.callback(os.close, directory)
            stack.callback(os.close, database)
            runtime = stack.enter_context(_acquire_installed_runtime_lock(self.home))
            runtime_fd = runtime.duplicate_native_handle()
            stack.callback(os.close, runtime_fd)
            control = bind_installed_runtime_control(self.home)
            self.addCleanup(control.close)
            stack.callback(control.socket.close)
            listeners = [stack.enter_context(socket.socket()) for _ in range(2)]
            for listener in listeners:
                listener.bind(("127.0.0.1", 0))
                listener.listen(4)
            self.addresses = tuple(listener.getsockname() for listener in listeners)
            self.observation = self.update_observation()
            descriptors = (directory, runtime_fd, database, control.socket.fileno()) + tuple(
                listener.fileno() for listener in listeners
            )
            payload = dict(
                zip(
                    (
                        "directory_fd",
                        "runtime_fd",
                        "storage_fd",
                        "control_fd",
                        "core_fd",
                        "shell_fd",
                    ),
                    descriptors,
                    strict=True,
                )
            ) | {
                "schema": "branespace.native_update_hold.v1",
                "generation_id": self.observation.generation_id,
                "update_id": self.observation.update_id,
                "selection_digest": self.observation.selection_digest,
            }
            raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            read_end, write_end = os.pipe()
            stack.callback(os.close, read_end)
            stack.callback(os.close, write_end)
            self.assertEqual(os.write(write_end, raw), len(raw))
            self.holder = subprocess.Popen(
                [str(image), "--branespace-update-hold", str(read_end), str(len(raw))],
                pass_fds=(*descriptors, read_end),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={"LANG": "C", "LC_ALL": "C"},
            )
            self.addCleanup(self.settle)
        self.wait_state("retained")

    def update_observation(self):
        return InstanceUpdateObservation(self.home, str(uuid4()), str(uuid4()), "d" * 64, "stopped")

    def settle(self):
        if self.holder.poll() is None:
            self.holder.terminate()
        self.holder.communicate(timeout=5)

    def wait_state(self, expected):
        deadline = time.monotonic() + 5
        while True:
            if self.holder.poll() is not None:
                self.fail(self.holder.communicate(timeout=2)[1].decode(errors="replace"))
            try:
                state = receiver.inspect_native_update_custody(self.observation)
            except WebShellControlError:
                state = "unavailable"
            if state == expected:
                return
            self.assertLess(time.monotonic(), deadline, state)
            time.sleep(0.02)

    def assert_excluded(self, *, holder_alive=True):
        if holder_alive:
            self.assertIsNone(self.holder.poll())
        for enter in (personal_storage_runtime, personal_storage_maintenance):
            with self.assertRaises(CoreStorageUnavailable), enter(self.home, require_existing=True):
                self.fail("native holder released storage custody")
        for address in self.addresses:
            with socket.socket() as candidate, self.assertRaises(OSError):
                candidate.bind(address)


class NativeCustodyReceiverTests(NativeHolderFixture, unittest.TestCase):
    def child_receiver(self):
        parent, child = socket.socketpair()
        pid = os.fork()
        if pid == 0:
            parent.close()
            try:
                with receiver.receive_native_update_custody(self.observation) as custody:
                    child.sendall(b"ready")
                    while True:
                        command = child.recv(1)
                        if command == b"c":
                            custody.close()
                            child.sendall(b"closed")
                        elif command == b"k":
                            child.sendmsg(
                                [b"r"],
                                [
                                    (
                                        socket.SOL_SOCKET,
                                        socket.SCM_RIGHTS,
                                        array.array("i", [custody._completion]),
                                    )
                                ],
                            )
                        else:
                            os._exit(0)
            except BaseException:
                os._exit(77)
        child.close()
        parent.settimeout(5)

        def cleanup():
            parent.close()
            try:
                settled, _ = os.waitpid(pid, os.WNOHANG)
                if settled == 0:
                    os.kill(pid, 15)  # Still our unreaped disposable child.
                    os.waitpid(pid, 0)
            except ChildProcessError:
                pass

        self.addCleanup(cleanup)
        self.assertEqual(parent.recv(5), b"ready")
        return pid, parent

    def test_recovery_requires_departed_peer_and_is_not_an_ordinary_transfer_retry(self):
        pid, channel = self.child_receiver()
        self.wait_state("dispatched")
        with self.assertRaises(WebShellControlError):
            receiver.recover_native_update_custody(self.observation)
        channel.sendall(b"c")
        self.assertEqual(channel.recv(6), b"closed")
        self.wait_state("dispatched")  # Closed reader alone cannot replace a live updater.
        with self.assertRaises(WebShellControlError):
            receiver.recover_native_update_custody(self.observation)
        channel.sendall(b"q")
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 0)
        self.wait_state("recoverable")
        with self.assertRaises(WebShellControlError):
            receiver.receive_native_update_custody(self.observation)
        with self.assertRaises(WebShellControlError):
            receiver.recover_native_update_custody(
                replace(self.observation, update_id=str(uuid4()))
            )
        with receiver.recover_native_update_custody(self.observation) as custody:
            self.assertEqual(len(custody.descriptors), 6)
            self.assert_excluded()
            self.wait_state("dispatched")
            with self.assertRaises(WebShellControlError):
                receiver.recover_native_update_custody(self.observation)

    def test_surviving_completion_reader_prevents_recovery_after_peer_exit(self):
        pid, channel = self.child_receiver()
        channel.sendall(b"k")
        data, rights, flags, _ = channel.recvmsg(1, socket.CMSG_SPACE(array.array("i").itemsize))
        self.assertEqual((data, flags, len(rights)), (b"r", 0, 1))
        level, kind, raw = rights[0]
        self.assertEqual((level, kind), (socket.SOL_SOCKET, socket.SCM_RIGHTS))
        values = array.array("i")
        values.frombytes(raw)
        self.assertEqual(len(values), 1)
        reader = values[0]
        try:
            channel.sendall(b"q")
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 0)
            self.wait_state("dispatched")
            with self.assertRaises(WebShellControlError):
                receiver.recover_native_update_custody(self.observation)
        finally:
            os.close(reader)
        self.wait_state("recoverable")
        with receiver.recover_native_update_custody(self.observation):
            self.assert_excluded()

    def test_received_handles_capture_real_database_without_releasing_original_holder(self):
        from branespace.app.services.backups.personal import (
            create_personal_backup_under_maintenance,
        )
        from branespace.app.services.backups.personal_restore import (
            verify_personal_backup_under_maintenance,
        )

        with receiver.receive_native_update_custody(self.observation) as custody:
            directory, runtime, database, control, core, shell = custody.descriptors
            self.assertTrue(all(not os.get_inheritable(fd) for fd in custody.descriptors))
            for fd, expected in zip((core, shell), self.addresses, strict=True):
                with socket.socket(fileno=os.dup(fd)) as listener:
                    self.assertEqual(listener.getsockname(), expected)
            with borrow_native_storage_maintenance(
                self.home, directory=directory, descriptor=database
            ) as maintenance:
                manifest = create_personal_backup_under_maintenance(
                    home=self.home,
                    custody=maintenance,
                    directory=self.root / "backup",
                    admission_directory=self.root / "recovery",
                )
                self.assertEqual(
                    verify_personal_backup_under_maintenance(
                        home=self.home,
                        custody=maintenance,
                        backup_directory=self.root / "backup",
                    ),
                    manifest,
                )
            self.assert_excluded()
            self.wait_state("dispatched")
            with self.assertRaises(WebShellControlError):
                receiver.receive_native_update_custody(self.observation)
        with self.assertRaises(WebShellControlError):
            _ = custody.descriptors
        self.assert_excluded()

    def test_lost_transfer_acknowledgement_is_inspectable_and_never_repeated(self):
        with _connect_control(self.home, 2) as channel:
            send_control_payload(channel, receiver._request(self.observation, "receive_custody"))
            # Admit the peer and dispatch before discarding the entire response.
            # Disconnecting before peer authentication proves no transfer at all.
            self.wait_state("dispatched")
        self.wait_state("dispatched")
        with self.assertRaises(WebShellControlError):
            receiver.receive_native_update_custody(self.observation)
        self.assert_excluded()

    def test_wrong_update_cannot_consume_the_single_transfer(self):
        for changed in (
            replace(self.observation, update_id=str(uuid4())),
            replace(self.observation, generation_id=str(uuid4())),
            replace(self.observation, selection_digest="e" * 64),
            replace(self.observation, state="ready"),
            replace(self.observation, generation_id="", update_id="", selection_digest=""),
        ):
            with self.subTest(changed=changed), self.assertRaises(WebShellControlError):
                receiver.receive_native_update_custody(changed)
            self.wait_state("retained")
        with receiver.receive_native_update_custody(self.observation):
            self.assert_excluded()

    def test_malformed_closed_frames_do_not_consume_custody(self):
        payload = receiver._request(self.observation, "receive_custody")

        def encode(value):
            return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()

        raw = encode(payload)
        invalid = (
            raw + b" ",
            raw.replace(b'"version":1', b'"version":true'),
            raw.replace(b'"version":1', b'"version":1.0'),
            raw.replace(b'"version":1', b'"version":01'),
            raw.replace(b'"version":1', b'"version":2147483648'),
            raw.replace(b'"version":1', b'"version":1,"version":1'),
            raw.replace(b'"operation"', b'"\\u006fperation"'),
            encode(payload | {"unknown": "field"}),
            encode(payload | {"receiver_token": str(uuid4())}),
            encode(payload | {"application_intent": {}}),
            raw.replace(b'"receive_custody"', b'"receive_\xffcustody"'),
            raw + b"\x00",
        )
        for body in invalid:
            with self.subTest(body=body), _connect_control(self.home, 3) as channel:
                channel.sendall(len(body).to_bytes(4, "big") + body)
                self.assertEqual(channel.recv(1), b"")
            self.wait_state("retained")
        with receiver.receive_native_update_custody(self.observation):
            self.assert_excluded()

    def test_partial_control_frame_has_a_deadline_without_releasing_custody(self):
        with _connect_control(self.home, 4) as channel:
            channel.sendall((100).to_bytes(4, "big") + b"{")
            self.assertEqual(channel.recv(1), b"")
        self.wait_state("retained")
        self.assert_excluded()

    def test_stopped_update_inspection_does_not_cancel_or_transfer_resources(self):
        from branespace.app.runtime.web_shell.control import (
            WebShellUpdateRequest,
            request_installed_runtime_control,
        )

        result = request_installed_runtime_control(
            self.home, WebShellUpdateRequest(str(uuid4()), "inspect_update", "", "", "")
        )
        self.assertEqual(
            (result.state, result.generation_id, result.update_id, result.selection_digest),
            (
                "stopped",
                self.observation.generation_id,
                self.observation.update_id,
                self.observation.selection_digest,
            ),
        )
        for operation in ("prepare_update", "stop_update", "cancel_update"):
            with self.subTest(operation=operation):
                result = request_installed_runtime_control(
                    self.home,
                    WebShellUpdateRequest(
                        str(uuid4()),
                        operation,
                        self.observation.generation_id,
                        self.observation.update_id,
                        self.observation.selection_digest,
                    ),
                )
                self.assertEqual(
                    result.state, "unavailable" if operation == "cancel_update" else "stopped"
                )
                self.wait_state("retained")
                self.assert_excluded()

    def test_takeover_retires_holder_while_receiver_retains_all_resources(self):
        with receiver.receive_native_update_custody(self.observation) as custody:
            self.assertEqual(custody.inspect_takeover(), "pending")
            with self.assertRaises(WebShellControlError):
                custody.take_over(replace(self.observation, update_id=str(uuid4())))
            with self.assertRaises(WebShellControlError):
                receiver._exchange(
                    self.observation,
                    "take_over_custody",
                    transfer=False,
                    receiver_token=str(uuid4()),
                )
            self.assert_excluded()
            custody.take_over(self.observation)
            self.assertEqual(self.holder.wait(timeout=5), 0)
            self.assertEqual(custody.inspect_takeover(), "taken_over")
            self.assert_excluded(holder_alive=False)
            with self.assertRaises(WebShellControlError):
                custody.take_over(self.observation)
        with personal_storage_maintenance(self.home, require_existing=True):
            pass
        for address in self.addresses:
            with socket.socket() as candidate:
                candidate.bind(address)

    def test_lost_takeover_reply_uses_completion_pipe_without_repeating_command(self):
        receive = receiver._receive
        calls = []

        def lost_reply(channel, request, **kwargs):
            receive(channel, request, **kwargs)
            calls.append(request["operation"])
            raise WebShellControlError("synthetic lost takeover acknowledgement")

        with receiver.receive_native_update_custody(self.observation) as custody:
            with patch.object(receiver, "_receive", side_effect=lost_reply):
                custody.take_over(self.observation)
            self.assertEqual(calls, ["take_over_custody"])
            self.assertEqual(self.holder.wait(timeout=5), 0)
            self.assertEqual(custody.inspect_takeover(), "taken_over")
            self.assert_excluded(holder_alive=False)

    def test_holder_exit_without_completion_is_not_takeover_proof(self):
        with receiver.receive_native_update_custody(self.observation) as custody:
            self.settle()
            self.assertEqual(custody.inspect_takeover(timeout_seconds=1), "unconfirmed")
            with (
                patch.object(receiver, "_exchange") as exchange,
                self.assertRaises(WebShellControlError),
            ):
                custody.take_over(self.observation)
            exchange.assert_not_called()
            self.assert_excluded(holder_alive=False)


@unittest.skipUnless(os.name == "posix", "Unix ancillary handle validation")
class CustodyFrameTests(unittest.TestCase):
    def test_invalid_frames_close_all_received_descriptors(self):
        request = {
            "schema": "branespace.native_custody_request.v1",
            "version": 1,
            "request_id": str(uuid4()),
            "operation": "receive_custody",
            "generation_id": str(uuid4()),
            "update_id": str(uuid4()),
            "selection_digest": "a" * 64,
        }
        valid = request | {
            "schema": "branespace.native_custody_result.v1",
            "state": "dispatched",
            "descriptor_count": 7,
            "receiver_token": str(uuid4()),
        }
        for change, handle_count, transfer, truncated in (
            ({"version": True}, 7, True, False),
            ({"descriptor_count": True}, 7, True, False),
            ({"descriptor_count": 5}, 7, True, False),
            ({"update_id": str(uuid4())}, 7, True, False),
            ({"state": {}}, 7, True, False),
            ({"extra": "unrecognized"}, 7, True, False),
            ({"descriptor_count": 8}, 8, True, False),
            ({"descriptor_count": 20}, 20, True, False),
            ({}, 7, False, False),
            ({}, 7, True, True),
            ({"receiver_token": False}, 7, True, False),
            ({"receiver_token": "invalid"}, 7, True, False),
            ({}, 7, True, False),
        ):
            with (
                self.subTest(change=change, count=handle_count, transfer=transfer),
                ExitStack() as stack,
            ):
                left, right = socket.socketpair()
                stack.enter_context(left)
                stack.enter_context(right)
                descriptors = [
                    stack.enter_context(tempfile.TemporaryFile()).fileno()
                    for _ in range(handle_count)
                ]
                body = json.dumps(valid | change, sort_keys=True, separators=(",", ":")).encode()
                raw = len(body).to_bytes(4, "big") + body
                if truncated:
                    raw = raw[:-10]
                left.sendmsg(
                    [raw], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", descriptors))]
                )
                left.shutdown(socket.SHUT_WR)
                observed = []

                def receive(*args, right=right, observed=observed):
                    result = right.recvmsg(*args)
                    values = array.array("i")
                    values.frombytes(result[1][0][2])
                    observed.extend(values)
                    return result

                channel = Mock(wraps=right)
                channel.recvmsg.side_effect = receive
                with warnings.catch_warnings(record=True) as emitted:
                    warnings.simplefilter("always", RuntimeWarning)
                    with self.assertRaises(WebShellControlError):
                        receiver._receive(channel, request, transfer=transfer)
                if handle_count <= 16:
                    self.assertEqual(emitted, [])
                for warning in emitted:
                    self.assertIs(warning.category, RuntimeWarning)
                    self.assertIn("ancillary", str(warning.message))
                self.assertEqual(len(observed), min(16, handle_count))
                for descriptor in observed:
                    with self.assertRaises(OSError):
                        os.fstat(descriptor)

    def test_connection_cleanup_failure_closes_received_handles_without_retry(self):
        @contextmanager
        def connection(*_):
            yield Mock()
            raise OSError("synthetic connection close failure")

        with tempfile.TemporaryFile() as source:
            descriptors = tuple(os.dup(source.fileno()) for _ in range(6))
        custody = receiver.NativeUpdateCustody(descriptors)
        self.addCleanup(custody.close)
        observation = Mock()
        with (
            patch.object(receiver, "_request", return_value={}),
            patch.object(receiver, "_connect_control", connection),
            patch.object(receiver, "_receive", return_value=custody) as receive,
            self.assertRaises(WebShellControlError),
        ):
            receiver.receive_native_update_custody(observation)
        receive.assert_called_once()
        for descriptor in descriptors:
            with self.assertRaises(OSError):
                os.fstat(descriptor)

    def test_completion_pipe_cannot_be_written_by_receiver(self):
        request = {
            "schema": "branespace.native_custody_request.v1",
            "version": 1,
            "request_id": str(uuid4()),
            "operation": "receive_custody",
            "generation_id": str(uuid4()),
            "update_id": str(uuid4()),
            "selection_digest": "a" * 64,
        }
        response = request | {
            "schema": "branespace.native_custody_result.v1",
            "state": "dispatched",
            "descriptor_count": 7,
            "receiver_token": str(uuid4()),
        }
        with ExitStack() as stack:
            left, right = socket.socketpair()
            stack.enter_context(left)
            stack.enter_context(right)
            descriptors = [stack.enter_context(tempfile.TemporaryFile()).fileno() for _ in range(6)]
            read_end, write_end = os.pipe()
            stack.callback(os.close, read_end)
            stack.callback(os.close, write_end)
            body = json.dumps(response, sort_keys=True, separators=(",", ":")).encode()
            left.sendmsg(
                [len(body).to_bytes(4, "big") + body],
                [
                    (
                        socket.SOL_SOCKET,
                        socket.SCM_RIGHTS,
                        array.array("i", descriptors + [write_end]),
                    )
                ],
            )
            with (
                patch.object(receiver.os, "close", wraps=os.close) as close,
                self.assertRaises(WebShellControlError),
            ):
                receiver._receive(right, request, transfer=True)
            self.assertEqual(close.call_count, 7)
            for call in close.call_args_list:
                with self.assertRaises(OSError):
                    os.fstat(call.args[0])
