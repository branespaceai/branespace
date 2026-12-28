"""Opt-in Agent diagnostic retention stays bounded, private, and non-authoritative."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker import diagnostic_capture as subject
from branespace.app.runtime.agent_worker import diagnostics


class AgentFailureCaptureTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "agent-failures.jsonl"
        self.run_id = str(uuid4())

    def capture(self):
        capture = subject.AgentFailureCapture(self.path)
        self.addCleanup(capture.close)
        return capture

    def rows(self):
        return [json.loads(line) for line in self.path.read_text().splitlines()]

    def worker_failure(self):
        diagnostics.report_worker_failure(
            identity=SimpleNamespace(runtime_artifact_paths=("PRIVATE_PLUGIN_PATH",)),
            affinity=SimpleNamespace(run_id=self.run_id),
            reason="worker_failed",
            diagnostics={"exceptions": ["RuntimeError"], "sites": [["plugin", 0, 42]]},
        )

    def test_record_count_and_byte_caps_stop_writing_without_changing_failure_reporting(self):
        capture = self.capture()
        with patch.object(subject, "_MAX_RECORDS", 2):
            for _ in range(4):
                self.worker_failure()
        self.assertEqual(len(self.rows()), 2)
        self.assertTrue(capture.snapshot()["saturated"])
        capture.close()
        self.path = self.path.with_name("byte-cap.jsonl")
        capture = self.capture()
        with patch.object(subject, "_MAX_BYTES", 1):
            self.worker_failure()
        self.assertEqual(self.path.read_bytes(), b"")
        self.assertTrue(capture.snapshot()["saturated"])

    def test_write_failure_is_reported_without_replacing_original_failure(self):
        capture = self.capture()
        with patch.object(subject.os, "write", side_effect=OSError("PRIVATE_DISK_ERROR")):
            self.worker_failure()
        self.assertTrue(capture.snapshot()["failed"])
        self.assertEqual(self.path.read_bytes(), b"")
        self.worker_failure()
        self.assertEqual(self.path.read_bytes(), b"")

    def test_partial_writes_are_completed_within_the_same_bound(self):
        capture = self.capture()
        original = os.write
        with patch.object(subject.os, "write", side_effect=lambda fd, data: original(fd, data[:7])):
            self.worker_failure()
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(capture.snapshot()["bytes"], self.path.stat().st_size)


if __name__ == "__main__":
    unittest.main()
