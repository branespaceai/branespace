from __future__ import annotations

import copy
import os
import pickle
import select
import stat
import threading
import time
import unittest
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from branespace.app.runtime import computer_execution_terminal as terminal_module
from branespace.app.runtime.computer_execution_terminal import (
    ComputerExecutionControllingTerminalInputError,
    ComputerExecutionControllingTerminalSession,
    ComputerExecutionControllingTerminalUnavailableError,
    open_local_computer_execution_controlling_terminal,
)

_NATIVE_TIMEOUT_SECONDS = 5.0
_PACKET = b'{"schema_id":"computer.execute.challenge_packet.direct_supervised.v1"}'
_DISPLAY = b"SAFE COMPUTER EXECUTION DISPLAY\n"
_EXPECTED_PHRASE = b"execute c2445d3a30cca3f9"
_SECRET_EXCEPTION_MARKER = "terminal-secret-exception-marker"


class _InjectedBaseException(BaseException):
    pass


class _InsertThenInterruptSessionRegistry(dict[int, Any]):
    def __setitem__(self, key: int, value: Any) -> None:
        super().__setitem__(key, value)
        raise _InjectedBaseException(_SECRET_EXCEPTION_MARKER)


def _copy_attributes(attributes: list[Any]) -> list[Any]:
    copied = list(attributes)
    copied[6] = list(attributes[6])
    return copied


def _initial_attributes() -> list[Any]:
    control_character_count = (
        max(
            terminal_module._MINIMUM_INPUT_INDEX,
            terminal_module._INPUT_TIMEOUT_INDEX,
        )
        + 1
    )
    control_characters = [b"\x00"] * control_character_count
    control_characters[terminal_module._MINIMUM_INPUT_INDEX] = b"\x01"
    control_characters[terminal_module._INPUT_TIMEOUT_INDEX] = b"\x00"
    local_mode = (
        terminal_module._ECHO_FLAG
        | terminal_module._CANONICAL_INPUT_FLAG
        | sum(terminal_module._OPTIONAL_ECHO_FLAGS)
    )
    return [0, 0, 0, local_mode, 0, 0, control_characters]


@dataclass
class _FakeTerminal:
    attributes: list[Any]
    close_calls: list[int]
    flush_calls: list[tuple[int, int]]
    open_calls: list[tuple[str, int]]
    queued_counts: list[int]
    read_chunks: list[bytes]
    writes: list[bytes]

    def open_descriptor(self, path: str, flags: int) -> int:
        self.open_calls.append((path, flags))
        return 9

    def close_descriptor(self, descriptor: int) -> None:
        self.close_calls.append(descriptor)

    def read_descriptor(self, descriptor: int, maximum_bytes: int) -> bytes:
        del descriptor
        if not self.read_chunks:
            return b""
        chunk = self.read_chunks.pop(0)
        if len(chunk) <= maximum_bytes:
            return chunk
        self.read_chunks.insert(0, chunk[maximum_bytes:])
        return chunk[:maximum_bytes]

    def write_descriptor(self, descriptor: int, content: bytes) -> int:
        del descriptor
        self.writes.append(content)
        return len(content)

    def ioctl(
        self,
        descriptor: int,
        command: int,
        queued: Any,
        mutate: bool,
    ) -> int:
        del descriptor, command, mutate
        queued[0] = self.queued_counts.pop(0) if self.queued_counts else 0
        return 0

    def get_attributes(self, descriptor: int) -> list[Any]:
        del descriptor
        return _copy_attributes(self.attributes)

    def set_attributes(
        self,
        descriptor: int,
        when: int,
        attributes: list[Any],
    ) -> None:
        del descriptor, when
        self.attributes = _copy_attributes(attributes)

    def flush(self, descriptor: int, queue: int) -> None:
        self.flush_calls.append((descriptor, queue))


