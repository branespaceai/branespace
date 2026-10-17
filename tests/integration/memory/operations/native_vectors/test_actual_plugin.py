"""Actual first-party plugin Observe, native preparation, remount and Recall."""

import asyncio
import os
import unittest
from unittest.mock import patch

from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.memory.operation_authority.authority_checks import (
    _inspect_current_memory_observe_authority,
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_authority.authority_commands import (
    revoke_memory_observe_authority,
)
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.models import native_vector_provisioning as steps
from branespace.data_layer.postgresql.substrate.memory_corpus import PostgreSQLMemoryCorpusStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.integration.memory.operations.native_vectors.postgresql_fixture import (
    PostgreSQLMemoryFixture,
)
from tests.integration.memory.provider_database import test_selected_actual_plugin as installed
from tests.support.memory.providers.installed import PROPOSITION, source


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_MEMORY_PLUGIN_SOURCE"),
    "PostgreSQL and actual Memory plugin required",
)
class PostgreSQLInitialMemoryPluginTests(PostgreSQLMemoryFixture, unittest.TestCase):
    initialize_plugin = installed.InstalledMemoryContract.initialize_plugin
    materialize = installed.InstalledMemoryContract.materialize
    grant = installed.InstalledMemoryContract.grant
    invoke = installed.InstalledMemoryContract.invoke
    assert_no_sidecar = installed.InstalledMemoryContract.assert_no_sidecar

    def setUp(self):
        super().setUp()
        self.native_vector_layouts = self.provisioner
        self.initialize_plugin()

    def test_first_retention_prepares_native_index_before_publication_and_recall(self):
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        original = self.native_vector_layouts.prepare_initial_layout

        def prepare(request):
            self.assertEqual(request.owner, self.owner)
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                self.assertIsNone(session.memory_corpus.snapshot(owner=self.owner).generation)
                self.assertEqual(
                    session.memory_corpus.read_receipt(
                        owner=self.owner, observation_id=request.observation.observation_id
                    ).disposition,
                    "reserved",
                )
            return original(request)

        with patch.object(
            self.native_vector_layouts, "prepare_initial_layout", side_effect=prepare
        ) as preparation:
            result, envelope = self.invoke(participant, "observe")
        self.assertEqual(result.invocation_state, "succeeded", result)
        preparation.assert_called_once()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            snapshot = session.memory_corpus.snapshot(owner=self.owner)
            receipt = session.memory_corpus.read_receipt(
                owner=self.owner, observation_id=envelope.observation_id
            )
            self.assertEqual(receipt.disposition, "retained")
            self.assertEqual(receipt.generation_pin, snapshot.generation.generation_pin)
        with open_connection(self.operator) as connection:
            completed = connection.execute(
                "SELECT step,completion_event_id FROM memory_initial_vector_steps"
            ).fetchall()
        self.assertEqual(len(completed), 3)
        self.assertTrue(all(v["completion_event_id"] for v in completed))
        asyncio.run(self.mounted.stop())
        self.mounted = load_and_mount_plugin_runtime(
            home=self.home,
            plugin_source_roots=(self.source_root,),
            storage_provider=self.provider,
            memory_native_vector_layouts=self.native_vector_layouts,
        )
        self.assertIs(
            self.mounted.loading_result._publication_metadata.memory_native_vector_layouts,
            self.native_vector_layouts,
        )
        recall = self.materialize("recall")
        self.grant(recall, "recall")
        search = PostgreSQLMemoryCorpusStore.search_native
        calls = []

        def query(store, **request):
            calls.append(request)
            return search(store, **request)

        with patch.object(PostgreSQLMemoryCorpusStore, "search_native", query):
            result = self.invoke(recall, "recall")
        self.assertEqual(result.invocation_state, "succeeded", result)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result.response.payload["items"][0]["text"], PROPOSITION)
        # Subsequent observations stay on the active native generation; they
        # perform no second schema operation or model-space selection.
        next_observation = self.materialize("observe")
        self.grant(next_observation, "observe")
        with patch.object(
            self.native_vector_layouts,
            "prepare_initial_layout",
            side_effect=AssertionError("unexpected DDL"),
        ):
            result, _envelope = self.invoke(next_observation, "observe")
        self.assertEqual(result.invocation_state, "succeeded", result)
        self.assert_no_sidecar()

    def assert_unpublished(self, envelope):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.memory_corpus.snapshot(owner=self.owner).generation)
            self.assertEqual(
                session.memory_corpus.read_receipt(
                    owner=self.owner, observation_id=envelope.observation_id
                ).disposition,
                "reserved",
            )
        self.assertEqual(len((self.home / "embedding-calls.log").read_text().splitlines()), 1)
        self.assert_no_sidecar()

    def test_revocation_after_index_preparation_blocks_first_publication(self):
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        original = self.native_vector_layouts.prepare_initial_layout

        def revoke_after_preparation(request):
            receipt = original(request)
            revoke_memory_observe_authority(
                storage_provider=self.provider,
                home=self.home,
                caller_plugin_id=source.CALLER_PLUGIN_ID,
                selection=participant.participant.selection,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(self.source_root,),
            )
            self.assertIs(
                _inspect_current_memory_observe_authority(
                    app_home=self.home,
                    participant=participant.participant,
                    runtime_snapshot=self.mounted.loading_result,
                ),
                _MemoryOperationAuthorityInspectionState.DENIED,
            )
            return receipt

        with patch.object(
            self.native_vector_layouts,
            "prepare_initial_layout",
            side_effect=revoke_after_preparation,
        ) as preparation:
            result, envelope = self.invoke(participant, "observe")
        # The reservation was committed before revocation; do not weaken the
        # existing Observe uncertain-outcome rule or replay this operation.
        self.assertEqual(result.invocation_state, "outcome_unknown", result)
        preparation.assert_called_once()
        self.assert_unpublished(envelope)

    def test_lost_index_ack_retains_unknown_without_replay_or_publication(self):
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        ddl = []

        def lose(connection, statement):
            ddl.append(statement.as_string(connection))
            result = connection.execute(statement)
            if statement.as_string(connection).startswith("CREATE INDEX"):
                raise TimeoutError("synthetic lost index acknowledgement")
            return result

        with patch.object(steps, "execute_ddl", side_effect=lose):
            result, envelope = self.invoke(participant, "observe")
        self.assertEqual(result.invocation_state, "outcome_unknown", result)
        self.assertEqual(len(ddl), 3)
        self.assertEqual(sum(v.startswith("CREATE INDEX") for v in ddl), 1)
        with open_connection(self.operator) as connection:
            pending = connection.execute(
                "SELECT completion_event_id FROM memory_initial_vector_steps WHERE step='index'"
            ).fetchall()
        self.assertEqual(pending, [{"completion_event_id": None}])
        self.assert_unpublished(envelope)
