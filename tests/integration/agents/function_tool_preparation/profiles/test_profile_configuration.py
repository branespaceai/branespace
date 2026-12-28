"""Saved configuration reuse retains current authority and per-consumer custody."""

from __future__ import annotations

import asyncio
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackUnavailable,
)
from branespace.app.services.agents.tools.execution.model import _BoundFunctionToolModel
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileUnavailable,
    prepare_function_tool_profile,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture


class FunctionToolProfileConfigurationTests(unittest.TestCase):
    harness = fixture.FunctionToolProfilePreparationTests.harness
    arguments = fixture.FunctionToolProfilePreparationTests.arguments
    prepared_profile = fixture.FunctionToolProfilePreparationTests.prepared_profile
    assert_no_effects = fixture.FunctionToolProfilePreparationTests.assert_no_effects
    replace_profile = fixture.FunctionToolProfilePreparationTests.replace_profile
    replace_worker_settings = staticmethod(
        fixture.FunctionToolProfilePreparationTests.replace_worker_settings
    )

    def profile_arguments(self):
        harness = self.harness()
        return harness, self.arguments(harness)

    def test_foreign_thread_may_inspect_metadata_but_cannot_use_live_profile(self):
        harness, profile = self.prepared_profile()
        before = harness.events.list_events()

        def inspect():
            profile._require_configuration_metadata_current()
            with self.assertRaises(FunctionToolProfileUnavailable):
                profile.require_current()

        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(inspect).result(timeout=10)
        profile.require_current()
        self.assert_no_effects(harness, before)

    def test_cancellation_metadata_inspection_rejects_forged_and_stale_profile(self):
        harness, arguments = self.profile_arguments()
        forged = prepare_function_tool_profile(**arguments)
        original = prepare_function_tool_profile(**arguments)
        object.__setattr__(
            forged.record, "document", replace(forged.record.document, display_name="forged")
        )
        with ThreadPoolExecutor(max_workers=1) as executor:
            with self.assertRaises(FunctionToolProfileUnavailable):
                executor.submit(forged._require_configuration_metadata_current).result(timeout=10)
            executor.submit(original._require_configuration_metadata_current).result(timeout=10)
            self.replace_worker_settings(harness, original.agent.caller_activation)
            with self.assertRaises(FunctionToolProfileUnavailable):
                executor.submit(original._require_configuration_metadata_current).result(timeout=10)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_open_snapshot_keeps_valid_configuration_when_another_reader_advances_index(self):
        harness = self.harness()
        # Permit a writer to commit while this disposable reader retains its
        # snapshot, matching the overlapping native Oracle phases.
        self.assertEqual(harness.connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        profile = prepare_function_tool_profile(**self.arguments(harness))
        publication = profile.agent.generation._publication_metadata
        provider, index = publication.storage_provider, profile._configuration.lease._owner

        def advance():
            with (
                provider.phase_session(expected_history=publication.history) as writer,
                writer.admitted_transaction() as (session, scope, _),
            ):
                session.events.append_in_current_transaction(
                    scope=scope,
                    event_type="fixture.unrelated",
                    source="fixture.concurrent",
                    actor_id=None,
                    payload={},
                )
            profile._require_configuration_metadata_current()

        with (
            patch("branespace.data_layer.sqlite.database.manager.DATABASE_JOURNAL_MODE", "WAL"),
            provider.phase_session(readonly=True, expected_history=publication.history) as owner,
            owner.admitted_read() as (session, _),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            snapshot = session.preparation_changes.read().cursor
            executor.submit(advance).result(timeout=5)
            newer = index._cursor
            self.assertGreater(newer.sequence, snapshot.sequence)
            with profile._configuration_in_storage(session, scope=None):
                pass
            self.assertEqual(index._cursor, newer)
        profile.require_current()

    def test_detached_consumer_mutation_is_rejected_without_poisoning_another_consumer(self):
        harness, arguments = self.profile_arguments()
        profile = prepare_function_tool_profile(**arguments)
        other = prepare_function_tool_profile(**arguments)
        observation = profile._capture_configuration_observation()
        changes = profile._configuration.lease._owner._tracker.changes_since(observation.cursor)
        object.__setattr__(
            profile.record, "document", replace(profile.record.document, display_name="forged")
        )
        with self.assertRaises(FunctionToolProfileUnavailable):
            profile._reconcile_configuration_observation(observation, changes)
        other.require_current()
        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            self.assertRaises(FunctionToolProfileUnavailable),
        ):
            executor.submit(other._capture_configuration_observation).result(timeout=10)

    def bound_model(self):
        harness = self.harness(initialize_model_session=True)
        profile = prepare_function_tool_profile(**self.arguments(harness))
        harness.evidence = replace(harness.evidence, runtime=profile.agent.generation)
        arguments = harness.bound_arguments() | {
            "prepared": profile.agent.model,
            "document": profile.record.document,
            "configured_profile": profile,
        }
        harness.bound = _BoundFunctionToolModel(**arguments)
        with harness.bound._storage.read("test.run.initialize") as phase:
            harness.moves = FunctionToolModelMoves(
                phase=phase,
                bound=harness.bound,
                deadline=harness.deadline,
                utc_now=lambda: harness.now,
            )
            self.addCleanup(harness.moves.close)
        return harness, profile, arguments

    def assert_refused_before_move(self, harness):
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id), ())

    def test_bound_model_rejects_closed_runtime_before_creating_a_move(self):
        harness, _, _ = self.bound_model()
        asyncio.run(harness.mounted.stop())
        self.assert_refused_before_move(harness)
