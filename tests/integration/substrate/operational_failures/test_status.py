"""Production operational projection over real canonical SQLite facts."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.services.operational_failures.commands import (
    read_active_failure,
    record_observation,
    service_for_session,
)
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.operational_failures.reporting_health import (
    mark_reporting_unavailable,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    FailureObservation,
    OperationalStatusUnavailable,
    RecoveryAction,
)
from tests.integration.substrate.operational.test_http_operational import (
    AUTHORIZATION,
    STATUS,
    _client,
)
from tests.support.substrate.home import sqlite_storage_provider


class OperationalStatusTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        initialize_selected_core(self.home)
        self.path = database_path(self.home)
        self.provider = sqlite_storage_provider(self.home)
        self.storage = self.enterContext(self.provider.session())
        self.connection = self.storage._connection
        self.service, self.transactions, self.store = service_for_session(self.storage)
        self.events = self.storage.events
        self.action = RecoveryAction(
            "retry_indexing",
            "operational.recovery.indexing.v1",
            "example.plugin",
            "private-binding-reference",
            "private-target-reference",
            "retry_indexing",
        )
        self.observation = FailureObservation(
            "private-problem-reference",
            "example.plugin",
            "relevance.projection.host_local.v1",
            "private-corpus-reference",
            "indexing_failed",
            (FailureEvidence("job", "private-job-reference"),),
            (self.action,),
        )
        self.proof = (FailureEvidence("event", "safe-proof-reference"),)

    def endpoint(self):
        return AppOperationalEndpoint(
            storage_provider=sqlite_storage_provider(self.home), app_home=self.home
        )

    def observe(self, observation=None):
        with self.transactions.transaction() as scope:
            return self.service.observe_failure(observation or self.observation, scope=scope)

    def claim(self, failure, request_id="request-a"):
        with self.transactions.transaction() as scope:
            return self.service.request_recovery(
                failure_id=failure.failure_id,
                expected_revision=failure.revision,
                action_id=self.action.action_id,
                request_id=request_id,
                operation_id="operation-a",
                scope=scope,
            )

    def result(self, status, *, resolves=False):
        with self.transactions.transaction() as scope:
            return self.service.record_recovery_result(
                request_id="request-a",
                status=status,
                evidence=self.proof,
                scope=scope,
                resolves=resolves,
            )

    def test_new_recovery_options_preserve_the_old_unknown_fact_and_replay(self):
        original = replace(self.observation, outcome="outcome_unknown", actions=())
        first = self.observe(original)
        rebuild = replace(
            self.action, action_id="rebuild_index", label_key="rebuild_index", mode="abandon"
        )
        refreshed = replace(original, actions=(rebuild,))
        updated = self.observe(refreshed)
        self.assertEqual(updated.failure_id, first.failure_id)
        self.assertEqual(updated.outcome, "outcome_unknown")
        self.assertEqual(updated.evidence, first.evidence)
        self.assertEqual(updated.observation_revision, first.observation_revision)
        self.assertEqual(updated.revision, first.revision + 1)
        self.observe(refreshed)
        self.assertEqual(self.store.get(first.failure_id), updated)
        history = self.endpoint().history(failure_id=first.failure_id)
        self.assertEqual(len(history["items"]), 2)
        self.assertEqual(history["items"][-1]["kind"], "recovery_options_updated")
        with self.transactions.transaction():
            self.store.rebuild()
        self.assertEqual(self.store.get(first.failure_id), updated)

    def test_empty_status_and_paginated_active_counts_use_current_canonical_facts(self):
        endpoint = self.endpoint()
        empty = endpoint.status()
        self.assertEqual(
            (empty["mode"], empty["unresolved_count"], empty["failures"]), ("normal", 0, [])
        )
        failures = [
            self.observe(replace(self.observation, problem_key=f"problem-{index}"))
            for index in range(3)
        ]
        first = endpoint.status(limit=2)
        second = endpoint.status(after=first["next_cursor"], limit=2)
        self.assertEqual((first["mode"], first["unresolved_count"]), ("alternate", 3))
        self.assertEqual(second["unresolved_count"], 3)
        self.assertEqual(
            [item["id"] for item in first["failures"] + second["failures"]],
            sorted(item.failure_id for item in failures),
        )
        self.assertIsNone(second["next_cursor"])
        for failure in failures:
            with self.transactions.transaction() as scope:
                self.service.resolve_failure(
                    failure_id=failure.failure_id,
                    expected_revision=failure.revision,
                    evidence=self.proof,
                    scope=scope,
                )
        self.assertEqual(endpoint.status()["mode"], "normal")
        self.assertEqual(self.endpoint().status()["unresolved_count"], 0)

    def test_refresh_and_history_are_readonly_and_skip_startup_audit_and_recovery(self):
        failure = self.observe()
        endpoint = self.endpoint()
        before = self.path.read_bytes()
        with (
            patch.object(
                SQLiteOperationalFailureStore,
                "audit",
                side_effect=AssertionError("refresh repeated startup audit"),
            ),
            patch.object(
                endpoint.recovery, "recover", side_effect=AssertionError("read dispatched recovery")
            ),
        ):
            for _ in range(2):
                self.assertEqual(endpoint.status()["unresolved_count"], 1)
                history = endpoint.history(failure_id=failure.failure_id)
                self.assertEqual(len(history["items"]), 1)
        self.assertEqual(self.path.read_bytes(), before)

    def test_safe_projection_excludes_diagnostic_payload_and_private_source_coordinates(self):
        failure = self.observe()
        lifecycle = SQLitePluginLifecycleStore(self.connection)
        lifecycle.install(
            plugin_id="example.plugin",
            name="private-provider-error-token",
            version="1.0.0",
            source_root="/private/provider-path",
            manifest_path="/private/provider-path/plugin.json",
        )
        lifecycle.update_state(plugin_id="example.plugin", state=PluginLifecycleState.ENABLED)
        endpoint = self.endpoint()
        status = endpoint.status()
        history = endpoint.history(failure_id=failure.failure_id)
        serialized = json.dumps((status, history))
        for secret in (
            "private-provider-error-token",
            "/private/provider-path",
            "private-binding",
            "private-target",
            "private-corpus",
            "private-job",
            "private-problem",
        ):
            self.assertNotIn(secret, serialized)
        row = status["failures"][0]
        self.assertEqual(row["title"], "Related items unavailable")
        self.assertIn("continue chatting", row["detail"])
        command = next(action for action in row["actions"] if action["kind"] == "command")
        self.assertFalse(command["available"])
        self.assertIn("current runtime", command["unavailable_reason"])
        self.assertEqual(
            {action["kind"] for action in row["actions"]}, {"command", "settings", "plugin"}
        )

    def test_history_pages_keep_failed_recovery_and_final_resolution(self):
        failure = self.observe()
        self.claim(failure)
        current = self.result("failed")
        with self.transactions.transaction() as scope:
            self.service.resolve_failure(
                failure_id=failure.failure_id,
                expected_revision=current.revision,
                evidence=self.proof,
                scope=scope,
            )
        endpoint = self.endpoint()
        first = endpoint.history(failure_id=failure.failure_id, limit=2)
        second = endpoint.history(
            failure_id=failure.failure_id, after=first["next_cursor"], limit=2
        )
        self.assertEqual(
            [item["kind"] for item in first["items"] + second["items"]],
            ["observed", "recovery_requested", "recovery_result", "resolved"],
        )
        self.assertIn("Recovery failed", second["items"][0]["detail"])
        self.assertIn("was resolved", second["items"][1]["detail"])
        self.assertIsNone(second["next_cursor"])
        self.assertEqual(endpoint.status()["unresolved_count"], 0)

    def test_pending_and_unknown_recovery_survive_restart_with_original_request_identity(self):
        failure = self.observe()
        self.assertIsNone(self.endpoint().status()["failures"][0]["pending_recovery"])
        self.claim(failure)
        for expected_state in ("recovering", "outcome_unknown"):
            endpoint = self.endpoint()
            before = self.events.list_events()
            row = endpoint.status()["failures"][0]
            self.assertEqual(row["status"], expected_state)
            self.assertEqual(
                row["pending_recovery"],
                {
                    "request_id": "request-a",
                    "action_id": "retry_indexing",
                    "expected_revision": failure.revision,
                },
            )
            self.assertEqual(self.events.list_events(), before)
            if expected_state == "recovering":
                self.result("outcome_unknown")

    def test_startup_audit_withholds_partial_projection_without_blocking_initialization(self):
        failures = [
            self.observe(replace(self.observation, problem_key=f"problem-{index}"))
            for index in range(3)
        ]
        self.connection.execute(
            "DELETE FROM operational_failures WHERE failure_id=?", (failures[0].failure_id,)
        )
        # The newest watermark and active existence probe still look current.
        self.store.require_ready()
        endpoint = self.endpoint()
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        self.assertFalse((self.home / "operational-status-unavailable").exists())
        with self.transactions.transaction():
            self.store.rebuild()
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        self.assertEqual(self.endpoint().status()["unresolved_count"], 3)

    def test_reporting_failure_persists_only_negative_completeness_and_no_provider_prose(self):
        before = self.events.list_events()
        provider = sqlite_storage_provider(self.home)
        with patch.object(
            type(provider), "session", side_effect=RuntimeError("private-provider-error-token")
        ):
            self.assertIsNone(
                record_observation(self.home, self.observation, storage_provider=provider)
            )
        marker = self.home / "operational-status-unavailable"
        self.assertEqual(marker.read_bytes(), b"")
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.events.list_events(), before)
        for _ in range(2):
            with self.assertRaises(OperationalStatusUnavailable):
                self.endpoint().status()
        with self.transactions.transaction():
            self.store.rebuild()
        with self.assertRaises(OperationalStatusUnavailable):
            self.endpoint().status()

    def test_busy_prior_lookup_recovers_http_status_without_writing_or_restarting(self):
        endpoint = self.endpoint()
        before = self.events.list_events()
        with (
            _client(endpoint) as client,
            patch("branespace.data_layer.sqlite.database.manager.DATABASE_BUSY_TIMEOUT_MS", 0),
        ):
            self.connection.execute("BEGIN EXCLUSIVE")
            try:
                self.assertIsNone(
                    read_active_failure(
                        self.observation.problem_key,
                        storage_provider=sqlite_storage_provider(self.home),
                    )
                )
                unavailable = client.get(STATUS, headers=AUTHORIZATION)
                self.assertEqual(unavailable.status_code, 503, unavailable.text)
                self.assertEqual(unavailable.headers["cache-control"], "no-store")
            finally:
                self.connection.rollback()
            restored = client.get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(restored.status_code, 200, restored.text)
            self.assertEqual(restored.json()["mode"], "normal")
        self.assertFalse((self.home / "operational-status-unavailable").exists())
        self.assertEqual(self.events.list_events(), before)
        self.assertEqual(self.endpoint().status()["mode"], "normal")

    def test_lost_publication_after_busy_lookup_still_withholds_normal(self):
        endpoint = self.endpoint()
        before = self.events.list_events()
        with patch("branespace.data_layer.sqlite.database.manager.DATABASE_BUSY_TIMEOUT_MS", 0):
            self.connection.execute("BEGIN EXCLUSIVE")
            try:
                self.assertIsNone(
                    read_active_failure(
                        self.observation.problem_key,
                        storage_provider=sqlite_storage_provider(self.home),
                    )
                )
                self.assertIsNone(
                    record_observation(
                        self.home,
                        self.observation,
                        storage_provider=sqlite_storage_provider(self.home),
                    )
                )
            finally:
                self.connection.rollback()
        # A healthy read cannot prove that the failed publication was recovered.
        self.assertIsNone(
            read_active_failure(
                self.observation.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual((self.home / "operational-status-unavailable").read_bytes(), b"")
        self.assertEqual(self.events.list_events(), before)
        for current in (endpoint, self.endpoint()):
            with self.assertRaises(OperationalStatusUnavailable):
                current.status()

    def test_corrupt_prior_lookup_does_not_turn_status_healthy_or_poison_rebuild(self):
        failure = self.observe()
        endpoint = self.endpoint()
        before = self.events.list_events()
        self.connection.execute(
            "UPDATE operational_failures SET payload_json=? WHERE failure_id=?",
            ('{"private-corrupt-payload": true}', failure.failure_id),
        )
        self.assertIsNone(read_active_failure(failure.problem_key, storage_provider=self.provider))
        with _client(endpoint) as client:
            unavailable = client.get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(unavailable.status_code, 503, unavailable.text)
            self.assertNotIn("private", unavailable.text)
            with self.transactions.transaction():
                self.store.rebuild()
            restored = client.get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(restored.status_code, 200, restored.text)
            self.assertEqual(restored.json()["mode"], "alternate")
            self.assertEqual(restored.json()["unresolved_count"], 1)
        self.assertFalse((self.home / "operational-status-unavailable").exists())
        self.assertEqual(self.store.get(failure.failure_id), failure)
        self.assertEqual(self.events.list_events(), before)

    def test_reporting_marker_withholds_http_normal_but_keeps_recorded_history_inspectable(self):
        failure = self.observe()
        endpoint = self.endpoint()
        client = _client(endpoint)
        status = client.get(STATUS, headers=AUTHORIZATION)
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(status.json()["mode"], "alternate")
        mark_reporting_unavailable(self.home)
        unavailable = client.get(STATUS, headers=AUTHORIZATION)
        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        self.assertEqual(unavailable.headers["cache-control"], "no-store")
        self.assertNotIn("private", unavailable.text)
        history = client.get(
            f"/api/v1/operational-failures/{failure.failure_id}/history", headers=AUTHORIZATION
        )
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(len(history.json()["items"]), 1)
        self.assertEqual(history.headers["cache-control"], "no-store")

    def test_missing_database_does_not_get_created_by_startup_or_status_reads(self):
        missing = self.home / "missing-home"
        endpoint = AppOperationalEndpoint(
            storage_provider=sqlite_storage_provider(missing), app_home=missing
        )
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        self.assertFalse(missing.exists())