@contextmanager
def _fake_terminal(
    *,
    reads: list[bytes] | None = None,
    queued_counts: list[int] | None = None,
):
    fake = _FakeTerminal(
        attributes=_initial_attributes(),
        close_calls=[],
        flush_calls=[],
        open_calls=[],
        queued_counts=list(queued_counts or []),
        read_chunks=list(reads or []),
        writes=[],
    )
    terminal_stat = SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=41)
    with ExitStack() as stack:
        stack.enter_context(patch.object(terminal_module, "_POSIX_TERMINAL_AVAILABLE", True))
        stack.enter_context(patch.object(terminal_module, "_OPEN_DESCRIPTOR", fake.open_descriptor))
        stack.enter_context(
            patch.object(terminal_module, "_CLOSE_DESCRIPTOR", fake.close_descriptor)
        )
        stack.enter_context(patch.object(terminal_module, "_READ_DESCRIPTOR", fake.read_descriptor))
        stack.enter_context(
            patch.object(terminal_module, "_WRITE_DESCRIPTOR", fake.write_descriptor)
        )
        stack.enter_context(
            patch.object(
                terminal_module,
                "_FSTAT_DESCRIPTOR",
                lambda descriptor: terminal_stat,
            )
        )
        stack.enter_context(
            patch.object(terminal_module, "_IS_A_TERMINAL", lambda descriptor: True)
        )
        stack.enter_context(patch.object(terminal_module, "_GET_PROCESS_GROUP", lambda: 97))
        stack.enter_context(
            patch.object(
                terminal_module,
                "_GET_FOREGROUND_PROCESS_GROUP",
                lambda descriptor: 97,
            )
        )
        stack.enter_context(
            patch.object(
                terminal_module,
                "_GET_DESCRIPTOR_FLAGS",
                lambda descriptor, command: terminal_module._CLOSE_ON_EXEC_FLAG,
            )
        )
        stack.enter_context(patch.object(terminal_module, "_IO_CONTROL", fake.ioctl))
        stack.enter_context(
            patch.object(
                terminal_module,
                "_TERMINAL_GET_ATTRIBUTES",
                fake.get_attributes,
            )
        )
        stack.enter_context(
            patch.object(
                terminal_module,
                "_TERMINAL_SET_ATTRIBUTES",
                fake.set_attributes,
            )
        )
        stack.enter_context(
            patch.object(
                terminal_module,
                "_TERMINAL_DRAIN",
                lambda descriptor: None,
            )
        )
        stack.enter_context(
            patch.object(
                terminal_module,
                "_TERMINAL_FLUSH",
                fake.flush,
            )
        )
        yield fake


def _assert_fixed_error(
    test_case: unittest.TestCase,
    exception: BaseException,
    expected_type: type[BaseException],
) -> None:
    test_case.assertIsInstance(exception, expected_type)
    test_case.assertNotIn(_SECRET_EXCEPTION_MARKER, repr(exception))
    test_case.assertIsNone(exception.__cause__)
    test_case.assertIsNone(exception.__context__)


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


@unittest.skipUnless(
    os.name == "posix"
    and hasattr(os, "forkpty")
    and terminal_module._fcntl is not None
    and terminal_module._termios is not None,
    "native POSIX PTY support is required",
)
class ComputerExecutionControllingTerminalNativeTests(unittest.TestCase):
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


