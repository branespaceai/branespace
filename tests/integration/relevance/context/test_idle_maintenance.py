"""Real-plugin scheduling regressions; explicit sibling source opt-in only."""

from __future__ import annotations

import unittest
from contextlib import closing
from unittest.mock import patch

from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.relevance.maintenance.worker_protocol import (
    validate_relevance_host_projection_worker_recovery,
)
from branespace.app.services.relevance.runtime import embedding_plans
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from tests.integration.relevance.context import test_embedding_release_reuse as workflow
from tests.integration.relevance.context.test_embedding_release_reuse import (
    API,
    MESSAGES,
    VECTOR,
)
from tests.integration.relevance.maintenance.test_service import _unknown_effect_outcome
from tests.support.models import embedding_provider as embedding
from tests.support.substrate.home import sqlite_storage_provider


class IdleMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.host = workflow.EmbeddingReleaseReuseWorkflowTests()
        self.addCleanup(self.host.doCleanups)
        self.host.setUp()

    def reconcile(self):
        with patch.object(
            embedding_plans,
            "resolve_projection_embedding_binding",
            wraps=embedding_plans.resolve_projection_embedding_binding,
        ) as metadata:
            result = self.host.maintenance.reconcile()
        return result, metadata.call_count

    def event_count(self):
        with closing(connect_database(database_path(self.host.home))) as connection:
            return connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]

    def test_complete_unchanged_source_skips_provider_planning_and_durable_writes(self):
        host = self.host
        before = self.event_count(), host.embedding_batches(), host.vectors()
        for _ in range(3):
            result, calls = self.reconcile()
            self.assertEqual(calls, 0)
            self.assertEqual((result.created, result.coalesced, result.unavailable), (0, 0, 0))
        self.assertEqual((self.event_count(), host.embedding_batches(), host.vectors()), before)
        self.assertEqual(host.index()["state"], "ready")

    def test_source_growth_and_existing_build_share_only_one_attempt_metadata_read(self):
        host = self.host
        host.message(host.other, "First new source item")
        result, calls = self.reconcile()
        self.assertEqual((result.created, calls), (1, 1))
        result, calls = self.reconcile()
        self.assertEqual((result.created, result.coalesced, calls), (0, 0, 1))
        host.message(host.other, "Second new source item")
        result, calls = self.reconcile()
        self.assertEqual((result.created, result.coalesced, calls), (0, 1, 1))
        host.drive()
        self.assertEqual(host.index()["state"], "ready")
        self.assertEqual(host.embedding_batches(), (("retrieval_document", 2),) * 2)
        self.assertEqual(self.reconcile()[1], 0)

    def test_changed_settings_still_require_independent_review_and_explicit_rebuild(self):
        host = self.host
        changed_model = "deterministic.embed.changed"
        host.upgrade(lambda source: source.replace(embedding.FIXTURE_MODEL_ID, changed_model))
        host.settings = replace_plugin_settings(
            storage_provider=sqlite_storage_provider(host.home),
            home=host.home,
            plugin_source_roots=(host.catalog,),
            plugin_id=VECTOR,
            settings={
                "embedding_target": {
                    "provider_id": embedding.FIXTURE_PROVIDER_ID,
                    "model_id": changed_model,
                }
            },
            expected_revision=host.settings.revision,
            command_origin="local.cli",
        )
        host.authorize_maintenance()
        before = self.event_count(), host.embedding_batches(), host.vectors()
        result, calls = self.reconcile()
        self.assertEqual((result.created, calls), (0, 0))
        self.assertEqual((self.event_count(), host.embedding_batches(), host.vectors()), before)
        index = host.index()
        self.assertTrue(index["needs_reindex"], index)
        host.authorize_query()
        denied = host.client.post(
            "/api/v1/spatial-semantic-neighborhoods/paged-query",
            json={"focus_session_id": host.focus, "page_size": 24},
        )
        self.assertNotEqual(denied.status_code, 200)
        host.request(
            "POST",
            API + "/indexes/reindex",
            json={
                "source_plugin_id": MESSAGES,
                "confirmation_digest": index["confirmation_digest"],
                "confirmed": True,
            },
        )
        # The pending explicit replacement has the same corpus as the promoted
        # generation: it must not be mistaken for an idle source.
        self.assertEqual(self.reconcile()[1], 1)
        host.drive()
        self.assertEqual(host.index()["state"], "ready")
        self.assertEqual(host.embedding_batches(), (("retrieval_document", 2),) * 2)

    def test_revoked_grant_remains_visible_without_scheduling_or_provider_reads(self):
        host = self.host
        route = host.route()
        host.request(
            "POST",
            API + "/maintenance-authorizations/revoke",
            json={
                "source_plugin_id": MESSAGES,
                "authority_scope_digest": route["authority_scope_digest"],
                "revoke_exact_scope": True,
            },
        )
        before = self.event_count(), host.embedding_batches(), host.vectors()
        result, calls = self.reconcile()
        self.assertEqual((result.created, calls), (0, 0))
        self.assertEqual((self.event_count(), host.embedding_batches(), host.vectors()), before)
        self.assertEqual(host.index()["state"], "permission_needed")
        denied = host.client.post(
            "/api/v1/spatial-semantic-neighborhoods/paged-query",
            json={"focus_session_id": host.focus, "page_size": 24},
        )
        self.assertNotEqual(denied.status_code, 200)

    def test_unknown_replacement_for_unchanged_corpus_is_not_skipped_or_restarted(self):
        host = self.host
        host.request(
            "POST",
            API + "/indexes/reindex",
            json={
                "source_plugin_id": MESSAGES,
                "confirmation_digest": host.index()["confirmation_digest"],
                "confirmed": True,
            },
        )
        with patch.object(
            host.maintenance.service._worker_invoker,
            "invoke",
            side_effect=RuntimeError("synthetic lost worker response"),
        ):
            self.assertEqual(str(host.maintenance.run_once().state), "retry")

        def unknown(**values):
            record, operation, request = (values["record"], values["operation"], values["request"])
            self.assertEqual(request.payload["phase"], "recover_receipt")
            return validate_relevance_host_projection_worker_recovery(
                _unknown_effect_outcome(record=record, operation=operation, request=request),
                request=request,
                record=record,
                operation=operation,
            )

        with patch.object(host.maintenance.service._worker_invoker, "invoke", side_effect=unknown):
            frozen = host.maintenance.run_once()
        self.assertEqual(str(frozen.state), "outcome_unknown")
        before = self.event_count(), host.embedding_batches(), host.vectors()
        for _ in range(2):
            result, calls = self.reconcile()
            self.assertEqual((result.created, result.unavailable, calls), (0, 1, 1))
            self.assertEqual(str(host.maintenance.run_once().state), "idle")
        self.assertEqual((self.event_count(), host.embedding_batches(), host.vectors()), before)
        self.assertEqual(
            host.maintenance.service.read_recovery_record(frozen.job_id).lifecycle_state.value,
            "outcome_unknown",
        )
