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
from branespace.app.services.agents.tools.preparation import model as model_preparation
from branespace.app.services.agents.tools.preparation import profile as preparation
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileUnavailable,
    prepare_function_tool_profile,
    warm_function_tool_profile_configuration,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture


class FunctionToolProfileConfigurationTests(unittest.TestCase):
    def arranged(self, *, native=True, initialize_model_session=False):
        case = fixture.FunctionToolProfilePreparationTests()
        self.addCleanup(case.doCleanups)
        return case, case.harness(native=native, initialize_model_session=initialize_model_session)

    def test_foreign_thread_may_inspect_metadata_but_cannot_use_live_profile(self):
        case, harness = self.arranged(native=False)
        profile = prepare_function_tool_profile(**case.arguments(harness))
        before = harness.events.list_events()

        def inspect():
            profile._require_configuration_metadata_current()
            with self.assertRaises(FunctionToolProfileUnavailable):
                profile.require_current()

        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(inspect).result(timeout=10)
        profile.require_current()
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_cancellation_metadata_inspection_rejects_forged_and_stale_profile(self):
        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
        forged = prepare_function_tool_profile(**arguments)
        original = prepare_function_tool_profile(**arguments)
        object.__setattr__(
            forged.record, "document", replace(forged.record.document, display_name="forged")
        )
        with ThreadPoolExecutor(max_workers=1) as executor:
            with self.assertRaises(FunctionToolProfileUnavailable):
                executor.submit(forged._require_configuration_metadata_current).result(timeout=10)
            executor.submit(original._require_configuration_metadata_current).result(timeout=10)
            case.replace_worker_settings(harness, original.agent.caller_activation)
            with self.assertRaises(FunctionToolProfileUnavailable):
                executor.submit(original._require_configuration_metadata_current).result(timeout=10)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_warm_profile_materializes_distinct_consumers_without_repeating_options(self):
        case, harness = self.arranged()
        before = harness.events.list_events()
        arguments = case.arguments(harness)
        with patch.object(
            preparation, "_compile_configuration", wraps=preparation._compile_configuration
        ) as compile_config:
            warm_function_tool_profile_configuration(**arguments)
            first = prepare_function_tool_profile(**arguments)
            second = prepare_function_tool_profile(**arguments)
            self.assertIsNot(first.record, second.record)
            self.assertIsNot(first.agent, second.agent)
            self.assertIsNot(first.agent.model, second.agent.model)
            self.assertIs(first.agent.model.handler, second.agent.model.handler)
            self.assertIs(first.agent.worker_recipe, second.agent.worker_recipe)
            with (
                patch.object(
                    preparation, "prepare_function_tool_model", side_effect=AssertionError
                ),
                patch.object(
                    preparation, "prepare_function_tool_agent", side_effect=AssertionError
                ),
                patch.object(preparation, "_native", side_effect=AssertionError),
                patch.object(preparation, "_projections", side_effect=AssertionError),
            ):
                for _ in range(17):
                    first.require_current()
                second.require_current()
            self.assertEqual(compile_config.call_count, 1)
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_warm_preparation_validates_candidate_in_its_own_single_read(self):
        from branespace.data_layer.common.transactions.connections import StorageVisitCounter

        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
        configuration = warm_function_tool_profile_configuration(**arguments)
        before = harness.events.list_events()
        visits = StorageVisitCounter()
        with (
            patch.object(
                configuration.lease._owner._tracker,
                "changes_since",
                side_effect=AssertionError("standalone currentness read"),
            ),
            visits.capture(),
        ):
            profile = prepare_function_tool_profile(**arguments)
        self.assertIs(profile._configuration, configuration)
        self.assertEqual(visits.snapshot()["visits"], 1)
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])

    def test_changed_candidate_rebuilds_after_its_validation_read_closes(self):
        from contextlib import contextmanager

        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
        old = prepare_function_tool_profile(**arguments)
        case.replace_worker_settings(harness, old.agent.caller_activation)
        active = 0
        provider = old.agent.generation._publication_metadata.storage_provider
        original_read = type(provider).phase_session
        tracker = old._configuration.lease._owner._tracker
        original_observe = tracker.changes_since
        observations = []

        @contextmanager
        def read(owner, *args, **kwargs):
            nonlocal active
            with original_read(owner, *args, **kwargs) as session:
                active += 1
                try:
                    yield session
                finally:
                    active -= 1

        def observe(*args, **kwargs):
            self.assertEqual(active, 0)
            observations.append(True)
            return original_observe(*args, **kwargs)

        with (
            patch.object(type(provider), "phase_session", read),
            patch.object(tracker, "changes_since", observe),
        ):
            current = prepare_function_tool_profile(**arguments)
        self.assertNotEqual(current.worker_settings, old.worker_settings)
        self.assertTrue(observations)
        with self.assertRaises(FunctionToolProfileUnavailable):
            old.require_current()
        current.require_current()
        self.assertEqual(harness.requests(), [])

    def test_mutated_consumer_cannot_change_cached_configuration_or_another_consumer(self):
        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
        first = prepare_function_tool_profile(**arguments)
        second = prepare_function_tool_profile(**arguments)
        original = first.record.document
        object.__setattr__(first.record, "document", replace(original, display_name="forged"))
        with self.assertRaises(FunctionToolProfileUnavailable):
            first.require_current()
        second.require_current()
        third = prepare_function_tool_profile(**arguments)
        self.assertEqual(third.record.document, original)
        third.require_current()
        self.assertEqual(harness.requests(), [])

    def test_worker_settings_change_invalidates_existing_configuration_without_resurrection(self):
        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
        old = prepare_function_tool_profile(**arguments)
        activation = old.agent.caller_activation
        for _ in range(2):
            case.replace_worker_settings(harness, activation)
            with self.assertRaises(FunctionToolProfileUnavailable):
                old.require_current()
            current = prepare_function_tool_profile(**arguments)
            current.require_current()
            self.assertNotEqual(current.worker_settings, old.worker_settings)
        self.assertEqual(harness.requests(), [])

    def test_cached_metadata_uses_one_fresh_observation_after_pure_comparison(self):
        case, harness = self.arranged(native=False)
        profile = prepare_function_tool_profile(**case.arguments(harness))
        configuration = profile._configuration
        tracker = configuration.lease._owner._tracker
        with patch.object(tracker, "changes_since", wraps=tracker.changes_since) as read:
            configuration.require_profile(profile)
        self.assertEqual(read.call_count, 1)

        metadata_type = type(configuration.metadata)
        compare = metadata_type.require_matches

        def change_after_comparison(metadata, *values):
            compare(metadata, *values)
            case.replace_worker_settings(harness, profile.agent.caller_activation)

        with (
            patch.object(metadata_type, "require_matches", change_after_comparison),
            self.assertRaises(FunctionToolProfileUnavailable),
        ):
            profile._require_configuration_current()
        with self.assertRaises(FunctionToolProfileUnavailable):
            profile._require_configuration_current()
        self.assertEqual(harness.requests(), [])

    def test_detached_observation_checks_metadata_and_committed_changes_without_nested_reads(self):
        case, harness = self.arranged(native=False)
        profile = prepare_function_tool_profile(**case.arguments(harness))
        tracker = profile._configuration.lease._owner._tracker
        with patch.object(tracker, "changes_since", side_effect=AssertionError("nested read")):
            observation = profile._capture_configuration_observation()
        changes = tracker.changes_since(observation.cursor)
        with patch.object(tracker, "changes_since", side_effect=AssertionError("nested read")):
            profile._reconcile_configuration_observation(observation, changes)

        observation = profile._capture_configuration_observation()
        case.replace_worker_settings(harness, profile.agent.caller_activation)
        changes = tracker.changes_since(observation.cursor)
        with self.assertRaises(FunctionToolProfileUnavailable):
            profile._reconcile_configuration_observation(observation, changes)
        with self.assertRaises(FunctionToolProfileUnavailable):
            profile._capture_configuration_observation()

    def test_owned_profile_observation_reads_once_and_preserves_local_custody(self):
        case, harness = self.arranged(native=False)
        profile = prepare_function_tool_profile(**case.arguments(harness))
        publication = profile.agent.generation._publication_metadata
        provider = publication.storage_provider
        index = profile._configuration.lease._owner
        for readonly in (True, False):
            with (
                self.subTest(readonly=readonly),
                provider.phase_session(
                    readonly=readonly,
                    expected_history=publication.history,
                ) as owner,
            ):
                operation = owner.admitted_read() if readonly else owner.admitted_transaction()
                with operation as acquired:
                    session, scope = acquired[0], None if readonly else acquired[1]
                    before = index._cursor
                    with (
                        patch.object(
                            index._tracker,
                            "changes_since",
                            side_effect=AssertionError("nested read"),
                        ),
                        patch.object(
                            session.preparation_changes,
                            "read",
                            wraps=session.preparation_changes.read,
                        ) as read,
                        profile._configuration_in_storage(session, scope=scope),
                    ):
                        self.assertEqual(index._cursor, before)
                    self.assertEqual(read.call_count, 1)
                    self.assertEqual(index._cursor, before)
        with (
            provider.phase_session(readonly=True, expected_history=publication.history) as owner,
            owner.admitted_read() as (session, _),
            self.assertRaises(FunctionToolProfileUnavailable),
            profile._configuration_in_storage(session, scope=None),
        ):
            object.__setattr__(
                profile.record, "document", replace(profile.record.document, display_name="forged")
            )

    def test_open_snapshot_keeps_valid_configuration_when_another_reader_advances_index(self):
        case, harness = self.arranged(native=False)
        # Permit a writer to commit while this disposable reader retains its
        # snapshot, matching the overlapping native Oracle phases.
        self.assertEqual(harness.connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        profile = prepare_function_tool_profile(**case.arguments(harness))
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

    def test_provisional_profile_change_denies_operation_without_retaining_rolled_back_frontier(
        self,
    ):
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
        )

        case, harness = self.arranged(native=False)
        profile = prepare_function_tool_profile(**case.arguments(harness))
        publication = profile.agent.generation._publication_metadata
        index = profile._configuration.lease._owner
        before = index._cursor
        with (
            self.assertRaises(FunctionToolProfileUnavailable),
            publication.storage_provider.phase_session(
                expected_history=publication.history
            ) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            session.events.append_in_current_transaction(
                scope=scope,
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                actor_id=None,
                payload={"preset_id": profile.record.preset_id, "revision": "provisional"},
            )
            with profile._configuration_in_storage(session, scope=scope):
                self.fail("Changed profile must not enter the operation.")
        self.assertEqual(index._cursor, before)
        profile.require_current()

    def test_detached_consumer_mutation_is_rejected_without_poisoning_another_consumer(self):
        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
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

    def test_new_consumer_resolves_computer_selection_again_before_reusing_configuration(self):
        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
        prepare_function_tool_profile(**arguments)
        catalog_type = type(harness.mounted.computer_resources)
        with (
            patch.object(
                catalog_type,
                "resolve_current_resource_reference_for_selection",
                side_effect=ValueError("resource unavailable"),
            ),
            self.assertRaises(FunctionToolProfileUnavailable),
        ):
            prepare_function_tool_profile(**arguments)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_oversize_metadata_keeps_consumer_witness_without_global_retention(self):
        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
        with patch.object(
            preparation,
            "capture_profile_metadata",
            side_effect=preparation._ProfileMetadataCacheIneligible,
        ):
            config = warm_function_tool_profile_configuration(**arguments)
        self.assertFalse(config.cacheable)
        before = harness.events.list_events()
        with patch.object(
            preparation, "_configuration_values", wraps=preparation._configuration_values
        ) as compile_values:
            first = prepare_function_tool_profile(**arguments)
            second = prepare_function_tool_profile(**arguments)
            self.assertIsNot(first.record, second.record)
            self.assertIsNot(first.agent.model, second.agent.model)
            prior = compile_values.call_count
            first.require_current()
            self.assertEqual(compile_values.call_count, prior)
        object.__setattr__(
            first.record, "document", replace(first.record.document, display_name="forged")
        )
        with self.assertRaises(FunctionToolProfileUnavailable):
            first.require_current()
        second.require_current()
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])

    def test_uncached_profile_observation_never_reenters_preparation_inside_storage(self):
        case, harness = self.arranged(native=False)
        arguments = case.arguments(harness)
        with patch.object(
            preparation,
            "capture_profile_metadata",
            side_effect=preparation._ProfileMetadataCacheIneligible,
        ):
            configuration = warm_function_tool_profile_configuration(**arguments)
        self.assertFalse(configuration.cacheable)
        profile = prepare_function_tool_profile(**arguments)
        publication = profile.agent.generation._publication_metadata
        with (
            publication.storage_provider.phase_session(
                readonly=True,
                expected_history=publication.history,
            ) as owner,
            owner.admitted_read() as (session, _),
            patch.object(
                preparation,
                "_configuration_values",
                side_effect=AssertionError("provider preparation inside owned storage"),
            ),
            profile._configuration_in_storage(session, scope=None),
        ):
            self.assertIs(profile._configuration, configuration)

    def test_borrowed_lease_cannot_authorize_foreign_configuration_metadata(self):
        case, harness = self.arranged(native=False)
        original = prepare_function_tool_profile(**case.arguments(harness))
        calls = []

        class ForeignMetadata:
            def require_matches(self, *args):
                calls.append("called")

        real = original._configuration
        forged = preparation._PreparedFunctionToolConfiguration(
            ForeignMetadata(), real.dependency_keys, real.lease
        )
        with self.assertRaises(AttributeError):
            object.__setattr__(real, "metadata", ForeignMetadata())
        with self.assertRaises(FunctionToolProfileUnavailable):
            replace(original, _configuration=forged).require_current()
        original.require_current()
        self.assertEqual(calls, [])

    def bound_model(self):
        case, harness = self.arranged(native=False, initialize_model_session=True)
        profile = prepare_function_tool_profile(**case.arguments(harness))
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
        return case, harness, profile, arguments

    def test_bound_model_reuses_profile_metadata_through_two_actual_model_moves(self):
        _, harness, _, _ = self.bound_model()
        with patch.object(
            model_preparation,
            "resolve_model_provider_option",
            side_effect=AssertionError("Provider metadata callback ran inside model currentness"),
        ) as options:
            with harness.run_storage.read("fixture_model_currentness") as phase:
                harness.bound.require_current(phase)
            harness.invoke()
            harness.invoke()
        self.assertEqual(options.call_count, 0)
        self.assertEqual(len(harness.requests()), 2)

    def test_bound_model_rejects_a_different_profile_consumer_even_with_equal_metadata(self):
        case, harness, _, arguments = self.bound_model()
        other = prepare_function_tool_profile(**case.arguments(harness))
        for changed in (
            {"configured_profile": other},
            {"prepared": replace(arguments["prepared"])},
            {"document": replace(arguments["document"])},
        ):
            with self.subTest(fields=tuple(changed)), self.assertRaises(ValueError):
                _BoundFunctionToolModel(**(arguments | changed))
        self.assertEqual(harness.requests(), [])

    def test_bound_model_rejects_mutated_handler_and_profile_before_any_move(self):
        _, harness, profile, _ = self.bound_model()
        handler = profile.agent.model.handler
        document = profile.record.document
        for target, field, changed, original in (
            (profile.agent.model, "handler", replace(handler), handler),
            (profile.record, "document", replace(document, display_name="forged"), document),
            (
                profile.agent.model,
                "model_options_observation_digest",
                "sha256:" + "f" * 64,
                profile.agent.model.model_options_observation_digest,
            ),
        ):
            with self.subTest(field=field):
                object.__setattr__(target, field, changed)
                try:
                    with (
                        self.assertRaises(model_preparation.FunctionToolModelUnavailable),
                        harness.run_storage.read("fixture_model_currentness") as phase,
                    ):
                        harness.bound.require_current(phase)
                finally:
                    object.__setattr__(target, field, original)
                with harness.run_storage.read("fixture_model_currentness") as phase:
                    harness.bound.require_current(phase)
        object.__setattr__(profile.agent.model, "handler", replace(handler))
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id), ())

    def test_bound_model_does_not_resurrect_after_committed_profile_change_back(self):
        case, harness, profile, _ = self.bound_model()
        original_name = profile.record.document.display_name
        case.replace_profile(harness, display_name="temporary")
        case.replace_profile(harness, display_name=original_name)
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id), ())

    def test_bound_model_rejects_replaced_mounted_route_before_any_move(self):
        _, harness, profile, _ = self.bound_model()
        generation = profile.agent.generation
        handlers = generation.provider_handlers
        object.__setattr__(
            generation,
            "provider_handlers",
            tuple(
                replace(item) if item is profile.agent.model.handler else item for item in handlers
            ),
        )
        self.addCleanup(lambda: object.__setattr__(generation, "provider_handlers", handlers))
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id), ())

    def test_bound_model_rechecks_grants_after_private_transcript_release(self):
        _, harness, _, _ = self.bound_model()
        release = harness.custody.release_for_model

        def revoke_after_release(*args, **kwargs):
            value = release(*args, **kwargs)
            harness.revoke_model()
            return value

        with (
            patch.object(harness.custody, "release_for_model", side_effect=revoke_after_release),
            self.assertRaises(SequentialAgentModelCallbackUnavailable),
        ):
            harness.invoke()
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id)[0].state.value, "failed")

    def test_bound_model_rejects_closed_runtime_before_creating_a_move(self):
        _, harness, _, _ = self.bound_model()
        asyncio.run(harness.mounted.stop())
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id), ())
