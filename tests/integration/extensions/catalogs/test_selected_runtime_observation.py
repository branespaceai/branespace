"""A pre-dispatch runtime comparison uses the generation's selected Core history."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Event
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.connections.catalog import runtime_observation as observed
from tests.integration.extensions.catalogs import test_selected_client_selections as choices


class SelectedRuntimeObservationContract:
    initialize = choices.SelectedClientSelectionContract.initialize
    events = choices.SelectedClientSelectionContract.events
    prepare = choices.SelectedClientSelectionContract.prepare
    new_catalog = choices.SelectedClientSelectionContract.new_catalog
    review = choices.SelectedClientSelectionContract.review

    def observation(self):
        owner = observed._CatalogRuntimeObservation(
            home=self.home.resolve(), roots=(self.root,), mounted=self.mounted
        )
        self.addCleanup(owner.close)
        return owner

    def fresh(self, owner):
        return owner.fresh(
            home=self.home.resolve(),
            roots=(self.root,),
            mounted=self.mounted,
            generation=self.runtime,
        )

    def test_concurrent_lifecycle_change_does_not_mix_snapshot_facts(self):
        self.prepare()
        provider = self.reopen()
        history = self.runtime._publication_metadata.history
        before = observed._inert_fingerprint(
            self.home, (self.root,), storage_provider=provider, expected_history=history
        )
        writes, entered = [], Event()
        test = self

        def disable():
            entered.set()
            return disable_plugin(
                home=test.home,
                plugin_source_roots=(test.root,),
                plugin_id="ai.branespace.provider.mcp",
                command_origin="local.cli",
                storage_provider=provider,
            )

        class ChangeBetweenQueries:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    read = storage.lifecycle.current_activation_facts

                    def intervene():
                        records = read()
                        if not writes:
                            writes.append(workers.submit(disable))
                            test.assertTrue(entered.wait(2))
                            if hasattr(test, "destination"):
                                writes[0].result(timeout=5)
                        return records

                    with patch.object(storage.lifecycle, "current_activation_facts", intervene):
                        yield storage

        # PostgreSQL commits during the snapshot. SQLite may wait for the reader
        # to close; the same coherent old facts must be returned in either case.
        with ThreadPoolExecutor(max_workers=1) as workers:
            concurrent = observed._inert_fingerprint(
                self.home,
                (self.root,),
                storage_provider=ChangeBetweenQueries(),
                expected_history=history,
            )
            self.assertEqual(len(writes), 1)
            writes[0].result(timeout=5)
        self.assertEqual(concurrent, before)
        self.assertNotEqual(
            observed._inert_fingerprint(
                self.home, (self.root,), storage_provider=provider, expected_history=history
            ),
            before,
        )

    def test_canonical_disable_invalidates_retained_runtime(self):
        self.prepare()
        owner = self.observation()
        self.fresh(owner)
        disable_plugin(
            home=self.home,
            plugin_source_roots=(self.root,),
            plugin_id="ai.branespace.provider.mcp",
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        with self.assertRaisesRegex(ValueError, "catalog runtime changed"):
            owner.require_current()

    def test_observer_cannot_cross_threads_or_outlive_its_generation(self):
        self.prepare()
        owner = self.observation()
        self.fresh(owner)
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(owner.require_current)
            with self.assertRaises(ValueError):
                result.result(timeout=5)
        owner.require_current()
        self.assertTrue(
            self.mounted._publish_bounded_onboarding_expansion(
                expected_loading_result=self.runtime, candidate_loading_result=replace(self.runtime)
            )
        )
        with self.assertRaises(ValueError):
            owner.require_current()

    def test_repeated_option_fences_share_one_selected_runtime_observation(self):
        self.prepare()
        body = self.review()
        query = {
            k: v
            for k, v in body.items()
            if k not in ("expected_revision", "idempotency_key", "command_origin")
        }
        owner = self.observation()
        before = self.events()
        with patch.object(
            observed, "load_plugin_runtime_providers", wraps=observed.load_plugin_runtime_providers
        ) as load:
            selected = [self.catalog.resolve(**query, _runtime_observation=owner) for _ in range(3)]
            self.assertEqual(load.call_count, 1)
        self.assertEqual(selected, [selected[0]] * 3)
        self.assertIsNot(owner._fresh, self.runtime)
        self.assertEqual(len(owner._routes), 4)
        self.assertEqual(self.events(), before)
        owner.close()
        with self.assertRaises(ValueError):
            owner.require_current()


class SQLiteRuntimeObservationTests(SelectedRuntimeObservationContract, unittest.TestCase):
    setUp = choices.SQLiteClientSelectionTests.setUp
    reopen = choices.SQLiteClientSelectionTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLRuntimeObservationTests(SelectedRuntimeObservationContract, unittest.TestCase):
    setUp = choices.PostgreSQLClientSelectionTests.setUp
    reopen = choices.PostgreSQLClientSelectionTests.reopen

    def test_repeated_option_fences_share_one_selected_runtime_observation(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            super().test_repeated_option_fences_share_one_selected_runtime_observation()
        opened.assert_not_called()
