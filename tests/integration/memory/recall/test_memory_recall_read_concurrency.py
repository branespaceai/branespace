"""Mounted Recall reads during a cooperating Core-controller private write.

Recall authority, embedding-child invocation and durable settlement are real.
The synthetic Memory provider and explicitly sealed writer are fixture seams;
this is not a complete Memory Observe authorization workflow.
"""

import asyncio
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.memory.operation_invocations import recall_context, recall_execution
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from branespace.app.services.memory.provider_databases.queries import (
    _prepare_memory_provider_database,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import plugin_database_path
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    SQLiteMemoryProviderDatabaseController,
    seal_existing_memory_provider_database,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_RECALL_SUCCEEDED_REASON,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    seal_memory_provider_database_binding,
)
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from tests.integration.memory.recall import test_memory_recall_embedding_invocation as fixture


class MemoryRecallReadConcurrencyTests(unittest.TestCase):
    def test_successful_embedding_then_read_during_private_write_settles_known(self):
        with tempfile.TemporaryDirectory() as directory:
            current = fixture._build_fixture(Path(directory))
            snapshots = []
            original_embedding = recall_context._invoke_presealed_model_embedding
            original_classify = recall_execution._classify_memory_recall_database_snapshot

            def capture_snapshot(snapshot):
                snapshots.append(snapshot)
                return original_classify(snapshot)

            writer = _held_private_writer(self, current)
            writer_started = False

            def embed_then_start_writer(**kwargs):
                nonlocal writer_started
                result = original_embedding(**kwargs)
                self.assertEqual(result.invocation_state, "succeeded")
                self.assertFalse(writer_started)
                writer.__enter__()
                writer_started = True
                return result

            try:
                with (
                    patch.object(
                        recall_context,
                        "_invoke_presealed_model_embedding",
                        side_effect=embed_then_start_writer,
                    ),
                    patch.object(
                        recall_execution,
                        "_classify_memory_recall_database_snapshot",
                        side_effect=capture_snapshot,
                    ),
                ):
                    result = fixture._invoke(current, mode="success")
                self.assertTrue(writer_started)
                self.assertEqual(result.invocation_state, "succeeded")
                self.assertEqual(result.response.text_items, (fixture._SEEDED_PRIVATE_TEXT,))
                self.assertEqual(len(fixture._embedding_calls(current)), 1)
                self.assertEqual(
                    fixture._embedding_event_types(current),
                    (MODEL_EMBEDDING_STARTED_EVENT_TYPE, MODEL_EMBEDDING_COMPLETED_EVENT_TYPE),
                )
                events = fixture._all_events(current)
                child = next(
                    event
                    for event in events
                    if event.event_type == MODEL_EMBEDDING_COMPLETED_EVENT_TYPE
                )
                outcome = fixture._memory_outcome(current)
                self.assertEqual(outcome.event_type, MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE)
                self.assertEqual(outcome.payload["outcome_reason"], MEMORY_RECALL_SUCCEEDED_REASON)
                self.assertLess(child.sequence, outcome.sequence)
                self.assertNotIn(MODEL_EMBEDDING_FAILED_EVENT_TYPE, {e.event_type for e in events})
                self.assertEqual(len(snapshots), 1)
                self.assertFalse(snapshots[0].outcome_unknown)
                self.assertTrue(snapshots[0].revoked)
                self.assertEqual(len(snapshots[0].sessions), 1)
                self.assertIs(snapshots[0].sessions[0].mode, MemoryProviderDatabaseSessionMode.READ)
                self.assertIs(
                    snapshots[0].sessions[0].outcome,
                    MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
                )
            finally:
                try:
                    if writer_started:
                        writer.__exit__(None, None, None)
                finally:
                    asyncio.run(current.mounted_runtime.stop())


@contextmanager
def _held_private_writer(test, current):
    """Hold real uncommitted controller DML under explicit fixture authority."""
    read_binding = _prepare_memory_provider_database(
        home=current.app_home,
        plugin_source_roots=(current.source_root,),
        mounted_runtime=current.mounted_runtime,
        provider_id=fixture.MEMORY_PROVIDER_ID,
        capability_name=MEMORY_RECALL_CAPABILITY_NAME,
        operation_binding_digest="sha256:" + "a" * 64,
    ).binding
    writer_binding = seal_memory_provider_database_binding(
        provider_id=fixture.MEMORY_PROVIDER_PLUGIN_ID + ".fixture_writer",
        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
        contract_steward_plugin_id=MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MEMORY_OBSERVE_CONTRACT_ID,
        contract_digest=MEMORY_OBSERVE_CONTRACT_DIGEST,
        **{
            name: getattr(read_binding, name)
            for name in (
                "provider_plugin_id",
                "plugin_version",
                "activated_manifest_digest",
                "runtime_artifact_revision",
                "activation_event_id",
                "operation_binding_digest",
                "migrations",
            )
        },
    )
    binding = seal_existing_memory_provider_database(
        app_home=current.app_home, binding=writer_binding
    )
    entered, release = threading.Event(), threading.Event()
    errors, snapshots = [], []

    def write():
        try:
            controller = SQLiteMemoryProviderDatabaseController(binding=binding)

            def hold(database):
                database.execute(
                    "INSERT INTO memory_items (item_key, item_text) VALUES (?, ?)",
                    ("pending", "synthetic uncommitted item"),
                )
                entered.set()
                if not release.wait(4):
                    raise AssertionError("Recall did not release fixture writer")

            controller.with_transaction(hold)
            snapshots.append(controller.freeze_and_revoke())
        except BaseException as error:
            errors.append(error)
            entered.set()

    thread = threading.Thread(target=write)
    thread.start()
    try:
        test.assertTrue(entered.wait(2))
        test.assertEqual(errors, [])
        path = plugin_database_path(current.app_home, plugin_id=fixture.MEMORY_PROVIDER_PLUGIN_ID)
        test.assertTrue(path.with_name(path.name + "-journal").exists())
        yield
    finally:
        release.set()
        thread.join(5)
        test.assertFalse(thread.is_alive())
        test.assertEqual(errors, [])
        test.assertEqual(len(snapshots), 1)
        test.assertFalse(snapshots[0].outcome_unknown)
        test.assertEqual(snapshots[0].sessions[0].outcome.value, "known_committed")
