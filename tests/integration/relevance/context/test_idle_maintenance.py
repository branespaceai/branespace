"""Real-plugin scheduling regressions; explicit sibling source opt-in only."""

from __future__ import annotations

import unittest
from contextlib import closing
from unittest.mock import patch

from branespace.app.services.relevance.runtime import embedding_plans
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from tests.integration.relevance.context import test_embedding_release_reuse as workflow
from tests.support.models import embedding_provider as embedding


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
        host.save_vector_settings(
            workflow.embedding_settings(changed_model), expected_revision=host.settings.revision
        )
        host.authorize_maintenance()
        before = self.event_count(), host.embedding_batches(), host.vectors()
        result, calls = self.reconcile()
        self.assertEqual((result.created, calls), (0, 0))
        self.assertEqual((self.event_count(), host.embedding_batches(), host.vectors()), before)
        index = host.index()
        self.assertTrue(index["needs_reindex"], index)
        host.authorize_query()
        host.assert_query_denied()
        host.confirm_reindex(index["confirmation_digest"])
        # The pending explicit replacement has the same corpus as the promoted
        # generation: it must not be mistaken for an idle source.
        self.assertEqual(self.reconcile()[1], 1)
        host.drive()
        self.assertEqual(host.index()["state"], "ready")
        self.assertEqual(host.embedding_batches(), (("retrieval_document", 2),) * 2)

    def test_revoked_grant_remains_visible_without_scheduling_or_provider_reads(self):
        host = self.host
        host.revoke_maintenance()
        before = self.event_count(), host.embedding_batches(), host.vectors()
        result, calls = self.reconcile()
        self.assertEqual((result.created, calls), (0, 0))
        self.assertEqual((self.event_count(), host.embedding_batches(), host.vectors()), before)
        self.assertEqual(host.index()["state"], "permission_needed")
        host.assert_query_denied()

    def test_unknown_replacement_for_unchanged_corpus_is_not_skipped_or_restarted(self):
        host = self.host
        host.confirm_reindex(host.index()["confirmation_digest"])
        job_id = host.lose_worker_response("synthetic lost worker response")
        frozen = host.recover_unknown(job_id)
        before = self.event_count(), host.embedding_batches(), host.vectors()
        for _ in range(2):
            result, calls = self.reconcile()
            self.assertEqual(
                (result.created, result.coalesced, result.unavailable, calls), (0, 0, 1, 0)
            )
            self.assertEqual(host.maintenance.service._automatic_recovery_jobs, (frozen.job_id,))
            self.assertEqual(str(host.maintenance.run_once().state), "idle")
        self.assertEqual((self.event_count(), host.embedding_batches(), host.vectors()), before)
        self.assertEqual(
            host.maintenance.service.read_recovery_record(frozen.job_id).lifecycle_state.value,
            "outcome_unknown",
        )
