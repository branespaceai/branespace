from __future__ import annotations

import errno
import os
import select
import threading
import time
import unittest
from contextlib import suppress
from unittest.mock import patch

from branespace.app.runtime.computer import execution_terminal as terminal_module
from branespace.app.runtime.computer.execution_terminal import (
    ComputerExecutionControllingTerminalInterruptedError,
    ComputerExecutionControllingTerminalUnavailableError,
    open_local_computer_execution_controlling_terminal,
)

_NATIVE_TIMEOUT_SECONDS = 5.0
_PACKET = b'{"schema_id":"computer.execute.challenge_packet.direct_supervised.v1"}'
_DISPLAY = b"SAFE COMPUTER EXECUTION DISPLAY\n"
_EXPECTED_PHRASE = b"execute c2445d3a30cca3f9"
_SECRET_EXCEPTION_MARKER = "terminal-secret-exception-marker"


def _wait_for_hidden_terminal(master_descriptor: int) -> None:
    deadline = time.monotonic() + _NATIVE_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        attributes = terminal_module._termios.tcgetattr(master_descriptor)
        if attributes[3] & terminal_module._ECHO_FLAG == 0:
            return
        time.sleep(0.005)
    raise AssertionError("native PTY did not enter hidden-input mode")


def _read_until(
    descriptor: int,
    marker: bytes,
    *,
    timeout: float = _NATIVE_TIMEOUT_SECONDS,
) -> bytes:
    deadline = time.monotonic() + timeout
    collected = bytearray()
    while marker not in collected:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"timed out waiting for marker {marker!r}")
        readable, _, _ = select.select((descriptor,), (), (), remaining)
        if not readable:
            raise AssertionError(f"timed out waiting for marker {marker!r}")
        try:
            chunk = os.read(descriptor, 4_096)
        except OSError as exception:
            raise AssertionError("native PTY closed before marker") from exception
        if not chunk:
            raise AssertionError("native PTY reached EOF before marker")
        collected.extend(chunk)
    return bytes(collected)


def _read_pipe(descriptor: int) -> bytes:
    deadline = time.monotonic() + _NATIVE_TIMEOUT_SECONDS
    collected = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError("timed out waiting for native child result")
        readable, _, _ = select.select((descriptor,), (), (), remaining)
        if not readable:
            raise AssertionError("timed out waiting for native child result")
        chunk = os.read(descriptor, 4_096)
        if not chunk:
            return bytes(collected)
        collected.extend(chunk)


def _close_and_reap_native_child(pid: int, *descriptors: int) -> int:
    for descriptor in descriptors:
        with suppress(OSError):
            os.close(descriptor)
    waited_pid, wait_status = os.waitpid(pid, 0)
    if waited_pid != pid:
        raise AssertionError("native child identity changed")
    return wait_status


