"""Exact, audited coverage acknowledgement never settles an operation."""

import json
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.operational_failures.commands import record_observation
from branespace.data_layer.sqlite.operational_failures.reporting_health import (
    mark_reporting_unavailable,
    read_reporting_gap,
    require_reporting_complete,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    OperationalStatusUnavailable,
)
from branespace.surfaces.http.features.operational.contracts import OperationalRequestConflict
from tests.integration.substrate.operational_failures import test_status as fixture


class ReportingCoverageTests(unittest.TestCase):
    setUp = fixture.OperationalStatusTests.setUp
    endpoint = fixture.OperationalStatusTests.endpoint
    observe = fixture.OperationalStatusTests.observe

    def acknowledge(self, endpoint, coverage):
        return endpoint.acknowledge_reporting_gap(
            gap_id=coverage["gap_id"],
            history_digest=coverage["history_digest"],
        )

    def test_legacy_gap_keeps_current_failures_visible_and_unknown_outcomes_unchanged(self):
        failure = self.observe(replace(self.observation, outcome="outcome_unknown"))
        marker = self.home / "operational-status-unavailable"
        marker.write_bytes(b"")
        before_marker = marker.stat()
        endpoint = self.endpoint()
        before = self.events.list_events()
        current = endpoint.status()
        self.assertEqual(current["mode"], "incomplete")
        self.assertEqual(current["unresolved_count"], 1)
        self.assertEqual(current["failures"][0]["status"], "outcome_unknown")
        self.assertEqual(self.events.list_events(), before)
        result = self.acknowledge(endpoint, current["reporting_coverage"])
        self.assertEqual(result["mode"], "alternate")
        self.assertTrue(result["reporting_coverage"]["acknowledged"])
        self.assertEqual(self.store.get(failure.failure_id), failure)
        after = self.events.list_events()
        self.assertEqual(len(after), len(before) + 1)
        self.acknowledge(endpoint, current["reporting_coverage"])
        self.assertEqual(self.events.list_events(), after)
        reopened = self.endpoint().status()
        self.assertEqual(reopened["reporting_coverage"], result["reporting_coverage"])
        self.assertEqual(marker.stat().st_mtime_ns, before_marker.st_mtime_ns)
        self.assertEqual(marker.read_bytes(), b"")
        with self.assertRaises(OperationalStatusUnavailable):
            require_reporting_complete(self.home)

    def test_new_gap_cannot_borrow_old_acknowledgement(self):
        mark_reporting_unavailable(self.home)
        endpoint = self.endpoint()
        first = endpoint.status()["reporting_coverage"]
        self.assertEqual(self.acknowledge(endpoint, first)["mode"], "normal")
        mark_reporting_unavailable(self.home)
        second = endpoint.status()["reporting_coverage"]
        self.assertNotEqual(first["gap_id"], second["gap_id"])
        self.assertFalse(second["acknowledged"])
        with self.assertRaises(OperationalRequestConflict):
            self.acknowledge(endpoint, first)

    def test_foreign_history_rejects_before_reconciliation(self):
        mark_reporting_unavailable(self.home)
        endpoint = self.endpoint()
        first = endpoint.status()["reporting_coverage"]
        with patch(
            "branespace.app.server.features.operational_status.composition.reconcile_existing_tool_failures"
        ) as reconcile:
            with self.assertRaises(OperationalRequestConflict):
                self.acknowledge(endpoint, {**first, "history_digest": "0" * 64})
            reconcile.assert_not_called()

    def test_pending_owner_or_failed_audit_cannot_acknowledge(self):
        mark_reporting_unavailable(self.home)
        endpoint = self.endpoint()
        coverage = endpoint.status()["reporting_coverage"]
        before = self.events.list_events()
        for target in ("_reporting_revision", None):
            fault = (
                patch.object(endpoint, target, side_effect=OperationalStatusUnavailable)
                if target
                else patch.object(
                    SQLiteOperationalFailureStore, "audit", side_effect=OperationalStatusUnavailable
                )
            )
            with fault, self.assertRaises(OperationalStatusUnavailable):
                self.acknowledge(endpoint, coverage)
        self.assertEqual(self.events.list_events(), before)

    def test_gap_rotating_inside_acknowledgement_rolls_back_the_event(self):
        mark_reporting_unavailable(self.home)
        endpoint = self.endpoint()
        coverage = endpoint.status()["reporting_coverage"]
        before = self.events.list_events()
        calls = 0

        def gate():
            nonlocal calls
            calls += 1
            if calls == 3:
                mark_reporting_unavailable(self.home)
            return 0

        endpoint._reporting_complete = gate
        with self.assertRaises(OperationalRequestConflict):
            self.acknowledge(endpoint, coverage)
        self.assertEqual(self.events.list_events(), before)
        self.assertEqual(endpoint.status()["mode"], "incomplete")

    def test_failed_report_retains_exact_safe_diagnostics_without_provider_prose(self):
        operation = "capability-invocation:" + str(uuid4())
        observation = replace(self.observation, evidence=(FailureEvidence("object", operation),))
        with patch.object(
            type(self.provider), "session", side_effect=RuntimeError("private-token-123")
        ):
            self.assertIsNone(
                record_observation(self.home, observation, storage_provider=self.provider)
            )
        gap = read_reporting_gap(self.home)
        self.assertEqual(gap, read_reporting_gap(self.home))
        self.assertEqual(gap.stage, "observation")
        self.assertEqual(gap.report_digest, observation.receipt_id)
        self.assertEqual(gap.report_reference, operation)
        self.assertIn("RuntimeError", gap.diagnostics[0])
        self.assertIn("operational_failures.commands", gap.diagnostics[1])
        marker = self.home / "operational-status-unavailable"
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("private-token-123", marker.read_text())
        self.assertNotIn(self.observation.problem_key, marker.read_text())
        self.assertEqual(json.loads(marker.read_bytes())["version"], 1)

    def test_corrupt_marker_cannot_be_acknowledged_or_appear_normal(self):
        endpoint = self.endpoint()
        (self.home / "operational-status-unavailable").write_text("private-invalid-input")
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()

    def test_acknowledgement_requires_its_canonical_brane_and_event(self):
        mark_reporting_unavailable(self.home)
        endpoint = self.endpoint()
        first = endpoint.status()["reporting_coverage"]
        result = self.acknowledge(endpoint, first)
        event_id = result["reporting_coverage"]["acknowledgement_event_id"]
        self.connection.execute("DELETE FROM branes WHERE source_event_id=?", (event_id,))
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        with self.assertRaises(OperationalStatusUnavailable):
            self.acknowledge(endpoint, first)

    def test_status_snapshot_spanning_a_new_gap_is_not_released(self):
        endpoint = self.endpoint()
        calls = 0

        def gate():
            nonlocal calls
            calls += 1
            if calls == 2:
                mark_reporting_unavailable(self.home)
            return 0

        endpoint._reporting_complete = gate
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        self.assertEqual(endpoint.status()["mode"], "incomplete")
