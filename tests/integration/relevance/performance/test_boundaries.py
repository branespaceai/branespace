"""Logical context accounting preserves workflow outcomes and retained owners."""

import json
import unittest
from contextlib import contextmanager
from pathlib import Path

from .boundaries import BoundaryMeter


class Fixture:
    @contextmanager
    def operation(self, value):
        yield value


class BoundaryMeterTests(unittest.TestCase):
    def test_retained_context_and_nested_boundary_cross_windows(self):
        window = None
        meter = BoundaryMeter(Path.cwd(), lambda: window)
        fixture = Fixture()
        with meter.observe(Fixture, "operation", kind="borrower"), fixture.operation(object()):
            window = "first"
            with fixture.operation(object()):
                meter.mark("model.before")
            window = "second"
            meter.mark("model.after")
        report = meter.report()
        first, second = report["contexts"]
        self.assertIsNone(first["window_entered"])
        self.assertEqual(first["window_exited"], "second")
        self.assertEqual(second["parent"], first["id"])
        self.assertEqual(second["window_exited"], "first")
        self.assertEqual(report["markers"][0]["active_context_ids"], [1, 2])
        self.assertEqual(report["markers"][1]["active_context_ids"], [1])
        self.assertTrue(all(x["outcome"] == "context_returned" for x in report["contexts"]))

    def test_exception_identity_preserved_and_private_values_not_recorded(self):
        secret = "private-password-and-payload"
        failure = RuntimeError(secret)
        fixture = Fixture()
        original = Fixture.operation
        meter = BoundaryMeter(Path.cwd(), lambda: "failure")
        with (
            meter.observe(Fixture, "operation", kind="writer"),
            self.assertRaises(RuntimeError) as caught,
            fixture.operation(secret) as result,
        ):
            self.assertEqual(result, secret)
            raise failure
        self.assertIs(caught.exception, failure)
        self.assertIs(Fixture.operation, original)
        report = meter.report()
        self.assertEqual(report["contexts"][0]["outcome"], "context_raised")
        self.assertEqual(report["contexts"][0]["exception_type"], "RuntimeError")
        self.assertNotIn(secret, json.dumps(report))

    def test_observer_failure_invalidates_evidence_without_changing_operation(self):
        def broken():
            raise RuntimeError("private diagnostic failure")

        meter = BoundaryMeter(Path.cwd(), broken)
        fixture = Fixture()
        with meter.observe(Fixture, "operation", kind="reader"), fixture.operation(42) as result:
            self.assertEqual(result, 42)
        with self.assertRaisesRegex(RuntimeError, "measurement is invalid"):
            meter.report()
