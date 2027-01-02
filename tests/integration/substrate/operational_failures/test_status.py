"""Production operational projection over real canonical SQLite facts."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from dataclasses import replace
from unittest.mock import Mock, patch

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
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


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
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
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

    @unittest.skipUnless(os.name == "posix", "personal archive custody currently requires POSIX")
    def test_backup_keeps_failure_and_resolution_evidence_without_archiving_labels(self):
        from branespace.app.services.backups.personal import create_personal_backup

        label = FailureEvidence("object", "capability-invocation:synthetic")
        failure = self.observe(replace(self.observation, evidence=(label,)))
        self.claim(failure)
        self.proof = (FailureEvidence("object", "recovery:proof"),)
        failed = self.result("failed")
        with self.transactions.transaction() as scope:
            self.service.resolve_failure(
                failure_id=failure.failure_id,
                expected_revision=failed.revision,
                evidence=(FailureEvidence("object", "resolution:proof"),),
                scope=scope,
            )
        self.observe(replace(self.observation, evidence=(FailureEvidence("object", "new:call"),)))
        manifest = create_personal_backup(
            home=self.home,
            directory=self.home.parent / "archive",
            admission_directory=self.home.parent / "admission",
        )
        self.assertEqual((manifest.objects.object_count, manifest.objects.reference_count), (0, 0))

    def test_backup_checks_object_evidence_identity_and_membership(self):
        from branespace.data_layer.common.runtime.objects import (
            _content_reference,
            _iter_content_relations,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        label = FailureEvidence("object", "capability-invocation:synthetic")
        self.observe(replace(self.observation, evidence=(label,)))
        (link,) = self.service.relations.list_relations_for_target_by_types(
            target_type="object",
            target_id=label.target_id,
            relation_types=("core.operational_failure.evidence",),
            limit=2,
        )

        def verify(relation):
            relations = self.service.relations
            with patch.object(relations, "get_relation", return_value=relation):
                return list(
                    _iter_content_relations(
                        Mock(),
                        {relation.id},
                        branes=self.service.branes,
                        events=self.events,
                        relations=relations,
                        retained_content=set(),
                        artifact_objects={},
                        schedule_objects=set(),
                        record_objects={},
                    )
                )

        self.assertEqual(verify(link), [])
        event = self.events.get_event(link.source_event_id)
        for forged in (replace(event, source="other"), replace(event, actor_id="other")):
            with (
                patch.object(self.events, "list_events_by_type", side_effect=[(forged,), ()]),
                self.assertRaises(CoreStorageUnavailable),
            ):
                verify(link)
        failure, evidence = link.participants
        other = replace(evidence, target_id="capability-invocation:other")
        derived = uuid.uuid5(uuid.NAMESPACE_URL, f"{link.source_event_id}:object:{other.target_id}")
        for invalid in (
            replace(link, id=str(uuid.uuid4())),
            replace(link, source_event_id=str(uuid.uuid4())),
            replace(link, participants=(failure, replace(evidence, role="content"))),
            replace(link, participants=(replace(failure, target_id=str(uuid.uuid4())), evidence)),
            replace(link, id=str(derived), participants=(failure, other)),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(CoreStorageUnavailable):
                verify(invalid)
        unknown = replace(link, relation_type="example.unknown")
        self.assertEqual(verify(unknown), [unknown])
        with self.assertRaisesRegex(CoreStorageUnavailable, "unsupported object-reference"):
            _content_reference(unknown)

    def test_backup_cannot_detach_an_object_proof_from_its_recovery_request(self):
        from branespace.data_layer.common.runtime.objects import _require_failure_history
        from branespace.kernel.domain.substrate.operational_failures import (
            OPERATIONAL_FAILURE_EVENT_TYPES,
        )

        self.claim(self.observe())
        self.proof = (FailureEvidence("object", "recovery:proof"),)
        failed = self.result("failed")
        first, request, result = self.events.list_events_by_type(
            event_types=OPERATIONAL_FAILURE_EVENT_TYPES
        )
        for event in (result, replace(result, payload=dict(result.payload, request=None))):
            pending = {failed.failure_id: {(event.id, self.proof[0].target_id)}}
            with patch.object(
                self.events, "list_events_by_type", side_effect=[(first, request), (event,), ()]
            ):
                if event is result:
                    _require_failure_history(
                        Mock(), pending, branes=self.service.branes, events=self.events
                    )
                    self.assertFalse(pending)
                else:
                    with self.assertRaises(ValueError):
                        _require_failure_history(
                            Mock(), pending, branes=self.service.branes, events=self.events
                        )

    def test_backup_checks_later_pages_after_the_last_object_label(self):
        from branespace.data_layer.common.runtime.objects import _require_failure_history
        from branespace.kernel.domain.substrate.operational_failures import (
            OPERATIONAL_FAILURE_EVENT_TYPES,
        )

        label = FailureEvidence("object", "capability-invocation:synthetic")
        failure = self.observe(replace(self.observation, evidence=(label,)))
        self.claim(self.observe())  # Subsequent facts use only job and event evidence.
        self.result("succeeded", resolves=True)
        first, later, request, resolved = self.events.list_events_by_type(
            event_types=OPERATIONAL_FAILURE_EVENT_TYPES
        )

        def verify(*tail):
            pending = {failure.failure_id: {(first.id, label.target_id)}}
            with patch.object(self.events, "list_events_by_type", side_effect=[(first,), tail, ()]):
                _require_failure_history(
                    Mock(), pending, branes=self.service.branes, events=self.events
                )
            self.assertFalse(pending)

        verify(later, request, resolved)
        with self.assertRaises(ValueError):
            verify(replace(later, payload=dict(later.payload, revision=99)))
        with self.assertRaises(ValueError):
            verify(later, request, resolved, replace(first, sequence=resolved.sequence + 1))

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

    def test_reporting_revision_change_withholds_the_read_status(self):
        endpoint = self.endpoint()
        revisions = iter((1, 2))
        endpoint._reporting_complete = lambda: next(revisions)
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()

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