class ComputerExecutionControllingTerminalTests(unittest.TestCase):
    def test_open_uses_only_fixed_dev_tty_and_required_flags(self) -> None:
        with _fake_terminal() as fake:
            session = open_local_computer_execution_controlling_terminal()
            session.close()

        self.assertEqual(
            fake.open_calls,
            [
                (
                    terminal_module._CONTROLLING_TERMINAL_PATH,
                    os.O_RDWR | os.O_CLOEXEC | os.O_NOCTTY,
                )
            ],
        )
        self.assertEqual(fake.close_calls, [9])

    def test_fixed_dev_tty_alias_identity_may_differ_from_standard_pty(self) -> None:
        with (
            _fake_terminal(reads=[_PACKET + b"\n", _EXPECTED_PHRASE + b"\n"]) as fake,
            patch.object(
                terminal_module,
                "_FSTAT_DESCRIPTOR",
                lambda descriptor: SimpleNamespace(
                    st_mode=stat.S_IFCHR,
                    st_rdev=99 if descriptor == 9 else 41,
                ),
            ),
        ):
            session = open_local_computer_execution_controlling_terminal()
            self.assertEqual(session.read_hidden_approval_packet(), _PACKET)
            self.assertTrue(
                session.present_and_confirm(
                    display_bytes=_DISPLAY,
                    expected_phrase=_EXPECTED_PHRASE,
                )
            )
        self.assertEqual(fake.close_calls, [9])

    def test_only_one_process_local_terminal_session_may_be_open(self) -> None:
        with _fake_terminal() as fake:
            descriptors = iter((9, 10))

            def open_distinct_descriptor(path: str, flags: int) -> int:
                del path, flags
                return next(descriptors)

            with patch.object(
                terminal_module,
                "_OPEN_DESCRIPTOR",
                open_distinct_descriptor,
            ):
                first = open_local_computer_execution_controlling_terminal()
                with self.assertRaises(ComputerExecutionControllingTerminalUnavailableError):
                    open_local_computer_execution_controlling_terminal()
                first.close()
        self.assertEqual(fake.close_calls, [9])

    def test_session_is_redacted_immutable_noncopyable_and_nonserializable(self) -> None:
        with _fake_terminal() as fake:
            session = open_local_computer_execution_controlling_terminal()
            self.assertEqual(
                repr(session),
                "<Computer execution controlling-terminal session redacted>",
            )
            with self.assertRaises(AttributeError):
                session._state = "forged"
            with self.assertRaises(TypeError):
                copy.copy(session)
            with self.assertRaises(TypeError):
                copy.deepcopy(session)
            with self.assertRaises(TypeError):
                pickle.dumps(session)
            session.close()
        self.assertEqual(fake.close_calls, [9])

    def test_hidden_packet_and_exact_phrase_success_are_one_shot(self) -> None:
        original = _initial_attributes()
        with _fake_terminal(
            reads=[_PACKET[:7], _PACKET[7:] + b"\n", _EXPECTED_PHRASE + b"\n"]
        ) as fake:
            session = open_local_computer_execution_controlling_terminal()
            self.assertEqual(session.read_hidden_approval_packet(), _PACKET)
            self.assertEqual(
                fake.attributes[3]
                & (terminal_module._ECHO_FLAG | terminal_module._CANONICAL_INPUT_FLAG),
                0,
            )
            self.assertTrue(
                session.present_and_confirm(
                    display_bytes=_DISPLAY,
                    expected_phrase=_EXPECTED_PHRASE,
                )
            )
            self.assertEqual(fake.attributes, original)
            self.assertEqual(fake.writes, [_DISPLAY])
            with self.assertRaises(ComputerExecutionControllingTerminalUnavailableError):
                session.read_hidden_approval_packet()
        self.assertEqual(fake.close_calls, [9])

    def test_complete_bounded_wrong_phrase_returns_only_false(self) -> None:
        with _fake_terminal(reads=[_PACKET + b"\n", b"execute wrong\n"]) as fake:
            session = open_local_computer_execution_controlling_terminal()
            session.read_hidden_approval_packet()
            self.assertFalse(
                session.present_and_confirm(
                    display_bytes=_DISPLAY,
                    expected_phrase=_EXPECTED_PHRASE,
                )
            )
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertEqual(fake.close_calls, [9])

    def test_prepared_confirmation_reads_visible_phrase_from_opened_state(self) -> None:
        with _fake_terminal(reads=[_EXPECTED_PHRASE + b"\n"]) as fake:
            session = open_local_computer_execution_controlling_terminal()
            self.assertTrue(
                session.present_and_confirm_prepared(
                    display_bytes=_DISPLAY,
                    expected_phrase=_EXPECTED_PHRASE,
                )
            )

        self.assertEqual(fake.writes, [_DISPLAY])
        self.assertEqual(fake.read_chunks, [])
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertEqual(fake.close_calls, [9])

    def test_exact_selection_returns_only_matching_index_and_closes(self) -> None:
        accepted = (
            b"select 00000000-0000-4000-8000-000000000001",
            b"select 00000000-0000-4000-8000-000000000002",
        )
        with _fake_terminal(reads=[accepted[1] + b"\n"]) as fake:
            session = open_local_computer_execution_controlling_terminal()
            selected = session.present_and_select_exact(
                display_bytes=_DISPLAY,
                accepted_phrases=accepted,
            )

        self.assertEqual(selected, 1)
        self.assertEqual(fake.writes, [_DISPLAY])
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertEqual(fake.close_calls, [9])

    def test_exact_selection_refuses_wrong_duplicate_or_non_ascii_phrases(self) -> None:
        cases = (
            (
                [b"select wrong\n"],
                (
                    b"select 00000000-0000-4000-8000-000000000001",
                    b"select 00000000-0000-4000-8000-000000000002",
                ),
            ),
            (
                [],
                (
                    b"select 00000000-0000-4000-8000-000000000001",
                    b"select 00000000-0000-4000-8000-000000000001",
                ),
            ),
            ([], (b"select \xff",)),
        )
        for reads, accepted in cases:
            with self.subTest(accepted=accepted), _fake_terminal(reads=reads) as fake:
                session = open_local_computer_execution_controlling_terminal()
                with self.assertRaises(ComputerExecutionControllingTerminalInputError):
                    session.present_and_select_exact(
                        display_bytes=_DISPLAY,
                        accepted_phrases=accepted,
                    )

            self.assertEqual(fake.attributes, _initial_attributes())
            self.assertEqual(fake.close_calls, [9])

    def test_packet_accepts_exact_content_ceiling_plus_lf(self) -> None:
        packet = b"x" * terminal_module._MAX_APPROVAL_PACKET_CONTENT_BYTES
        with _fake_terminal(reads=[packet, b"\n"]) as fake:
            session = open_local_computer_execution_controlling_terminal()
            self.assertEqual(session.read_hidden_approval_packet(), packet)
            session.close()
        self.assertEqual(fake.attributes, _initial_attributes())

    def test_packet_rejects_over_limit_missing_lf_eof_and_same_read_suffix(self) -> None:
        cases = (
            [b"x" * (terminal_module._MAX_APPROVAL_PACKET_CONTENT_BYTES + 1)],
            [b"unterminated", b""],
            [b""],
            [_PACKET + b"\ntrailing"],
        )
        for reads in cases:
            with self.subTest(reads=[len(value) for value in reads]):
                with _fake_terminal(reads=list(reads)) as fake:
                    session = open_local_computer_execution_controlling_terminal()
                    with self.assertRaises(
                        ComputerExecutionControllingTerminalInputError
                    ) as caught:
                        session.read_hidden_approval_packet()
                    _assert_fixed_error(
                        self,
                        caught.exception,
                        ComputerExecutionControllingTerminalInputError,
                    )
                self.assertEqual(fake.attributes, _initial_attributes())
                self.assertEqual(fake.close_calls, [9])

    def test_packet_rejects_queued_suffix_before_presentation(self) -> None:
        with _fake_terminal(
            reads=[_PACKET + b"\n"],
            queued_counts=[0, 1],
        ) as fake:
            session = open_local_computer_execution_controlling_terminal()
            with self.assertRaises(ComputerExecutionControllingTerminalInputError):
                session.read_hidden_approval_packet()
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertEqual(fake.close_calls, [9])

    def test_packet_queued_before_hidden_mode_is_rejected_and_purged(self) -> None:
        with _fake_terminal(
            reads=[_PACKET + b"\n"],
            queued_counts=[1],
        ) as fake:
            session = open_local_computer_execution_controlling_terminal()
            with self.assertRaises(ComputerExecutionControllingTerminalInputError):
                session.read_hidden_approval_packet()
        self.assertEqual(fake.read_chunks, [_PACKET + b"\n"])
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertEqual(fake.flush_calls, [(9, terminal_module._FLUSH_INPUT)])
        self.assertEqual(fake.close_calls, [9])

    def test_present_rejects_any_prebuffer_before_restoring_or_rendering(self) -> None:
        with _fake_terminal(
            reads=[_PACKET + b"\n"],
            queued_counts=[0, 0, 1],
        ) as fake:
            session = open_local_computer_execution_controlling_terminal()
            session.read_hidden_approval_packet()
            with self.assertRaises(ComputerExecutionControllingTerminalInputError):
                session.present_and_confirm(
                    display_bytes=_DISPLAY,
                    expected_phrase=_EXPECTED_PHRASE,
                )
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertEqual(fake.writes, [])

    def test_present_reverifies_device_and_foreground_before_rendering(self) -> None:
        for drift in ("device", "foreground"):
            with self.subTest(drift=drift):
                with _fake_terminal(reads=[_PACKET + b"\n"]) as fake:
                    session = open_local_computer_execution_controlling_terminal()
                    session.read_hidden_approval_packet()
                    if drift == "device":
                        drift_patch = patch.object(
                            terminal_module,
                            "_FSTAT_DESCRIPTOR",
                            lambda descriptor: SimpleNamespace(
                                st_mode=stat.S_IFCHR,
                                st_rdev=42 if descriptor == 9 else 41,
                            ),
                        )
                    else:
                        drift_patch = patch.object(
                            terminal_module,
                            "_GET_FOREGROUND_PROCESS_GROUP",
                            lambda descriptor: 98 if descriptor == 9 else 97,
                        )
                    with (
                        drift_patch,
                        self.assertRaises(ComputerExecutionControllingTerminalUnavailableError),
                    ):
                        session.present_and_confirm(
                            display_bytes=_DISPLAY,
                            expected_phrase=_EXPECTED_PHRASE,
                        )
                self.assertEqual(fake.attributes, _initial_attributes())
                self.assertEqual(fake.writes, [])
                self.assertEqual(fake.close_calls, [9])

    def test_phrase_rejects_incomplete_overlong_and_trailing_lines(self) -> None:
        phrase_cases = (
            [b""],
            [b"x" * 81 + b"\n"],
            [_EXPECTED_PHRASE + b"\ntrailing"],
        )
        for phrase_reads in phrase_cases:
            with self.subTest(phrase_reads=[len(value) for value in phrase_reads]):
                with _fake_terminal(reads=[_PACKET + b"\n", *phrase_reads]) as fake:
                    session = open_local_computer_execution_controlling_terminal()
                    session.read_hidden_approval_packet()
                    with self.assertRaises(ComputerExecutionControllingTerminalInputError):
                        session.present_and_confirm(
                            display_bytes=_DISPLAY,
                            expected_phrase=_EXPECTED_PHRASE,
                        )
                self.assertEqual(fake.attributes, _initial_attributes())
                self.assertEqual(fake.close_calls, [9])

    def test_complete_phrase_at_post_drain_gate_is_rejected_and_purged(self) -> None:
        with _fake_terminal(
            reads=[_PACKET + b"\n", _EXPECTED_PHRASE + b"\n"],
            queued_counts=[0, 0, 0, 0, 1],
        ) as fake:
            session = open_local_computer_execution_controlling_terminal()
            session.read_hidden_approval_packet()
            with self.assertRaises(ComputerExecutionControllingTerminalInputError):
                session.present_and_confirm(
                    display_bytes=_DISPLAY,
                    expected_phrase=_EXPECTED_PHRASE,
                )
        self.assertEqual(fake.read_chunks, [_EXPECTED_PHRASE + b"\n"])
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertGreaterEqual(len(fake.flush_calls), 2)

    def test_rejected_phrase_suffix_is_flushed_before_session_closes(self) -> None:
        with _fake_terminal(
            reads=[_PACKET + b"\n", _EXPECTED_PHRASE + b"\n"],
            queued_counts=[0, 0, 0, 0, 0, 1],
        ) as fake:
            session = open_local_computer_execution_controlling_terminal()
            session.read_hidden_approval_packet()
            with self.assertRaises(ComputerExecutionControllingTerminalInputError):
                session.present_and_confirm(
                    display_bytes=_DISPLAY,
                    expected_phrase=_EXPECTED_PHRASE,
                )
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertGreaterEqual(len(fake.flush_calls), 2)

    def test_distinct_thread_object_cannot_reuse_creator_integer_ident(self) -> None:
        with _fake_terminal() as fake:
            session = open_local_computer_execution_controlling_terminal()
            creator_thread = session._creator_thread
            impostor_thread = threading.Thread()
            impostor_thread._ident = creator_thread.ident
            self.assertEqual(impostor_thread.ident, creator_thread.ident)
            self.assertIsNot(impostor_thread, creator_thread)
            with (
                patch.object(
                    terminal_module,
                    "_CURRENT_THREAD",
                    lambda: impostor_thread,
                ),
                self.assertRaises(ComputerExecutionControllingTerminalUnavailableError),
            ):
                session.read_hidden_approval_packet()
        self.assertEqual(fake.close_calls, [9])

    def test_fork_snapshot_waits_through_open_publication_and_close_unregister(
        self,
    ) -> None:
        with _fake_terminal() as fake:
            open_entered = threading.Event()
            permit_open = threading.Event()
            open_result: list[ComputerExecutionControllingTerminalSession] = []

            def blocking_open(path: str, flags: int) -> int:
                open_entered.set()
                if not permit_open.wait(_NATIVE_TIMEOUT_SECONDS):
                    raise AssertionError("open transition was not released")
                return fake.open_descriptor(path, flags)

            def open_session() -> None:
                open_result.append(open_local_computer_execution_controlling_terminal())

            with patch.object(terminal_module, "_OPEN_DESCRIPTOR", blocking_open):
                opening_thread = threading.Thread(target=open_session)
                opening_thread.start()
                self.assertTrue(open_entered.wait(_NATIVE_TIMEOUT_SECONDS))
                fork_snapshot_done = threading.Event()
                fork_thread = threading.Thread(
                    target=lambda: (
                        terminal_module._before_process_fork(),
                        fork_snapshot_done.set(),
                    )
                )
                fork_thread.start()
                self.assertFalse(fork_snapshot_done.wait(0.02))
                permit_open.set()
                opening_thread.join(_NATIVE_TIMEOUT_SECONDS)
                self.assertFalse(opening_thread.is_alive())
                self.assertTrue(fork_snapshot_done.wait(_NATIVE_TIMEOUT_SECONDS))
                terminal_module._after_process_fork_in_parent()
                fork_thread.join(_NATIVE_TIMEOUT_SECONDS)
                self.assertFalse(fork_thread.is_alive())

            session = open_result[0]
            close_entered = threading.Event()
            permit_close = threading.Event()

            def blocking_close(descriptor: int) -> None:
                close_entered.set()
                if not permit_close.wait(_NATIVE_TIMEOUT_SECONDS):
                    raise AssertionError("close transition was not released")
                fake.close_descriptor(descriptor)

            with patch.object(terminal_module, "_CLOSE_DESCRIPTOR", blocking_close):
                closing_thread = threading.Thread(target=session.close)
                closing_thread.start()
                self.assertTrue(close_entered.wait(_NATIVE_TIMEOUT_SECONDS))
                fork_snapshot_done.clear()
                fork_thread = threading.Thread(
                    target=lambda: (
                        terminal_module._before_process_fork(),
                        fork_snapshot_done.set(),
                    )
                )
                fork_thread.start()
                self.assertFalse(fork_snapshot_done.wait(0.02))
                permit_close.set()
                closing_thread.join(_NATIVE_TIMEOUT_SECONDS)
                self.assertFalse(closing_thread.is_alive())
                self.assertTrue(fork_snapshot_done.wait(_NATIVE_TIMEOUT_SECONDS))
                self.assertEqual(terminal_module._FORK_SESSION_SNAPSHOT, ())
                terminal_module._after_process_fork_in_parent()
                fork_thread.join(_NATIVE_TIMEOUT_SECONDS)
                self.assertFalse(fork_thread.is_alive())
        self.assertEqual(fake.close_calls, [9])

    def test_unsafe_display_or_expected_phrase_restores_before_any_write(self) -> None:
        invalid_values = (
            (b"unsafe\x1b[2J", _EXPECTED_PHRASE),
            (_DISPLAY, b"execute\nforged"),
            (_DISPLAY, b"x" * 81),
        )
        for display, expected in invalid_values:
            with self.subTest(display=display, expected_length=len(expected)):
                with _fake_terminal(reads=[_PACKET + b"\n"]) as fake:
                    session = open_local_computer_execution_controlling_terminal()
                    session.read_hidden_approval_packet()
                    with self.assertRaises(ComputerExecutionControllingTerminalInputError):
                        session.present_and_confirm(
                            display_bytes=display,
                            expected_phrase=expected,
                        )
                self.assertEqual(fake.attributes, _initial_attributes())
                self.assertEqual(fake.writes, [])

    def test_injected_read_base_exception_restores_closes_and_never_echoes_it(self) -> None:
        with _fake_terminal() as fake:
            session = open_local_computer_execution_controlling_terminal()
            with (
                patch.object(
                    terminal_module,
                    "_READ_DESCRIPTOR",
                    side_effect=_InjectedBaseException(_SECRET_EXCEPTION_MARKER),
                ),
                self.assertRaises(ComputerExecutionControllingTerminalUnavailableError) as caught,
            ):
                session.read_hidden_approval_packet()
            _assert_fixed_error(
                self,
                caught.exception,
                ComputerExecutionControllingTerminalUnavailableError,
            )
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertEqual(fake.close_calls, [9])

    def test_injected_restore_base_exception_is_retried_before_close(self) -> None:
        with _fake_terminal(reads=[_PACKET + b"\n"]) as fake:
            session = open_local_computer_execution_controlling_terminal()
            session.read_hidden_approval_packet()
            real_set_attributes = fake.set_attributes
            interrupted = False

            def set_then_interrupt(
                descriptor: int,
                when: int,
                attributes: list[Any],
            ) -> None:
                nonlocal interrupted
                real_set_attributes(descriptor, when, attributes)
                if attributes == _initial_attributes() and not interrupted:
                    interrupted = True
                    raise _InjectedBaseException(_SECRET_EXCEPTION_MARKER)

            with (
                patch.object(
                    terminal_module,
                    "_TERMINAL_SET_ATTRIBUTES",
                    set_then_interrupt,
                ),
                self.assertRaises(ComputerExecutionControllingTerminalUnavailableError) as caught,
            ):
                session.present_and_confirm(
                    display_bytes=_DISPLAY,
                    expected_phrase=_EXPECTED_PHRASE,
                )
            _assert_fixed_error(
                self,
                caught.exception,
                ComputerExecutionControllingTerminalUnavailableError,
            )
        self.assertTrue(interrupted)
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertEqual(fake.close_calls, [9])
        self.assertEqual(fake.writes, [])

    def test_injected_write_base_exception_happens_only_after_exact_restore(self) -> None:
        with _fake_terminal(reads=[_PACKET + b"\n"]) as fake:
            session = open_local_computer_execution_controlling_terminal()
            session.read_hidden_approval_packet()

            def fail_write(descriptor: int, content: bytes) -> int:
                del descriptor, content
                self.assertEqual(fake.attributes, _initial_attributes())
                raise _InjectedBaseException(_SECRET_EXCEPTION_MARKER)

            with (
                patch.object(terminal_module, "_WRITE_DESCRIPTOR", fail_write),
                self.assertRaises(ComputerExecutionControllingTerminalUnavailableError) as caught,
            ):
                session.present_and_confirm(
                    display_bytes=_DISPLAY,
                    expected_phrase=_EXPECTED_PHRASE,
                )
            _assert_fixed_error(
                self,
                caught.exception,
                ComputerExecutionControllingTerminalUnavailableError,
            )
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertEqual(fake.close_calls, [9])

    def test_cross_thread_use_fails_closed_and_restores_session(self) -> None:
        with _fake_terminal() as fake:
            session = open_local_computer_execution_controlling_terminal()
            outcomes: list[BaseException] = []

            def use_from_foreign_thread() -> None:
                try:
                    session.read_hidden_approval_packet()
                except BaseException as exception:
                    outcomes.append(exception)

            thread = threading.Thread(target=use_from_foreign_thread)
            thread.start()
            thread.join(_NATIVE_TIMEOUT_SECONDS)
            self.assertFalse(thread.is_alive())
            self.assertEqual(len(outcomes), 1)
            self.assertIsInstance(
                outcomes[0],
                ComputerExecutionControllingTerminalUnavailableError,
            )
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertEqual(fake.close_calls, [9])

    def test_context_exit_restores_hidden_terminal_after_caller_base_exception(
        self,
    ) -> None:
        with (
            _fake_terminal(reads=[_PACKET + b"\n"]) as fake,
            self.assertRaises(_InjectedBaseException),
            open_local_computer_execution_controlling_terminal() as session,
        ):
            session.read_hidden_approval_packet()
            raise _InjectedBaseException(_SECRET_EXCEPTION_MARKER)
        self.assertEqual(fake.attributes, _initial_attributes())
        self.assertEqual(fake.close_calls, [9])

    def test_redirect_device_drift_foreground_and_missing_cloexec_fail_closed(self) -> None:
        with _fake_terminal() as fake:
            failure_patches = (
                patch.object(
                    terminal_module,
                    "_IS_A_TERMINAL",
                    lambda descriptor: descriptor != 1,
                ),
                patch.object(
                    terminal_module,
                    "_FSTAT_DESCRIPTOR",
                    lambda descriptor: SimpleNamespace(
                        st_mode=stat.S_IFCHR,
                        st_rdev=41 if descriptor != 1 else 42,
                    ),
                ),
                patch.object(
                    terminal_module,
                    "_GET_FOREGROUND_PROCESS_GROUP",
                    lambda descriptor: 98 if descriptor == 1 else 97,
                ),
                patch.object(
                    terminal_module,
                    "_GET_DESCRIPTOR_FLAGS",
                    lambda descriptor, command: 0,
                ),
            )
            for failure_patch in failure_patches:
                with (
                    self.subTest(failure_patch=failure_patch),
                    failure_patch,
                    self.assertRaises(ComputerExecutionControllingTerminalUnavailableError),
                ):
                    open_local_computer_execution_controlling_terminal()
        self.assertEqual(len(fake.open_calls), 1)
        self.assertEqual(fake.close_calls, [9])

    def test_unsupported_platform_and_open_base_exception_are_fixed(self) -> None:
        with (
            patch.object(
                terminal_module,
                "_POSIX_TERMINAL_AVAILABLE",
                False,
            ),
            self.assertRaises(ComputerExecutionControllingTerminalUnavailableError) as unsupported,
        ):
            open_local_computer_execution_controlling_terminal()
        _assert_fixed_error(
            self,
            unsupported.exception,
            ComputerExecutionControllingTerminalUnavailableError,
        )

        with (
            _fake_terminal(),
            patch.object(
                terminal_module,
                "_OPEN_DESCRIPTOR",
                side_effect=_InjectedBaseException(_SECRET_EXCEPTION_MARKER),
            ),
            self.assertRaises(ComputerExecutionControllingTerminalUnavailableError) as interrupted,
        ):
            open_local_computer_execution_controlling_terminal()
        _assert_fixed_error(
            self,
            interrupted.exception,
            ComputerExecutionControllingTerminalUnavailableError,
        )

    def test_interrupted_session_publication_closes_and_unregisters(self) -> None:
        interrupted_registry = _InsertThenInterruptSessionRegistry()
        with (
            _fake_terminal() as fake,
            patch.object(
                terminal_module,
                "_OPEN_SESSIONS",
                interrupted_registry,
            ),
            self.assertRaises(ComputerExecutionControllingTerminalUnavailableError) as interrupted,
        ):
            open_local_computer_execution_controlling_terminal()
        _assert_fixed_error(
            self,
            interrupted.exception,
            ComputerExecutionControllingTerminalUnavailableError,
        )
        self.assertEqual(interrupted_registry, {})
        self.assertEqual(fake.close_calls, [9])

    def test_direct_session_construction_is_forbidden(self) -> None:
        with self.assertRaises(TypeError):
            ComputerExecutionControllingTerminalSession()


if __name__ == "__main__":
    unittest.main()
