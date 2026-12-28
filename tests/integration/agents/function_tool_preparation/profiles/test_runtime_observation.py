"""Published configuration stays fixed while canonical runtime eligibility remains live."""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.tools.preparation import profile as profile_module
from branespace.app.services.agents.tools.preparation.observations import (
    PreparationObservations,
)
from branespace.app.services.agents.tools.preparation.profile import (
    prepare_function_tool_profile,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _retain_published_runtime_participant,
)
from branespace.data_layer.common.transactions.connections import StorageVisitCounter
from tests.integration.agents.function_tool_preparation.observations.catalog_publication import (
    CatalogPublicationChecks,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture


def _runtime_inputs(profile):
    return dict(
        home=profile.home,
        plugin_source_roots=profile.source_roots,
        runtime_snapshot=profile.agent.generation,
    )


def _participant(harness, inputs, *plugin_ids):
    return _retain_published_runtime_participant(
        **inputs, mounted_runtime=harness.mounted, selected_plugin_ids=plugin_ids
    )


class FunctionToolRuntimeObservationTests(CatalogPublicationChecks, unittest.TestCase):
    arguments = fixture.FunctionToolProfilePreparationTests.arguments
    prepared_profile = fixture.FunctionToolProfilePreparationTests.prepared_profile
    assert_no_effects = fixture.FunctionToolProfilePreparationTests.assert_no_effects

    def harness(self, *, native=True):
        return fixture.FunctionToolProfilePreparationTests.harness(self, native=native)

    def test_unrelated_commit_during_cold_profile_read_allows_web_and_image_roles(self):
        harness = self.harness()
        # Let this disposable store commit while the profile holds its snapshot.
        mode = harness.connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        self.assertEqual(mode, "wal")
        self.enterContext(
            patch("branespace.data_layer.sqlite.database.manager.DATABASE_JOURNAL_MODE", "WAL")
        )
        selected = self.enterContext(select_core_storage(harness.home))
        writer = selected.conversation_storage()
        read_profile = profile_module.read_active_profile
        commits = []

        def background_write():
            with writer.session() as session, session.transaction():
                return session.events.append(
                    event_type="fixture.concurrent", source="fixture", actor_id=None, payload={}
                )

        def read_then_commit(*args, **kwargs):
            record = read_profile(*args, **kwargs)
            if not commits:
                commits.append(executor.submit(background_write).result(timeout=5))
            return record

        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            patch.object(profile_module, "read_active_profile", read_then_commit),
            patch.object(
                profile_module,
                "prepare_function_tool_model",
                wraps=profile_module.prepare_function_tool_model,
            ) as model,
        ):
            prepared = prepare_function_tool_profile(**self.arguments(harness))
            prepared.require_current()
        self.assertEqual(len(commits), 1)
        model.assert_called_once()
        self.assertIsNotNone(prepared.web_search)
        self.assertIsNotNone(prepared.image_generation)
        self.assertEqual(harness.requests(), [])

    def test_real_writer_fences_preparation_before_commit_and_until_settlement(self):
        harness, profile = self.prepared_profile()
        before_commit, commit_allowed, after_commit, settle_allowed = (Event() for _ in range(4))

        with PreparationObservations.for_profile(profile) as owner:
            # Independent selection of this same store must fence the original
            # reader before COMMIT and until cleanup/notification settlement.
            writer_selection = self.enterContext(select_core_storage(harness.home))
            writer_provider = writer_selection.conversation_storage()
            changes, reads = owner.provider.local_changes, []
            self.assertIs(writer_provider.local_changes, changes)

            def read(session):
                reads.append(True)
                return session.events.head_sequence()

            def stage():
                with owner.stage() as current:
                    return current.answer(
                        "fixture_head", dependencies=(), read=read, require_local=lambda _: None
                    )

            original_settle = changes.settle

            def settle(*args, **kwargs):
                after_commit.set()
                if not settle_allowed.wait(5):
                    raise AssertionError("Writer settlement was not released")
                return original_settle(*args, **kwargs)

            def write():
                with writer_provider.session() as session, session.transaction():
                    session.events.append(
                        event_type="fixture.concurrent", source="fixture", actor_id=None, payload={}
                    )
                    before_commit.set()
                    if not commit_allowed.wait(5):
                        raise AssertionError("Writer commit was not released")

            first = stage()
            self.assertEqual(stage(), first)
            self.assertEqual(len(reads), 1)
            with (
                ThreadPoolExecutor(max_workers=1) as executor,
                patch.object(changes, "settle", settle),
            ):
                pending = executor.submit(write)
                try:
                    self.assertTrue(before_commit.wait(5))
                    self.assertEqual(stage(), first)
                    self.assertEqual(len(reads), 2)
                    self.assertEqual(owner._answers, {})
                    commit_allowed.set()
                    self.assertTrue(after_commit.wait(5))
                    self.assertGreater(stage(), first)
                    self.assertEqual(len(reads), 3)
                    self.assertEqual(owner._answers, {})
                finally:
                    commit_allowed.set()
                    settle_allowed.set()
                pending.result(timeout=5)
            self.assertGreater(stage(), first)
            self.assertEqual(len(reads), 4)
            stage()
            self.assertEqual(len(reads), 4)

    def test_invalidation_during_host_scope_refreshes_without_restarting_preparation(self):
        harness, profile = self.prepared_profile()
        inputs = _runtime_inputs(profile)
        participant = _participant(
            harness, inputs, profile.record.document.agent_provider_plugin_id
        )
        counter = StorageVisitCounter()
        with (
            PreparationObservations.for_profile(profile) as owner,
            counter.capture(),
            patch(
                "branespace.app.services.agents.tools.preparation.observations.monotonic",
                return_value=10.0,
            ) as clock,
        ):
            with owner.host_runtime((participant,)) as observed:
                participant._require_current(**inputs, runtime_observation=observed)
                self.assertEqual(counter.snapshot()["visits"], 1)
                changes = owner.provider.local_changes
                changes.settle(changes.begin(), outcome="committed", dependencies=None)
                participant._require_current(**inputs, runtime_observation=observed)
                self.assertEqual(counter.snapshot()["visits"], 2)
                participant._require_current(**inputs, runtime_observation=observed)
                self.assertEqual(counter.snapshot()["visits"], 2)
                clock.return_value = 20.0
                participant._require_current(**inputs, runtime_observation=observed)
                self.assertEqual(counter.snapshot()["visits"], 2)
            self.assertEqual(counter.snapshot()["visits"], 2)
            with owner.host_runtime((participant,)) as observed:
                pending = changes.begin()
                try:
                    for count in (4, 5):
                        participant._require_current(**inputs, runtime_observation=observed)
                        self.assertEqual(counter.snapshot()["visits"], count)
                finally:
                    changes.settle(pending, outcome="rolled_back")
                participant._require_current(**inputs, runtime_observation=observed)
                self.assertEqual(counter.snapshot()["visits"], 6)
            self.assertEqual(counter.snapshot()["visits"], 6)
