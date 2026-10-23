"""Final native reply after startup outlives the previous pipe I/O window."""

import struct
import unittest
from unittest.mock import patch

from branespace.app.runtime.custody import native_resume
from branespace.app.runtime.web_shell import windows_control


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
