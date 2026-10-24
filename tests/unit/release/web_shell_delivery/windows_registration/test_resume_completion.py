"""Native completion reads and replies share the bounded restart deadline."""

import json
import struct
import unittest
from unittest.mock import patch

from branespace.app.runtime.custody import native_resume
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.web_shell import windows_control
from branespace.app.runtime.web_shell.control import WebShellControlError


class WindowsCompletionReplyTests(unittest.TestCase):
    def channel(self):
        class Pipe:
            def __init__(self):
                self.output, self.closed = b"", False

            def io(self, operation, value, deadline):
                if deadline <= windows_control.time.monotonic():
                    raise TimeoutError("expired previous I/O window")
                if operation != "write":
                    raise AssertionError("No additional reply exchange is needed")
                self.output += value
                return len(value)

            def close(self):
                self.closed = True

        pipe = Pipe()
        return pipe, windows_control.WindowsControlChannel(pipe, deadline=30)

    def test_completed_startup_uses_remaining_operation_budget_for_final_reply(self):
        pipe, channel = self.channel()
        with patch.object(windows_control.time, "monotonic", return_value=42):
            native_resume._acknowledge_windows_ready(channel, {"update_id": "fixture"}, deadline=90)
        self.assertTrue(pipe.closed)
        self.assertGreater(len(pipe.output), 4, "The old expired I/O window discarded the reply")
        self.assertEqual(struct.unpack("!I", pipe.output[:4])[0], len(pipe.output) - 4)
        self.assertIn(b'"phase":"running"', pipe.output)
        self.assertEqual(channel.deadline, 72)

    def test_expired_operation_sends_nothing_and_keeps_durable_success(self):
        pipe, channel = self.channel()
        channel.deadline = 70  # A live I/O window cannot extend the whole operation.
        with patch.object(windows_control.time, "monotonic", return_value=42):
            native_resume._acknowledge_windows_ready(channel, {"update_id": "fixture"}, deadline=40)
        self.assertEqual(pipe.output, b"")
        self.assertTrue(pipe.closed)

    def test_last_send_cannot_extend_the_remaining_operation_budget(self):
        pipe, channel = self.channel()
        with patch.object(windows_control.time, "monotonic", return_value=42):
            native_resume._acknowledge_windows_ready(channel, {"update_id": "fixture"}, deadline=46)
        self.assertGreater(len(pipe.output), 4)
        self.assertEqual(channel.deadline, 46)
        self.assertTrue(pipe.closed)

    def test_lost_observer_cannot_undo_durable_completion(self):
        pipe, channel = self.channel()
        with (
            patch.object(windows_control.time, "monotonic", return_value=42),
            patch.object(
                pipe, "io", side_effect=BrokenPipeError("fixture closed observer")
            ) as write,
        ):
            native_resume._acknowledge_windows_ready(channel, {"update_id": "fixture"}, deadline=90)
        write.assert_called_once()
        self.assertEqual(pipe.output, b"")
        self.assertTrue(pipe.closed)


class WindowsCompletionWaitTests(unittest.TestCase):
    def channel(self, request, *, ready_at):
        raw = json.dumps(
            request | {"phase": "running"}, sort_keys=True, separators=(",", ":")
        ).encode()

        class Pipe:
            def __init__(self):
                self.input = struct.pack("!I", len(raw)) + raw
                self.deadlines = []

            def io(self, operation, size, deadline):
                self.deadlines.append(deadline)
                if operation != "read":
                    raise AssertionError("Waiting for readiness must not dispatch another command")
                available_at = (
                    ready_at[len(self.deadlines) - 1] if isinstance(ready_at, tuple) else ready_at
                )
                if deadline < available_at:
                    raise TimeoutError("Startup is still progressing within its operation budget")
                result, self.input = self.input[:size], self.input[size:]
                return result

        pipe = Pipe()
        return pipe, windows_control.WindowsControlChannel(pipe, deadline=0)

    def test_running_reply_after_thirty_seconds_uses_existing_restart_budget(self):
        request = {"update_id": "fixture"}
        pipe, channel = self.channel(request, ready_at=37)
        with patch.object(windows_control.time, "monotonic", return_value=2):
            native_resume._resume_message(channel, request, "running", deadline=90)
        self.assertEqual(pipe.input, b"")
        self.assertEqual(pipe.deadlines, [90, 90])

    def test_running_reply_cannot_extend_expired_restart_budget(self):
        request = {"update_id": "fixture"}
        pipe, channel = self.channel(request, ready_at=37)
        with (
            patch.object(windows_control.time, "monotonic", return_value=2),
            self.assertRaises(WebShellControlError),
        ):
            native_resume._resume_message(channel, request, "running", deadline=35)
        self.assertEqual(pipe.deadlines, [35])
        self.assertTrue(pipe.input)

    def test_partial_running_frame_cannot_refresh_the_operation_deadline(self):
        request = {"update_id": "fixture"}
        pipe, channel = self.channel(request, ready_at=(37, 91))
        with (
            patch.object(windows_control.time, "monotonic", return_value=2),
            self.assertRaises(WebShellControlError),
        ):
            native_resume._resume_message(channel, request, "running", deadline=90)
        self.assertEqual(pipe.deadlines, [90, 90])
        self.assertTrue(pipe.input)

    def test_handshake_replies_keep_the_short_io_window(self):
        request = {"update_id": "fixture"}
        pipe, channel = self.channel(request, ready_at=37)
        with (
            patch.object(windows_control.time, "monotonic", return_value=2),
            self.assertRaises(WebShellControlError),
        ):
            native_resume._resume_message(channel, request, "held", deadline=90)
        self.assertEqual(pipe.deadlines, [32])

    def test_expired_operation_never_reads_or_retries(self):
        request = {"update_id": "fixture"}
        pipe, channel = self.channel(request, ready_at=37)
        with (
            patch.object(windows_control.time, "monotonic", return_value=42),
            self.assertRaises(DesktopServiceError),
        ):
            native_resume._resume_message(channel, request, "running", deadline=40)
        self.assertEqual(pipe.deadlines, [])