class ComputerExecutionControllingTerminalNativeTests(unittest.TestCase):
    def test_eintr_with_set_event_maps_to_exact_internal_interruption(self) -> None:
        reader, writer = os.pipe()
        try:
            for boundary in ("select", "read"):
                with self.subTest(boundary=boundary):
                    event = threading.Event()

                    def interrupt(*_args: object, exact_event=event) -> None:
                        exact_event.set()
                        raise InterruptedError(errno.EINTR, "interrupted")

                    readiness = (
                        interrupt if boundary == "select" else lambda *_args: ([reader], [], [])
                    )
                    read = interrupt if boundary == "read" else os.read
                    with (
                        patch.object(terminal_module, "_WAIT_FOR_READABLE", readiness),
                        patch.object(terminal_module, "_READ_DESCRIPTOR", read),
                        self.assertRaises(terminal_module._TerminalInputInterrupted),
                    ):
                        terminal_module._read_bounded_line(
                            reader,
                            maximum_content_bytes=80,
                            interruption_event=event,
                        )
        finally:
            os.close(reader)
            os.close(writer)

    def test_native_pty_keeps_packet_hidden_restores_and_matches_phrase(self) -> None:
        ready_reader, ready_writer = os.pipe()
        phrase_ready_reader, phrase_ready_writer = os.pipe()
        result_reader, result_writer = os.pipe()
        pid, master_descriptor = os.forkpty()
        if pid == 0:
            os.close(ready_reader)
            os.close(phrase_ready_reader)
            os.close(result_reader)
            read_count = 0

            def open_controlling_terminal(path: str, flags: int) -> int:
                if (
                    path != terminal_module._CONTROLLING_TERMINAL_PATH
                    or flags != terminal_module._OPEN_FLAGS
                ):
                    raise RuntimeError("unexpected terminal open request")
                descriptor = os.dup(0)
                descriptor_flags = terminal_module._fcntl.fcntl(
                    descriptor,
                    terminal_module._fcntl.F_GETFD,
                )
                terminal_module._fcntl.fcntl(
                    descriptor,
                    terminal_module._fcntl.F_SETFD,
                    descriptor_flags | terminal_module._fcntl.FD_CLOEXEC,
                )
                return descriptor

            def read_terminal(descriptor: int, maximum_bytes: int) -> bytes:
                nonlocal read_count
                read_count += 1
                if read_count == 1:
                    os.write(ready_writer, b"READY")
                    os.close(ready_writer)
                elif read_count == 2:
                    os.write(phrase_ready_writer, b"READY")
                    os.close(phrase_ready_writer)
                return os.read(descriptor, maximum_bytes)

            try:
                original = terminal_module._termios.tcgetattr(0)
                with (
                    patch.object(
                        terminal_module,
                        "_OPEN_DESCRIPTOR",
                        open_controlling_terminal,
                    ),
                    patch.object(
                        terminal_module,
                        "_READ_DESCRIPTOR",
                        read_terminal,
                    ),
                ):
                    session = open_local_computer_execution_controlling_terminal()
                    packet = session.read_hidden_approval_packet()
                    matched = session.present_and_confirm(
                        display_bytes=_DISPLAY,
                        expected_phrase=_EXPECTED_PHRASE,
                    )
                restored = terminal_module._termios.tcgetattr(0) == original
                result = (
                    b"OK:"
                    + (b"1" if matched else b"0")
                    + b":"
                    + (b"1" if restored else b"0")
                    + b":"
                    + packet
                )
            except BaseException as exception:
                result = b"FAIL:" + type(exception).__name__.encode("ascii", "replace")
            with suppress(BaseException):
                os.close(ready_writer)
            with suppress(BaseException):
                os.close(phrase_ready_writer)
            with suppress(BaseException):
                os.write(result_writer, result)
            os.close(result_writer)
            os._exit(0)

        os.close(ready_writer)
        os.close(phrase_ready_writer)
        os.close(result_writer)
        try:
            ready = _read_pipe(ready_reader)
            if ready != b"READY":
                early_result = _read_pipe(result_reader)
                self.fail(f"native child failed before hidden input: {early_result!r}")
            _wait_for_hidden_terminal(master_descriptor)
            os.write(master_descriptor, _PACKET + b"\n")
            try:
                observed_display = _read_until(master_descriptor, b"SAFE COMPUTER")
            except AssertionError:
                early_result = _read_pipe(result_reader)
                self.fail(f"native child failed before presentation: {early_result!r}")
            self.assertNotIn(_PACKET, observed_display)
            phrase_ready = _read_pipe(phrase_ready_reader)
            if phrase_ready != b"READY":
                early_result = _read_pipe(result_reader)
                self.fail(f"native child failed before phrase input: {early_result!r}")
            os.write(master_descriptor, _EXPECTED_PHRASE + b"\n")
            result = _read_pipe(result_reader)
        finally:
            wait_status = _close_and_reap_native_child(
                pid,
                master_descriptor,
                ready_reader,
                phrase_ready_reader,
                result_reader,
            )
        self.assertTrue(os.WIFEXITED(wait_status))
        self.assertEqual(os.WEXITSTATUS(wait_status), 0)
        self.assertEqual(result, b"OK:1:1:" + _PACKET)

    def test_interrupt_event_wakes_blocked_phrase_read_and_restores_terminal(self) -> None:
        interrupt_reader, interrupt_writer = os.pipe()
        result_reader, result_writer = os.pipe()
        pid, master_descriptor = os.forkpty()
        if pid == 0:
            os.close(interrupt_writer)
            os.close(result_reader)

            def open_controlling_terminal(path: str, flags: int) -> int:
                if (
                    path != terminal_module._CONTROLLING_TERMINAL_PATH
                    or flags != terminal_module._OPEN_FLAGS
                ):
                    raise RuntimeError("unexpected terminal open request")
                descriptor = os.dup(0)
                descriptor_flags = terminal_module._fcntl.fcntl(
                    descriptor,
                    terminal_module._fcntl.F_GETFD,
                )
                terminal_module._fcntl.fcntl(
                    descriptor,
                    terminal_module._fcntl.F_SETFD,
                    descriptor_flags | terminal_module._fcntl.FD_CLOEXEC,
                )
                return descriptor

            interruption_event = threading.Event()

            def request_interruption() -> None:
                if os.read(interrupt_reader, 1) == b"X":
                    interruption_event.set()

            requester = threading.Thread(target=request_interruption)
            requester.start()
            try:
                original = terminal_module._termios.tcgetattr(0)
                with patch.object(
                    terminal_module,
                    "_OPEN_DESCRIPTOR",
                    open_controlling_terminal,
                ):
                    session = open_local_computer_execution_controlling_terminal()
                    try:
                        session.present_and_confirm_prepared(
                            display_bytes=_DISPLAY,
                            expected_phrase=_EXPECTED_PHRASE,
                            interruption_event=interruption_event,
                        )
                    except ComputerExecutionControllingTerminalInterruptedError:
                        rejected = True
                    else:
                        rejected = False
                requester.join(timeout=_NATIVE_TIMEOUT_SECONDS)
                restored = terminal_module._termios.tcgetattr(0) == original
                result = (
                    b"OK:"
                    + (b"1" if rejected else b"0")
                    + b":"
                    + (b"1" if restored else b"0")
                    + b":"
                    + (b"1" if interruption_event.is_set() else b"0")
                    + b":"
                    + (b"1" if not requester.is_alive() else b"0")
                )
            except BaseException as exception:
                result = b"FAIL:" + type(exception).__name__.encode("ascii", "replace")
            with suppress(BaseException):
                os.close(interrupt_reader)
            with suppress(BaseException):
                os.write(result_writer, result)
            os.close(result_writer)
            os._exit(0)

        os.close(interrupt_reader)
        os.close(result_writer)
        try:
            _read_until(master_descriptor, b"SAFE COMPUTER")
            started = time.monotonic()
            os.write(interrupt_writer, b"X")
            result = _read_pipe(result_reader)
            elapsed = time.monotonic() - started
        finally:
            wait_status = _close_and_reap_native_child(
                pid,
                master_descriptor,
                interrupt_writer,
                result_reader,
            )
        self.assertTrue(os.WIFEXITED(wait_status))
        self.assertEqual(os.WEXITSTATUS(wait_status), 0)
        self.assertEqual(result, b"OK:1:1:1:1")
        self.assertLess(elapsed, 1.0)

    def test_native_fork_invalidates_only_child_copy_of_open_session(self) -> None:
        result_reader, result_writer = os.pipe()
        pid, master_descriptor = os.forkpty()
        if pid == 0:
            os.close(result_reader)

            def open_controlling_terminal(path: str, flags: int) -> int:
                del path, flags
                descriptor = os.dup(0)
                descriptor_flags = terminal_module._fcntl.fcntl(
                    descriptor,
                    terminal_module._fcntl.F_GETFD,
                )
                terminal_module._fcntl.fcntl(
                    descriptor,
                    terminal_module._fcntl.F_SETFD,
                    descriptor_flags | terminal_module._fcntl.FD_CLOEXEC,
                )
                return descriptor

            try:
                original = terminal_module._termios.tcgetattr(0)
                with patch.object(
                    terminal_module,
                    "_OPEN_DESCRIPTOR",
                    open_controlling_terminal,
                ):
                    session = open_local_computer_execution_controlling_terminal()
                    fork_reader, fork_writer = os.pipe()
                    grandchild = os.fork()
                    if grandchild == 0:
                        os.close(fork_reader)
                        try:
                            session.read_hidden_approval_packet()
                        except ComputerExecutionControllingTerminalUnavailableError:
                            outcome = b"CHILD_INVALID"
                        except BaseException:
                            outcome = b"CHILD_WRONG_ERROR"
                        else:
                            outcome = b"CHILD_USED_SESSION"
                        with suppress(BaseException):
                            os.write(fork_writer, outcome)
                        os.close(fork_writer)
                        os._exit(0)
                    os.close(fork_writer)
                    child_outcome = _read_pipe(fork_reader)
                    os.close(fork_reader)
                    waited_pid, child_status = os.waitpid(grandchild, 0)
                    parent_still_owns = (
                        waited_pid == grandchild
                        and os.WIFEXITED(child_status)
                        and os.WEXITSTATUS(child_status) == 0
                        and session._state == "opened"
                    )
                    session.close()
                restored = terminal_module._termios.tcgetattr(0) == original
                result = (
                    child_outcome
                    + b":"
                    + (b"1" if parent_still_owns else b"0")
                    + b":"
                    + (b"1" if restored else b"0")
                )
            except BaseException as exception:
                result = b"FAIL:" + type(exception).__name__.encode("ascii", "replace")
            with suppress(BaseException):
                os.write(result_writer, result)
            os.close(result_writer)
            os._exit(0)

        os.close(result_writer)
        try:
            result = _read_pipe(result_reader)
        finally:
            wait_status = _close_and_reap_native_child(
                pid,
                master_descriptor,
                result_reader,
            )
        self.assertTrue(os.WIFEXITED(wait_status))
        self.assertEqual(os.WEXITSTATUS(wait_status), 0)
        self.assertEqual(result, b"CHILD_INVALID:1:1")

    def test_native_fixed_dev_tty_open_when_host_environment_permits_it(self) -> None:
        result_reader, result_writer = os.pipe()
        pid, master_descriptor = os.forkpty()
        if pid == 0:
            os.close(result_reader)
            try:
                preflight = os.open(
                    terminal_module._CONTROLLING_TERMINAL_PATH,
                    terminal_module._OPEN_FLAGS,
                )
            except OSError as exception:
                result = f"SKIP:{exception.errno}".encode("ascii")
            else:
                os.close(preflight)
                try:
                    session = open_local_computer_execution_controlling_terminal()
                    session.close()
                except BaseException as exception:
                    result = b"FAIL:" + type(exception).__name__.encode(
                        "ascii",
                        "replace",
                    )
                else:
                    result = b"OK"
            with suppress(BaseException):
                os.write(result_writer, result)
            os.close(result_writer)
            os._exit(0)

        os.close(result_writer)
        try:
            result = _read_pipe(result_reader)
        finally:
            wait_status = _close_and_reap_native_child(
                pid,
                master_descriptor,
                result_reader,
            )
        self.assertTrue(os.WIFEXITED(wait_status))
        self.assertEqual(os.WEXITSTATUS(wait_status), 0)
        if result.startswith(b"SKIP:"):
            self.skipTest("/dev/tty open is restricted by the test host")
        self.assertEqual(result, b"OK")


if __name__ == "__main__":
    unittest.main()
