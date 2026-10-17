"""Profile custody must reach selected corpus state without generic-route fallback."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_databases.profile_database_facets import (
    _open_memory_profile_operation_database_facet,
    _prepare_memory_observe_profile_database_facet,
    _prepare_memory_recall_profile_database_facet,
)
from branespace.app.services.memory.provider_databases.corpus_binding import (
    observe_corpus_binding,
    recall_corpus_binding,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionOutcome as Outcome,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import plugin_database_path
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from tests.integration.memory.profile_data.operation_facets.memory_profile_operation_database_facet_support import (
    _claim_observe_lane,
    _claim_recall_lane,
    _release_and_stop,
    _set_exact_authority,
)
from tests.support.memory.profiles.profile_coordination import _build_join_fixture


class SelectedMemoryProfileTests(unittest.TestCase):
    def fixture(self, kind):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        joined = _build_join_fixture(
            root,
            recall_count=int(kind == "recall"),
            observe_count=int(kind == "observe"),
            with_memory_provider_databases=True,
        )
        claim = _claim_observe_lane if kind == "observe" else _claim_recall_lane
        owner, other, custody, lane = claim(joined)
        self.addCleanup(_release_and_stop, joined, owner=owner, other=other, custody=custody)
        participant = lane.participant
        private = plugin_database_path(
            joined.fixture.memory.app_home, plugin_id=participant.provider.provider_plugin_id
        )
        self.assertFalse(private.exists())
        prepare = (
            _prepare_memory_observe_profile_database_facet
            if kind == "observe"
            else _prepare_memory_recall_profile_database_facet
        )
        prepared = prepare(prepared_owner=owner, lane_custody=custody, admitted_lane=lane)
        envelope = _seal_memory_observe_envelope(
            text_inputs=("Synthetic profile fact",), causal_exclusion_id=str(uuid4())
        )
        binding = (
            observe_corpus_binding(participant, envelope, None)
            if kind == "observe"
            else recall_corpus_binding(participant, str(uuid4()), None)
        )
        return joined, participant, private, prepared, envelope, binding

    def test_profile_write_commits_selected_receipt_with_existing_custody(self):
        joined, _participant, private, prepared, envelope, binding = self.fixture("observe")
        with _open_memory_profile_operation_database_facet(
            prepared, corpus_binding=binding
        ) as operation:

            def decline(view):
                view.reserve()
                return view.decline()

            receipt = operation.provider_context.with_transaction(decline)
        self.assertEqual(receipt.disposition, "declined")
        self.assertEqual(operation.snapshot.sessions[0].outcome, Outcome.KNOWN_COMMITTED)
        provider = select_core_storage(joined.fixture.memory.app_home).conversation_storage()
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.memory_corpus.read_receipt(
                    owner=binding.owner, observation_id=envelope.observation_id
                ),
                receipt,
            )
        self.assertFalse(private.exists())

    def test_profile_read_and_authority_revocation_use_exact_lane(self):
        joined, participant, private, prepared, _envelope, binding = self.fixture("recall")
        with _open_memory_profile_operation_database_facet(
            prepared, corpus_binding=binding
        ) as operation:
            self.assertIsNone(
                operation.provider_context.with_transaction(lambda view: view.snapshot()).generation
            )
            _set_exact_authority(joined, participant, active=False)
            with self.assertRaises(RuntimeError):
                operation.provider_context.with_transaction(
                    lambda view: self.fail("Revoked callback must not run")
                )
        self.assertFalse(private.exists())

    def test_substituted_corpus_coordinates_do_not_consume_profile_custody(self):
        _joined, _participant, private, prepared, _envelope, binding = self.fixture("recall")
        for changed in (
            replace(binding, owner=MemoryCorpusOwner(binding.owner.plugin_id, "other-scope")),
            replace(
                binding, owner=MemoryCorpusOwner("other-plugin", binding.owner.memory_scope_id)
            ),
            replace(binding, operation_binding_digest="sha256:" + "0" * 64),
        ):
            with (
                self.subTest(binding=changed),
                self.assertRaises(RuntimeError),
                _open_memory_profile_operation_database_facet(prepared, corpus_binding=changed),
            ):
                self.fail("Substituted coordinates must not open a corpus")
        with _open_memory_profile_operation_database_facet(
            prepared, corpus_binding=binding
        ) as operation:
            self.assertIsNone(
                operation.provider_context.with_transaction(lambda view: view.snapshot()).generation
            )
        self.assertFalse(private.exists())
