"""Opt-in Agent diagnostic retention stays bounded, private, and non-authoritative."""

import json
import logging
import os
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker import diagnostic_capture as subject
from branespace.app.runtime.agent_worker import diagnostics
from branespace.app.services.agents.runs.sequential.preparation.session.diagnostics import (
    report_run_failure,
)
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy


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

    def test_no_file_is_created_without_an_explicit_capture(self):
        with self.assertLogs(diagnostics._LOGGER):
            self.worker_failure()
        self.assertFalse(self.path.exists())

    def test_worker_host_run_and_routing_failures_keep_only_closed_metadata(self):
        class PrivateError(ValueError):
            def __str__(self):
                raise AssertionError("Private exception content inspected")

        capture = self.capture()
        try:
            try:
                raise TransactionAdmissionBusy("PRIVATE_DATABASE_CANARY")
            except TransactionAdmissionBusy:
                raise PrivateError("PRIVATE_PROMPT_CANARY") from None
        except PrivateError as error:
            diagnostics.report_host_failure(
                run_id=self.run_id, error=error, worker_operation="model_inference"
            )
            report_run_failure(
                run_id=self.run_id,
                turn_id=str(uuid4()),
                stage="initial",
                error=error,
                tool_phase="provider_call",
                tool_response_code="provider_unavailable",
            )
            logger, template, _ = subject._SCHEMAS["routing"]
            logging.getLogger(logger).warning(
                template,
                "PRIVATE_LOG_ARGUMENT",
                "dispatching",
                "PRIVATE_PATH",
                "PRIVATE_DB",
                extra=subject.failure_diagnostic_extra(
                    "routing",
                    attempt_id=str(uuid4()),
                    stage="dispatching",
                    host_sites="app.server.example:17",
                    database_errors="storage_admission_busy",
                    exception_families=diagnostics.capture_host_exception_families(error),
                ),
            )
        self.worker_failure()
        capture.close()
        rows = self.rows()
        self.assertEqual(
            [row["event"] for row in rows], ["worker_host", "run", "routing", "worker"]
        )
        self.assertEqual(rows[0]["run_id"], self.run_id)
        self.assertEqual(rows[0]["exception_families"], "ValueError,RuntimeError")
        self.assertEqual(rows[0]["database_errors"], "storage_admission_busy")
        self.assertEqual(rows[1]["tool_response_code"], "provider_unavailable")
        self.assertEqual(rows[2]["host_sites"], "app.server.example:17")
        self.assertEqual(rows[3]["worker_sites"], "plugin[0]:42")
        self.assertNotIn("PRIVATE", self.path.read_text())
        self.assertNotIn(self.temporary.name, self.path.read_text())
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(capture.snapshot()["records"], 4)

    def test_record_content_is_never_formatted_and_unrecognized_shapes_are_ignored(self):
        capture = self.capture()
        logger, template, _ = subject._SCHEMAS["worker"]
        payload = subject.failure_diagnostic_extra(
            "worker",
            run_id=self.run_id,
            reason="worker_failed",
            exception_families="RuntimeError",
            worker_sites="plugin[0]:5",
        )["agent_failure"]

        def record(name=logger, message=template, value=payload):
            result = logging.LogRecord(name, logging.WARNING, "/PRIVATE_PATH", 1, message, (), None)
            result.agent_failure = value
            result.getMessage = lambda: self.fail("Record text must not be formatted")
            return result

        for value in (
            record(name="unrelated"),
            record(message="PRIVATE_MESSAGE"),
            record(value=None),
            record(value=payload | {"private": "PRIVATE_VALUE"}),
            record(value=payload | {"event": "PRIVATE_EVENT"}),
        ):
            capture.handle(value)
        self.assertEqual(capture.snapshot()["records"], 0)
        capture.handle(record())
        self.assertEqual(self.rows()[0]["worker_sites"], "plugin[0]:5")
        self.assertNotIn("PRIVATE", self.path.read_text())

    def test_unknown_values_are_omitted_without_invoking_user_formatting(self):
        class PrivateValue:
            def __str__(self):
                raise AssertionError("Private value formatted")

        capture = self.capture()
        logger, template, _ = subject._SCHEMAS["run"]
        fields = {name: PrivateValue() for name in subject._SCHEMAS["run"][2]} | {
            "stage": "initial",
            "run_id": "PRIVATE_RUN_CONTENT",
            "host_sites": "app.fake/PRIVATE_PATH:9",
            "database_errors": "PRIVATE_DB_ERROR",
            "exception_families": "PrivateError",
            "worker_operation": "PRIVATE_OPERATION",
        }
        record = logging.LogRecord(logger, logging.WARNING, "", 0, template, (), None)
        record.agent_failure = {"event": "run"} | fields
        capture.handle(record)
        self.assertEqual(self.rows()[0]["stage"], "initial")
        self.assertIsNone(self.rows()[0]["run_id"])
        self.assertEqual(self.rows()[0]["host_sites"], "unavailable")
        self.assertNotIn("PRIVATE", self.path.read_text())

    def test_valid_worker_coordinate_boundary_is_preserved(self):
        self.capture()
        diagnostics.report_worker_failure(
            identity=SimpleNamespace(runtime_artifact_paths=("entry.py",) * 10001),
            affinity=SimpleNamespace(run_id=self.run_id),
            reason="worker_failed",
            diagnostics={"exceptions": ["RuntimeError"], "sites": [["plugin", 10000, 1000000]]},
        )
        self.assertEqual(self.rows()[0]["worker_sites"], "plugin[10000]:1000000")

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

    def test_close_is_idempotent_and_detaches_only_this_capture(self):
        capture = self.capture()
        logger = logging.getLogger(subject._WORKER_LOGGER)
        other = logging.NullHandler()
        logger.addHandler(other)
        self.addCleanup(logger.removeHandler, other)
        self.worker_failure()
        before = self.path.read_bytes()
        capture.close()
        capture.close()
        self.worker_failure()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertNotIn(capture, logger.handlers)
        self.assertIn(other, logger.handlers)
        self.assertTrue(capture.snapshot()["closed"])

    def test_constructor_failure_releases_file_and_partially_attached_handlers(self):
        logger = logging.getLogger(subject._RUN_LOGGER)
        with (
            patch.object(logger, "addHandler", side_effect=RuntimeError("registration failed")),
            patch.object(subject.os, "close", wraps=os.close) as closed,
            self.assertRaises(RuntimeError),
        ):
            subject.AgentFailureCapture(self.path)
        closed.assert_called_once()
        with self.assertRaises(OSError):
            os.fstat(closed.call_args.args[0])
        for name, _, _ in subject._SCHEMAS.values():
            self.assertFalse(
                any(
                    isinstance(item, subject.AgentFailureCapture)
                    for item in logging.getLogger(name).handlers
                )
            )

    def test_failed_detach_still_closes_file_and_repeated_close_finishes_cleanup(self):
        capture = self.capture()
        logger = logging.getLogger(subject._WORKER_LOGGER)
        with patch.object(logger, "removeHandler", side_effect=RuntimeError("detach failed")):
            capture.close()
        self.assertTrue(capture.snapshot()["closed"])
        self.assertTrue(capture.snapshot()["failed"])
        self.assertIn(capture, logger.handlers)
        self.worker_failure()
        self.assertEqual(self.path.read_bytes(), b"")
        capture.close()
        self.assertNotIn(capture, logger.handlers)

    def test_existing_file_symlink_and_relative_destination_are_rejected(self):
        self.path.write_text("preserve")
        with self.assertRaises(FileExistsError):
            subject.AgentFailureCapture(self.path)
        self.assertEqual(self.path.read_text(), "preserve")
        linked = self.path.with_name("linked.jsonl")
        linked.symlink_to(self.path)
        with self.assertRaises(OSError):
            subject.AgentFailureCapture(linked)
        with self.assertRaises(ValueError):
            subject.AgentFailureCapture(Path("relative.jsonl"))


if __name__ == "__main__":
    unittest.main()
