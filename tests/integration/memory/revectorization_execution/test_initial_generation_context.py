"""Actual Observe contexts reject unbound native preparation before maintenance."""

import os
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.memory.operation_invocations.initial_generation import (
    InitialMemoryPreparation,
)
from tests.integration.memory.provider_database import test_selected_actual_plugin as installed
from tests.integration.relevance.storage.fixture import SQLiteVectorFixture


@unittest.skipUnless(
    os.environ.get("BRANESPACE_MEMORY_PLUGIN_SOURCE"), "Memory plugin source not configured"
)
class InitialGenerationContextTests(SQLiteVectorFixture, unittest.TestCase):
    initialize_plugin = installed.InstalledMemoryContract.initialize_plugin
    materialize = installed.InstalledMemoryContract.materialize
    grant = installed.InstalledMemoryContract.grant
    invoke = installed.InstalledMemoryContract.invoke

    def setUp(self):
        super().setUp()
        self.maintenance = Mock(side_effect=AssertionError("maintenance must not be reached"))
        self.native_vector_layouts = SimpleNamespace(prepare_initial_layout=self.maintenance)
        self.initialize_plugin()

    def assert_rejected(self, replacement):
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        with patch.object(
            InitialMemoryPreparation, "prepare", autospec=True, side_effect=replacement
        ) as preparation:
            result, envelope = self.invoke(participant, "observe")
        # Observe has already committed its reservation. Preserve its existing
        # uncertain-outcome classification while proving that nothing is published.
        self.assertEqual(result.invocation_state, "outcome_unknown", result)
        preparation.assert_called_once()
        self.maintenance.assert_not_called()
        self.assertEqual(len((self.home / "embedding-calls.log").read_text().splitlines()), 1)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.memory_corpus.snapshot(owner=self.owner).generation)
            self.assertEqual(
                session.memory_corpus.read_receipt(
                    owner=self.owner, observation_id=envelope.observation_id
                ).disposition,
                "reserved",
            )

    def test_same_dimension_foreign_model_cannot_prepare(self):
        original = InitialMemoryPreparation.prepare

        def foreign(preparation, controller, *, generation):
            space = generation.vector_space
            substituted = replace(space, payload={**space.payload, "model_id": "different"})
            return original(
                preparation, controller, generation=replace(generation, vector_space=substituted)
            )

        self.assert_rejected(foreign)

    def test_preparation_inside_content_transaction_is_rejected(self):
        original = InitialMemoryPreparation.prepare

        def nested(preparation, controller, *, generation):
            return controller._with_transaction(
                args=(lambda _database: original(preparation, controller, generation=generation),),
                kwargs={},
            )

        self.assert_rejected(nested)

    def test_missing_preparation_cannot_confirm_native_generation(self):
        self.assert_rejected(lambda _preparation, _controller, **_kwargs: None)
