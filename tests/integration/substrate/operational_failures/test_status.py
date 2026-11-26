"""Production operational projection over real canonical SQLite facts."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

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


def verify_selected_operational_read_phase(case, provider, home):
    """The ordinary application reader uses the same selected facts on every engine."""
    from branespace.app.services.governance.identity.local import (
        initialize_local_identity_in_session,
    )
    from branespace.app.services.operational_failures.storage import operational_storage

    with provider.session() as session, session.transaction() as scope:
        identity = initialize_local_identity_in_session(session, scope=scope)
    with provider.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
    endpoint = AppOperationalEndpoint(
        storage_provider=provider, app_home=home, expected_history=history
    )
    initial_status = endpoint.status()
    case.assertEqual(initial_status["failures"], [])
    case.assertEqual(endpoint.status()["projection"], initial_status["projection"])
    with (
        operational_storage(provider=provider, readonly=True, expected_history=history) as owner,
        owner.snapshot(),
    ):
        source = owner.relevance_storage().source
        case.assertEqual(source.history, history)
        case.assertEqual(source.principal.principal_id, identity.principal_id)
        case.assertEqual(source.principal.private_space_id, identity.private_space_id)
    observation = FailureObservation(
        "read-phase-problem",
        "fixture.plugin",
        "plugin.runtime.load",
        "fixture-scope",
        "plugin_unavailable",
        (FailureEvidence("object", "fixture-fact"),),
    )
    with provider.session() as session:
        service, transactions, _ = service_for_session(session, expected_history=history)
        with transactions.transaction() as scope:
            failure = service.observe_failure(observation, scope=scope)
    for _ in range(2):
        result = endpoint.status()
        case.assertEqual(
            result["projection"]["history_id"], initial_status["projection"]["history_id"]
        )
        case.assertGreater(
            result["projection"]["revision"], initial_status["projection"]["revision"]
        )
        case.assertEqual(result["unresolved_count"], 1)
        case.assertEqual(result["failures"][0]["id"], failure.failure_id)
        case.assertEqual(len(endpoint.history(failure_id=failure.failure_id)["items"]), 1)
    with provider.session() as session:
        service, transactions, _ = service_for_session(session, expected_history=history)
        with transactions.transaction() as scope:
            service.resolve_failure(
                failure_id=failure.failure_id,
                expected_revision=failure.revision,
                evidence=(FailureEvidence("event", "fixture-proof"),),
                scope=scope,
            )
    case.assertEqual(endpoint.status()["unresolved_count"], 0)
    case.assertEqual(len(endpoint.history(failure_id=failure.failure_id)["items"]), 2)
    # Scope selection remains exact on every engine, including binary case.
    observations = tuple(
        replace(observation, problem_key=f"scope-problem-{index}", **changed)
        for index, changed in enumerate(
            (
                {},
                {"plugin_id": "FIXTURE.plugin"},
                {"operation": "plugin.runtime.other"},
                {"scope_id": "other-scope"},
            )
        )
    )
    with provider.session() as session:
        service, transactions, _ = service_for_session(session, expected_history=history)
        with transactions.transaction() as scope:
            failures = tuple(service.observe_failure(item, scope=scope) for item in observations)
    with provider.session(readonly=True) as session, session.read_snapshot():
        for item, failure in zip(observations, failures, strict=True):
            case.assertEqual(
                session.operational_failures.list_active_for_scope(
                    operation=item.operation,
                    scope_id=item.scope_id,
                    plugin_id=item.plugin_id,
                    limit=1,
                ),
                (failure,),
            )


def verify_operational_readiness_rows(case, provider):
    """Only guarded intervals can reuse detached rows. All consumers reject corruption."""
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    with provider.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
    with (
        provider.phase_session(readonly=True, expected_history=history) as owner,
        owner.admitted_read() as (session, _),
    ):
        store = session.operational_failures
        with patch.object(store, "_read_projection_row", wraps=store._read_projection_row) as read:
            detached = store._read_ready_projection()
            detached["active_count"] = 999
            store.require_ready()
            case.assertEqual(store.active_count(), 0)
            case.assertEqual(store.projection_revision(), detached["event_sequence"])
            case.assertEqual(store.list_active(), ())
            case.assertEqual(read.call_count, 1)
            foreign = type(store)(object(), store._transactions)
            with case.assertRaises(TransactionScopeError):
                foreign.require_ready()
            case.assertEqual(read.call_count, 1)
    with (
        provider.phase_session(readonly=False, expected_history=history) as owner,
        owner.admitted_transaction() as (session, scope, _),
    ):
        store = session.operational_failures
        with patch.object(store, "_read_projection_row", wraps=store._read_projection_row) as read:
            store.require_ready()
            case.assertEqual(store.active_count(), 0)
            expected_reads = 1 if owner.supports_stable_reads(session, scope) else 2
            case.assertEqual(read.call_count, expected_reads)
    with provider.session(readonly=True) as session, session.read_snapshot():
        store = session.operational_failures
        with patch.object(store, "_read_projection_row", wraps=store._read_projection_row) as read:
            store.require_ready()
            case.assertEqual(store.active_count(), 0)
            case.assertEqual(read.call_count, 2)
    # A later canonical head without its projection must never reuse healthy
    # readiness from the earlier phase, or turn a cached raw row into approval.
    with provider.session() as session, session.transaction() as scope:
        session.events.append_in_current_transaction(
            scope=scope,
            event_type="fixture.readiness_corruption",
            source="kernel.operational_failures",
            actor_id=None,
            payload={},
        )
    with (
        provider.phase_session(readonly=True, expected_history=history) as owner,
        owner.admitted_read() as (session, _),
    ):
        store = session.operational_failures
        with patch.object(store, "_read_projection_row", wraps=store._read_projection_row) as read:
            for consume in (store.require_ready, store.active_count, store.list_active):
                with case.assertRaises(OperationalStatusUnavailable):
                    consume()
            case.assertEqual(read.call_count, 1)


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

    def test_scope_lookup_work_is_independent_of_unrelated_active_failures(self):
        from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection

        failure = self.observe()
        native = native_sqlite_connection(self.connection)

        def observed():
            steps = []
            native.set_progress_handler(lambda: steps.append(1) or 0, 100)
            try:
                found = self.store.list_active_for_scope(
                    operation=self.observation.operation,
                    scope_id=self.observation.scope_id,
                    plugin_id=self.observation.plugin_id,
                )
            finally:
                native.set_progress_handler(None, 0)
            self.assertEqual(found, (failure,))
            return len(steps) * 100

        before = observed()
        with self.transactions.transaction() as scope:
            for index in range(1000):
                self.service.observe_failure(
                    replace(
                        self.observation,
                        problem_key=f"unrelated-problem-{index}",
                        scope_id=f"unrelated-scope-{index}",
                    ),
                    scope=scope,
                )
        self.assertLessEqual(observed(), before + 1000)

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
        self.assertEqual(empty["projection"]["revision"], 0)
        self.assertEqual(len(empty["projection"]["history_id"]), 64)
        self.assertEqual(endpoint.status()["projection"], empty["projection"])
        self.assertEqual(
            (empty["mode"], empty["unresolved_count"], empty["failures"]), ("normal", 0, [])
        )
        failures = [
            self.observe(replace(self.observation, problem_key=f"problem-{index}"))
            for index in range(3)
        ]
        first = endpoint.status(limit=2)
        second = endpoint.status(after=first["next_cursor"], limit=2)
        self.assertEqual(first["projection"], second["projection"])
        self.assertEqual(first["projection"]["history_id"], empty["projection"]["history_id"])
        self.assertGreater(first["projection"]["revision"], empty["projection"]["revision"])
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
        self.assertGreater(
            endpoint.status()["projection"]["revision"], first["projection"]["revision"]
        )
        self.assertEqual(self.endpoint().status()["unresolved_count"], 0)

    def test_reporting_revision_change_withholds_the_read_status(self):
        endpoint = self.endpoint()
        revisions = iter((1, 2))
        endpoint._reporting_complete = lambda: next(revisions)
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()

    def test_status_shares_lifecycle_facts_only_within_each_page_read(self):
        from branespace.app.server.features.operational_status import composition
        from branespace.app.services.operational_failures.storage import OperationalStorage

        lifecycle = SQLitePluginLifecycleStore(self.connection)
        for plugin_id in ("example.plugin", "other.plugin"):
            lifecycle.install(
                plugin_id=plugin_id,
                name=plugin_id,
                version="1.0.0",
                source_root="/fixture",
                manifest_path="/fixture/plugin.json",
            )
            lifecycle.update_state(plugin_id=plugin_id, state=PluginLifecycleState.ENABLED)
        for index, plugin_id in enumerate(("example.plugin", "example.plugin", "other.plugin")):
            self.observe(
                replace(
                    self.observation,
                    plugin_id=plugin_id,
                    problem_key=f"problem-{index}",
                    actions=(replace(self.action, plugin_id=plugin_id),),
                )
            )
        endpoint = self.endpoint()
        endpoint.mounted = SimpleNamespace(
            loading_result=SimpleNamespace(
                active_capabilities=SimpleNamespace(has_plugin=lambda _: True),
                _publication_metadata=SimpleNamespace(history=endpoint._history),
            )
        )
        get, current = SQLitePluginLifecycleStore.get, OperationalStorage.require_runtime_history
        records, current_calls = [], []

        def capture(store, plugin_id):
            record = get(store, plugin_id)
            records.append((plugin_id, record, repr(record)))
            return record

        def require_current(owner, mounted):
            current_calls.append(mounted)
            return current(owner, mounted)

        with (
            patch.object(SQLitePluginLifecycleStore, "get", new=capture),
            patch.object(OperationalStorage, "require_runtime_history", new=require_current),
            patch.object(
                composition, "_binding_unavailable", wraps=composition._binding_unavailable
            ) as bindings,
        ):
            for page in range(2):
                self.assertEqual(endpoint.status()["unresolved_count"], 3)
                self.assertCountEqual(
                    [key for key, _, _ in records[page * 2 :]],
                    ["example.plugin", "other.plugin"],
                )
                self.assertEqual(bindings.call_count, (page + 1) * 3)
                self.assertEqual(len(current_calls), (page + 1) * 3)
        for plugin_id, record, before in records:
            self.assertEqual(repr(record), before)
            self.assertEqual(record, get(lifecycle, plugin_id))

    def test_lazy_relevance_binding_cannot_adopt_another_private_owner(self):
        from branespace.app.services.operational_failures.storage import operational_storage

        endpoint = self.endpoint()
        with (
            operational_storage(
                provider=self.provider, readonly=True, expected_history=endpoint._history
            ) as owner,
            owner.snapshot(),
        ):
            identity = owner.session.local_identity.read()
            changed = replace(identity, principal_id=str(uuid4()))
            with (
                patch.object(owner.session.local_identity, "read", return_value=changed),
                self.assertRaises(OperationalStatusUnavailable),
            ):
                owner.relevance_storage()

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
            [action["id"] for action in row["actions"]], ["retry_indexing", "view_plugin"]
        )

    def test_unconfirmed_embedding_is_explained_in_status_and_history(self):
        failure = self.observe(
            replace(
                self.observation,
                operation="model.embed",
                diagnostic_code="operation_failed",
                outcome="outcome_unknown",
                actions=(),
            )
        )
        endpoint = self.endpoint()
        (row,) = endpoint.status()["failures"]
        (event,) = endpoint.history(failure_id=failure.failure_id)["items"]
        self.assertEqual(row["status"], "outcome_unknown")
        self.assertEqual(row["title"], "Embedding request unconfirmed")
        self.assertIn("confirm whether the model produced an embedding", event["detail"])
        self.assertIn(event["detail"], row["detail"])

    def test_generic_request_detail_distinguishes_failure_from_uncertainty(self):
        endpoint = self.endpoint()
        for outcome, expected in (
            ("failed", "This operation could not be completed."),
            (
                "outcome_unknown",
                "Core could not confirm whether the provider completed this request.",
            ),
        ):
            with self.subTest(outcome=outcome):
                failure = self.observe(
                    replace(
                        self.observation,
                        problem_key=outcome,
                        operation="example.lookup",
                        diagnostic_code="operation_failed",
                        outcome=outcome,
                        actions=(),
                    )
                )
                row = next(
                    row for row in endpoint.status()["failures"] if row["id"] == failure.failure_id
                )
                (event,) = endpoint.history(failure_id=failure.failure_id)["items"]
                self.assertEqual(event["detail"], expected)
                self.assertIn(expected, row["detail"])

    def test_navigation_follows_current_plugin_state_without_changing_the_image_failure(self):
        failure = self.observe(
            replace(
                self.observation,
                operation="image.generate",
                diagnostic_code="resource_unavailable",
                actions=(),
            )
        )
        endpoint = self.endpoint()
        client = self.enterContext(_client(endpoint))
        plugin_id = self.observation.plugin_id
        lifecycle = SQLitePluginLifecycleStore(self.connection)

        def check(expected_actions, detail=None):
            response = client.get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(response.status_code, 200, response.text)
            [row] = response.json()["failures"]
            self.assertEqual(row["id"], failure.failure_id)
            self.assertEqual(row["revision"], failure.revision)
            self.assertEqual(row["plugin_id"], plugin_id)
            self.assertEqual(row["status"], "unresolved")
            self.assertIn("The selected resource is unavailable.", row["detail"])
            if detail is not None:
                self.assertIn(detail, row["detail"])
            self.assertEqual([(a["label"], a["kind"]) for a in row["actions"]], expected_actions)
            self.assertTrue(all(a["available"] for a in row["actions"]))

        view_plugin = [("View plugin", "plugin")]
        check([], "no longer installed")
        lifecycle.install(
            plugin_id=plugin_id,
            name="Example",
            version="1.0.0",
            source_root="/fixture",
            manifest_path="/fixture/plugin.json",
        )
        check(view_plugin, "has not been enabled")
        lifecycle.update_state(plugin_id=plugin_id, state=PluginLifecycleState.ENABLED)
        check(view_plugin, "current runtime")
        endpoint.mounted = SimpleNamespace(
            loading_result=SimpleNamespace(
                active_capabilities=SimpleNamespace(
                    has_plugin=lambda candidate: candidate == plugin_id
                ),
                _publication_metadata=SimpleNamespace(history=endpoint._history),
            )
        )
        check([("Open settings", "settings"), ("Disable plugin…", "plugin")])
        endpoint.mounted.loading_result._publication_metadata.history = None
        check(view_plugin, "current runtime")
        endpoint.mounted.loading_result._publication_metadata.history = endpoint._history
        lifecycle.update_state(plugin_id=plugin_id, state=PluginLifecycleState.DISABLED)
        check(view_plugin, "currently disabled")
        self.assertEqual(len(endpoint.history(failure_id=failure.failure_id)["items"]), 1)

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
        self.assertEqual(json.loads(marker.read_bytes())["stage"], "observation")
        self.assertNotIn("private-provider-error-token", marker.read_text())
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.events.list_events(), before)
        for _ in range(2):
            self.assertEqual(self.endpoint().status()["mode"], "incomplete")
        with self.transactions.transaction():
            self.store.rebuild()
        self.assertEqual(self.endpoint().status()["mode"], "incomplete")

    def test_busy_prior_lookup_recovers_http_status_without_writing_or_restarting(self):
        endpoint = self.endpoint()
        before = self.events.list_events()
        with (
            _client(endpoint) as client,
            patch("branespace.data_layer.sqlite.database.manager.DATABASE_BUSY_TIMEOUT_MS", 0),
            closing(sqlite3.connect(self.path)) as blocker,
        ):
            # A competing database connection owns the lock; managed sessions
            # correctly reject raw transaction commands outside their owner.
            blocker.execute("BEGIN EXCLUSIVE")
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
                blocker.rollback()
            restored = client.get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(restored.status_code, 200, restored.text)
            self.assertEqual(restored.json()["mode"], "normal")
        self.assertFalse((self.home / "operational-status-unavailable").exists())
        self.assertEqual(self.events.list_events(), before)
        self.assertEqual(self.endpoint().status()["mode"], "normal")

    def test_lost_publication_after_busy_lookup_still_withholds_normal(self):
        endpoint = self.endpoint()
        before = self.events.list_events()
        with (
            patch("branespace.data_layer.sqlite.database.manager.DATABASE_BUSY_TIMEOUT_MS", 0),
            closing(sqlite3.connect(self.path)) as blocker,
        ):
            blocker.execute("BEGIN EXCLUSIVE")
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
                blocker.rollback()
        # A healthy read cannot prove that the failed publication was recovered.
        self.assertIsNone(
            read_active_failure(
                self.observation.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
        marker = json.loads((self.home / "operational-status-unavailable").read_bytes())
        self.assertEqual(marker["stage"], "observation")
        self.assertEqual(marker["report_digest"], self.observation.receipt_id)
        self.assertEqual(self.events.list_events(), before)
        for current in (endpoint, self.endpoint()):
            self.assertEqual(current.status()["mode"], "incomplete")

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
        self.assertEqual(unavailable.status_code, 200, unavailable.text)
        self.assertEqual(unavailable.headers["cache-control"], "no-store")
        self.assertEqual(unavailable.json()["mode"], "incomplete")
        self.assertEqual(unavailable.json()["unresolved_count"], 1)
        self.assertNotIn("private", unavailable.text)
        before = self.path.read_bytes()
        marker = self.home / "operational-status-unavailable"
        before_marker = marker.stat()
        for _ in range(2):
            current = client.get(STATUS, headers=AUTHORIZATION).json()
            self.assertEqual(current["mode"], "incomplete")
            self.assertEqual(
                current["reporting_coverage"], unavailable.json()["reporting_coverage"]
            )
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(marker.stat(), before_marker)
        history = client.get(
            f"/api/v1/operational-failures/{failure.failure_id}/history", headers=AUTHORIZATION
        )
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(len(history.json()["items"]), 1)
        self.assertEqual(history.headers["cache-control"], "no-store")

    def test_known_status_read_failures_return_distinct_content_free_reasons(self):
        endpoint = self.endpoint()
        endpoint._projection_audit_failed = True
        response = _client(endpoint).get(STATUS, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "operational_startup_check_failed"})
        endpoint._projection_audit_failed = False

        def incomplete():
            raise OperationalStatusUnavailable("private-sentinel")

        endpoint._reporting_complete = incomplete
        response = _client(endpoint).get(STATUS, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "operational_reporting_pending"})
        self.assertNotIn("private-sentinel", response.text)

    def test_missing_database_does_not_get_created_by_startup_or_status_reads(self):
        missing = self.home / "missing-home"
        endpoint = AppOperationalEndpoint(
            storage_provider=sqlite_storage_provider(missing), app_home=missing
        )
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        self.assertFalse(missing.exists())
