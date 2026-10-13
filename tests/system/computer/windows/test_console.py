"""State and fault checks for the Windows trusted terminal adapter."""

import ctypes as c
import threading
import unittest
from collections import deque
from unittest.mock import patch

from branespace.app.runtime.computer import execution_terminal as shared
from branespace.app.runtime.computer_windows import console
from branespace.app.runtime.computer_windows.console_api import InputRecord, KeyEvent


def key(character):
    record = InputRecord()
    record.kind = 1
    record.event.key.down = 1
    record.event.key.repeat = 1
    record.event.key.character = ord(character)
    return record


class _Console:
    def __init__(self):
        self.input_mode = 7
        self.queue = deque()
        self.next_line = "execute fixture\r"
        self.output = []
        self.closed = []
        self.fail_restore = False
        self.changed = False
        self.redirected = False
        self.on_display = None

    def identity(self):
        if self.redirected:
            raise OSError("redirected")
        return (2 if self.changed else 1), (10, 11, 12)

    def open(self, name):
        return 20 if name == "CONIN$" else 21

    def mode(self, handle):
        return self.input_mode if handle == 20 else 3

    def set_mode(self, handle, value):
        if self.fail_restore and value == 7:
            raise OSError("restoration unavailable")
        self.input_mode = value

    def queued_count(self, _):
        return len(self.queue)

    def records(self, _, count, *, peek=False):
        if peek:
            return tuple(self.queue)[:count]
        return tuple(self.queue.popleft() for _ in range(min(count, len(self.queue))))

    def wait(self, _):
        if not self.queue and self.next_line is not None:
            self.queue.extend(key(char) for char in self.next_line)
            self.next_line = None
        return bool(self.queue)

    def write(self, _, value):
        self.output.append(value)
        if self.on_display is not None and value.startswith("WARNING"):
            self.on_display()

    def flush(self, _):
        self.queue.clear()

    def close(self, handle):
        self.closed.append(handle)


class WindowsConsoleProtocolTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNone(console._ACTIVE)
        self.api = _Console()
        self.enterContext(patch.object(console, "WindowsConsoleApi", return_value=self.api))
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.api.fail_restore = False
        if console._ACTIVE is not None:
            console._ACTIVE.close()

    def confirm(self, session):
        return session.present_and_confirm_prepared(
            display_bytes=b"WARNING: fixture\n",
            expected_phrase=b"execute fixture",
        )

    def test_native_structures_use_fixed_width_fields(self):
        self.assertEqual(c.sizeof(KeyEvent), 16)
        self.assertEqual(c.sizeof(InputRecord), 20)
        self.assertEqual(InputRecord.event.offset, 4)

    def test_exact_new_phrase_and_settings_restore_before_success(self):
        with console.open_windows_controlling_console() as session:
            self.assertTrue(self.confirm(session))
        self.assertEqual(self.api.input_mode, 7)
        self.assertEqual(self.api.closed, [21, 20])
        self.assertIsNone(console._ACTIVE)

    def test_wrong_phrase_is_false_without_normalization(self):
        self.api.next_line = " execute fixture\r"
        with console.open_windows_controlling_console() as session:
            self.assertFalse(self.confirm(session))

    def test_queued_content_before_display_cannot_approve(self):
        with console.open_windows_controlling_console() as session:
            self.api.queue.extend(key(char) for char in "execute fixture\r")
            with self.assertRaises(shared.ComputerExecutionControllingTerminalInputError):
                self.confirm(session)
        self.assertEqual(self.api.output, [])

    def test_input_arriving_during_display_is_rejected(self):
        self.api.on_display = lambda: self.api.queue.append(key("e"))
        with (
            console.open_windows_controlling_console() as session,
            self.assertRaises(shared.ComputerExecutionControllingTerminalInputError),
        ):
            self.confirm(session)

    def test_extra_line_and_overflow_are_rejected(self):
        for value in ("execute fixture\rextra\r", "x" * 81 + "\r"):
            self.api.next_line = value
            with (
                console.open_windows_controlling_console() as session,
                self.assertRaises(shared.ComputerExecutionControllingTerminalInputError),
            ):
                self.confirm(session)

    def test_hidden_packet_never_echoes_and_cannot_include_confirmation(self):
        self.api.next_line = '{"packet":"private"}\r'
        with console.open_windows_controlling_console() as session:
            self.assertEqual(session.read_hidden_approval_packet(), b'{"packet":"private"}')
            self.assertEqual(self.api.output, [])
            self.api.next_line = "execute fixture\r"
            self.assertTrue(
                session.present_and_confirm(
                    display_bytes=b"WARNING: fixture\n",
                    expected_phrase=b"execute fixture",
                )
            )
        self.assertNotIn("private", "".join(self.api.output))

    def test_interruption_restores_and_never_approves(self):
        event = threading.Event()
        event.set()
        with (
            console.open_windows_controlling_console() as session,
            self.assertRaises(shared.ComputerExecutionControllingTerminalInterruptedError),
        ):
            session.present_and_confirm_prepared(
                display_bytes=b"WARNING: fixture\n",
                expected_phrase=b"execute fixture",
                interruption_event=event,
            )
        self.assertEqual(self.api.input_mode, 7)

    def test_redirected_or_changed_console_is_refused(self):
        self.api.redirected = True
        with self.assertRaises(shared.ComputerExecutionControllingTerminalUnavailableError):
            console.open_windows_controlling_console()
        self.api.redirected = False
        with console.open_windows_controlling_console() as session:
            self.api.changed = True
            with self.assertRaises(shared.ComputerExecutionControllingTerminalUnavailableError):
                self.confirm(session)

    def test_uncertain_restore_blocks_new_session_until_exact_cleanup(self):
        session = console.open_windows_controlling_console()
        self.api.on_display = lambda: setattr(self.api, "fail_restore", True)
        with self.assertRaises(shared.ComputerExecutionControllingTerminalUnavailableError):
            self.confirm(session)
        self.assertIs(console._ACTIVE, session)
        with self.assertRaises(shared.ComputerExecutionControllingTerminalUnavailableError):
            console.open_windows_controlling_console()
        self.api.fail_restore = False
        session.close()
        self.assertIsNone(console._ACTIVE)
