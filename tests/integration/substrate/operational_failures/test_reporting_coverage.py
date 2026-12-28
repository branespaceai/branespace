"""Exact, audited coverage acknowledgement never settles an operation."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.data_layer.sqlite.operational_failures.reporting_health import (
    mark_reporting_unavailable,
    require_reporting_complete,
)
from branespace.kernel.domain.substrate.operational_failures import (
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
