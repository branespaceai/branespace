"""Selected-store state through mounted runtime admission, permissions and handlers."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_observe_authority,
    grant_memory_recall_authority,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_coordination.active_generation.participant_materialization import (
    _materialize_memory_observe_participant,
    _materialize_memory_recall_participant,
)
from branespace.app.services.memory.operation_invocations.observe_execution import (
    _invoke_memory_observe_participant,
)
from branespace.app.services.memory.operation_invocations.recall_execution import (
    _invoke_memory_recall_participant,
)
from branespace.app.services.models.embedding.authority_commands import (
    grant_model_embedding_authority,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import plugin_database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from tests.support.memory.providers import plugin as pins
from tests.support.memory.providers.selected_corpus import build_fixture


class SelectedMemoryRuntimeTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fixture = build_fixture(self, root)
        self.provider = select_core_storage(self.fixture.app_home).conversation_storage()
        self.owner = MemoryCorpusOwner(pins.MEMORY_PLUGIN_ID, pins.EMPTY_SCOPE_ID)
        self.private_path = plugin_database_path(
            self.fixture.app_home, plugin_id=pins.MEMORY_PLUGIN_ID
        )
        # This old fixture still stages an inert SQL migration. Removing its
        # disposable file proves admission/handlers no longer depend on it.
        self.private_path.unlink()

    def materialize(self, kind):
        selection = getattr(pins, "_" + kind + "_selection")(pins.EMPTY_SCOPE_ID)
        selection = replace(
            selection,
            policy=MemoryPolicyProfile("agent.memory_policy.persistence_admitted.v1"),
            limits=MemoryLimitsProfile("agent.memory_limits.bounded.v1"),
        )
        fn = (
            _materialize_memory_observe_participant
            if kind == "observe"
            else _materialize_memory_recall_participant
        )
        return fn(
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            caller_plugin_id=pins.CALLER_PLUGIN_ID,
            selection=selection,
            operation_nonce=str(uuid4()),
        )

    def grant(self, participant, kind):
        fn = grant_memory_observe_authority if kind == "observe" else grant_memory_recall_authority
        fn(
            storage_provider=self.provider,
            home=self.fixture.app_home,
            caller_plugin_id=pins.CALLER_PLUGIN_ID,
            selection=participant.participant.selection,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(self.fixture.source_root,),
        )

    def grant_embedding(self):
        grant_model_embedding_authority(
            storage_provider=self.provider,
            home=self.fixture.app_home,
            caller_plugin_id=pins.MEMORY_PLUGIN_ID,
            provider_id=pins.EMBEDDING_PROVIDER_ID,
            model_id=pins.EMBEDDING_MODEL_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(self.fixture.source_root,),
            actor_id="test-user",
        )

    def observe(self, materialized, text):
        envelope = _seal_memory_observe_envelope(
            text_inputs=(text,), causal_exclusion_id=str(uuid4())
        )
        result = _invoke_memory_observe_participant(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            participant=materialized,
            envelope=envelope,
            operation_id=materialized.operation_nonce,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            vault=None,
            revalidate_outer_flow=lambda: None,
        )
        return result, envelope

    def test_declined_observation_uses_selected_database_without_private_file(self):
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        result, envelope = self.observe(participant, "decline")
        self.assertEqual(result.invocation_state, "succeeded")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            receipt = session.memory_corpus.read_receipt(
                owner=self.owner, observation_id=envelope.observation_id
            )
            self.assertEqual(receipt.disposition, "declined")
        self.assertFalse(self.private_path.exists())

    def test_retention_then_active_pin_and_recall_through_mounted_runtime(self):
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        self.grant_embedding()
        result, _ = self.observe(participant, "Synthetic mounted Memory fact")
        self.assertEqual(result.invocation_state, "succeeded")
        recall = self.materialize("recall")
        self.grant(recall, "recall")
        result = _invoke_memory_recall_participant(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            participant=recall,
            text_inputs=("Synthetic query",),
            operation_id=recall.operation_nonce,
            parent_operation_id=str(uuid4()),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            vault=None,
            revalidate_outer_flow=lambda: None,
        )
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(
            result.response.payload["items"][0]["text"], "Synthetic mounted Memory fact"
        )
        self.assertFalse(self.private_path.exists())

    def test_missing_memory_permission_creates_no_corpus_receipt(self):
        participant = self.materialize("observe")
        result, envelope = self.observe(participant, "Synthetic unauthorized fact")
        self.assertEqual(result.invocation_state, "authority_denied")
        self.assertIsNone(result.response)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.memory_corpus.read_receipt(
                    owner=self.owner, observation_id=envelope.observation_id
                )
            )
        self.assertFalse(self.private_path.exists())
