"""Source growth during a sealed batch must retain exact disclosure fences."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionBatch,
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.maintenance.worker_protocol import (
    RelevanceHostProjectionWorkerInvoker,
    build_relevance_host_projection_worker_request,
)
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    MESSAGE_SOURCE_PLUGIN_ID,
)
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.integration.relevance.maintenance.test_generation_currentness import (
    _Context,
    _create_coordination,
    _MountedRuntime,
    _ordinary_prepared,
)
from tests.integration.relevance.maintenance.test_service import _MaintenanceHarness, _receipt


class MessageGrowthWorkerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        initialize_selected_core(self.home)
        self.sessions = SQLiteDatabaseSessionFactory(database_path(self.home))
        self.message("input")
        created = _create_coordination(self.home, target=1)
        harness = _MaintenanceHarness(home=self.home, current_revision=1)
        harness.fail_next_execute = True
        harness.run_once()
        with self.sessions.readonly() as connection:
            self.record = SQLiteRelevanceHostProjectionCoordinationStore(connection).get(
                created.job_id
            )
        self.operation = self.record.inflight_operation
        self.prepared = _ordinary_prepared(
            response=lambda *_: dict(_receipt(record=self.record, operation=self.operation).payload)
        )
        object.__setattr__(
            self.prepared, "source", SimpleNamespace(source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID)
        )
        self.planner = MagicMock(_storage=harness._storage)
        self.planner.revalidate_prepared.return_value = self.prepared
        self.invoker = RelevanceHostProjectionWorkerInvoker(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=_MountedRuntime(),
            planner=self.planner,
            vault=None,
        )

    def event(self, event_type, payload):
        with self.sessions.existing() as connection:
            SQLiteEventStore(connection).append(
                event_type=event_type,
                actor_id="test",
                source="kernel.conversation.runtime",
                payload=payload,
            )

    def message(self, message_id):
        self.event(
            "kernel.conversation.turn.accepted",
            {
                "conversation_id": "conversation",
                "turn_id": "turn-" + message_id,
                "submitted_message_id": message_id,
                "submitted_content_object_id": "sha256:" + "a" * 64,
            },
        )

    def invoke(self):
        request = build_relevance_host_projection_worker_request(
            storage=self.planner._storage,
            record=self.record,
            prepared=self.prepared,
            operation=self.operation,
            phase="execute",
            batch=RelevanceHostProjectionBatch(
                from_revision=self.operation.from_revision,
                through_revision=self.operation.through_revision,
                items=(),
                tombstones=(),
                batch_digest=self.operation.batch_digest,
            ),
        )
        prefix = "branespace.app.services.relevance.maintenance.worker_protocol."
        with (
            patch(prefix + "prepare_relevance_provider_database_binding", return_value=object()),
            patch(prefix + "open_relevance_provider_database_controller", return_value=object()),
            patch(
                prefix + "_seal_relevance_host_projection_worker_context", return_value=_Context()
            ),
            patch(prefix + "require_relevance_host_projection_maintenance_authorization"),
        ):
            return self.invoker.invoke(
                record=self.record,
                prepared=self.prepared,
                operation=self.operation,
                request=request,
                require_exact_target=True,
            )

    def test_new_message_before_dispatch_keeps_exact_sealed_batch(self):
        self.message("output")
        self.prepared.source_coordinate.corpus_revision = 2
        receipt = self.invoke()
        self.assertEqual(receipt.indexed_through_revision, 1)
        self.assertEqual(self.prepared.worker.calls, 1)

    def test_archive_or_archive_restore_before_dispatch_still_blocks(self):
        self.message("output")
        for action in ("archived", "restored"):
            with self.subTest(action=action):
                self.event("kernel.conversation.session." + action, {"session_id": "conversation"})
                self.prepared.source_coordinate.corpus_revision += 2
                with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
                    self.invoke()
                self.assertEqual(self.prepared.worker.calls, 0)

    def test_unproved_source_growth_still_blocks(self):
        self.prepared.source_coordinate.corpus_revision = 2
        with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
            self.invoke()
        self.assertEqual(self.prepared.worker.calls, 0)
