"""Projection dispatch bookkeeping must follow admission, not precede it."""

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.services.models.embedding import bound_invocations
from branespace.data_layer.sqlite.database import manager
from branespace.kernel.domain.governance.commands import (
    INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_DOCUMENT_PURPOSE
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.models.embedding.test_bound_model_embedding_invocations import _child
from tests.support.models.embedding_invocations import (
    embedding_event_types,
    grant_embedding_authority,
)
from tests.support.models.embedding_provider import build_model_embedding_fixture


class EmbeddingDispatchCheckpointTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.fixture = build_model_embedding_fixture(Path(temporary.name))
        grant_embedding_authority(self.fixture)
        self.child = _child(self.fixture, purpose=MODEL_EMBED_DOCUMENT_PURPOSE)

    def invoke(self, checkpoint, *, revalidate=lambda: None):
        return bound_invocations._invoke_presealed_model_embedding(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.plugin_source_root,),
            child=self.child,
            text_inputs=("disposable indexing regression",),
            command_origin=INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
            vault=None,
            pre_provider_revalidation=revalidate,
            before_provider_dispatch=checkpoint,
        )

    def test_start_event_failure_retains_host_site_without_private_error_or_dispatch(self):
        checkpoint = Mock(return_value=None)
        with (
            patch.object(
                bound_invocations.embedding_invocation_events,
                "record_model_embedding_started_event",
                side_effect=RuntimeError("secret provider body /private/provider/path"),
            ),
            self.assertLogs(bound_invocations.__name__, level="WARNING") as captured,
        ):
            result = self.invoke(checkpoint)
        self.assertEqual(result.invocation_state, "unavailable")
        checkpoint.assert_not_called()
        self.assertEqual(self.fixture.provider_call_count, 0)
        self.assertEqual(embedding_event_types(self.fixture), ())
        self.assertEqual(len(captured.records), 1)
        self.assertRegex(
            captured.records[0].getMessage(),
            r"^bound_embedding_preflight_unavailable stage=start_event_unavailable "
            r"host_sites=app\.services\.models\.embedding\.bound_invocations:\d+$",
        )
        self.assertIsNone(captured.records[0].exc_info)

    def test_core_writer_contention_does_not_mark_or_dispatch_embedding(self):
        checkpoint = Mock(return_value=None)
        with (
            patch.object(manager, "DATABASE_BUSY_TIMEOUT_MS", 20),
            closing(
                manager.connect_existing_database(manager.database_path(self.fixture.app_home))
            ) as writer,
        ):
            writer.execute("BEGIN IMMEDIATE")
            try:
                result = self.invoke(checkpoint)
            finally:
                writer.execute("ROLLBACK")
        self.assertEqual(result.invocation_state, "unavailable")
        checkpoint.assert_not_called()
        self.assertEqual(self.fixture.provider_call_count, 0)
        self.assertEqual(embedding_event_types(self.fixture), ())

    def test_checkpoint_runs_once_after_started_fact_and_before_handler(self):
        observed = []

        def checkpoint():
            observed.append((embedding_event_types(self.fixture), self.fixture.provider_call_count))

        result = self.invoke(checkpoint)
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(observed, [((MODEL_EMBEDDING_STARTED_EVENT_TYPE,), 0)])
        self.assertEqual(self.fixture.provider_call_count, 1)

    def test_unconfirmed_started_fact_never_reaches_dispatch_checkpoint(self):
        checkpoint = Mock(return_value=None)
        with patch.object(
            bound_invocations.embedding_invocation_events,
            "record_model_embedding_started_event",
            side_effect=TransactionOutcomeUnknownError("injected commit uncertainty"),
        ):
            result = self.invoke(checkpoint)
        self.assertEqual(result.invocation_state, "outcome_unknown")
        checkpoint.assert_not_called()
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_revoked_outer_authority_never_reaches_dispatch_checkpoint(self):
        checkpoint = Mock(return_value=None)
        result = self.invoke(checkpoint, revalidate=lambda: "authority_denied")
        self.assertEqual(result.invocation_state, "authority_denied")
        checkpoint.assert_not_called()
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_checkpoint_failure_stops_handler(self):
        checkpoint = Mock(side_effect=RuntimeError("reservation could not be committed"))
        result = self.invoke(checkpoint)
        self.assertNotEqual(result.invocation_state, "succeeded")
        checkpoint.assert_called_once_with()
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_terminal_failure_preserves_that_dispatch_already_happened(self):
        checkpoint = Mock(return_value=None)
        with patch.object(
            bound_invocations.embedding_invocation_events,
            "record_model_embedding_terminal_event",
            side_effect=TransactionOutcomeUnknownError("injected receipt uncertainty"),
        ):
            result = self.invoke(checkpoint)
        self.assertEqual(result.invocation_state, "outcome_unknown")
        checkpoint.assert_called_once_with()
        self.assertEqual(self.fixture.provider_call_count, 1)
