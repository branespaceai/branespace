"""A pre-dispatch runtime comparison uses the generation's selected Core history."""

import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactIntegrityError,
    resolve_plugin_runtime_artifact_stage,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.connections.catalog import runtime_observation as observed
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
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

    def replace_publication(self, **values):
        original = self.runtime._publication_metadata
        object.__setattr__(self.runtime, "_publication_metadata", replace(original, **values))
        self.addCleanup(object.__setattr__, self.runtime, "_publication_metadata", original)

    def test_captured_provider_does_not_reselect_the_home(self):
        self.prepare()
        with patch(
            "branespace.app.services.governance.connections.lifecycle.storage.select_core_storage",
            side_effect=AssertionError("catalog observer reselected home"),
        ):
            owner = self.observation()
            self.fresh(owner)
            owner.require_current()

    def test_foreign_history_is_rejected_before_registration(self):
        self.prepare()
        history = self.runtime._publication_metadata.history
        identity = str(uuid4())
        self.replace_publication(
            history=replace(
                history,
                history_id=identity,
                identity=replace(history.identity, history_id=identity),
            )
        )
        owner = self.observation()
        with (
            patch.object(
                observed,
                "load_plugin_runtime_providers",
                side_effect=AssertionError("foreign history loaded code"),
            ),
            self.assertRaises((CoreStorageUnavailable, ConversationStorageError)),
        ):
            self.fresh(owner)
        self.assertIsNone(owner._fresh)

    def test_foreign_read_participant_is_rejected_before_registration(self):
        self.prepare()
        provider = self.reopen()

        class ForeignParticipant:
            @contextmanager
            def session(self, *, readonly=False):
                with (
                    provider.session(readonly=readonly) as storage,
                    provider.session(readonly=readonly) as other,
                ):
                    storage.lifecycle = other.lifecycle
                    yield storage

        self.replace_publication(storage_provider=ForeignParticipant())
        owner = self.observation()
        with (
            patch.object(
                observed,
                "load_plugin_runtime_providers",
                side_effect=AssertionError("mixed snapshot loaded code"),
            ),
            self.assertRaises(TransactionScopeError),
        ):
            self.fresh(owner)
        self.assertIsNone(owner._fresh)

    def test_failed_reader_exit_cannot_publish_a_completed_observation(self):
        self.prepare()
        provider = self.reopen()
        fail = []

        class FailedExit:
            def __getattr__(self, name):
                return getattr(provider, name)

            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    yield storage
                if fail:
                    raise RuntimeError("synthetic fingerprint reader exit")

        self.replace_publication(storage_provider=FailedExit())
        owner = self.observation()
        original = observed.load_plugin_runtime_providers

        def loaded(**kwargs):
            result = original(**kwargs)
            fail.append(True)
            return result

        with (
            patch.object(observed, "load_plugin_runtime_providers", loaded),
            self.assertRaisesRegex(RuntimeError, "synthetic fingerprint reader exit"),
        ):
            self.fresh(owner)
        self.assertEqual(fail, [True])
        self.assertIsNone(owner._fresh)
        self.assertIsNone(owner._fingerprint)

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
                    read = storage.lifecycle.list_records

                    def intervene():
                        records = read()
                        if not writes:
                            writes.append(workers.submit(disable))
                            test.assertTrue(entered.wait(2))
                            if hasattr(test, "destination"):
                                writes[0].result(timeout=5)
                        return records

                    with patch.object(storage.lifecycle, "list_records", intervene):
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

    def test_source_change_during_load_never_publishes_comparison(self):
        self.prepare()
        owner = self.observation()
        path = self.root / "integration.mcp" / "plugin.json"
        original = path.read_bytes()
        self.addCleanup(path.write_bytes, original)
        load = observed.load_plugin_runtime_providers

        def changed(**kwargs):
            result = load(**kwargs)
            path.write_text(json.dumps(json.loads(original) | {"name": "Unpublished source edit"}))
            return result

        with (
            patch.object(observed, "load_plugin_runtime_providers", changed),
            self.assertRaises(ValueError),
        ):
            self.fresh(owner)
        self.assertIsNone(owner._fresh)

    def test_active_artifact_bytes_and_publication_owner_remain_exact(self):
        self.prepare()
        owner = self.observation()
        self.fresh(owner)
        gateway = next(
            item
            for item in self.runtime.function_tool_contributions
            if item.plugin_id == "ai.branespace.provider.mcp"
        )
        stage = resolve_plugin_runtime_artifact_stage(
            app_home=self.home,
            plugin_id=gateway.plugin_id,
            runtime_artifact_revision=gateway.runtime_artifact_revision,
        )
        path = stage / "branespace_mcp_gateway.py"
        original, mode = path.read_bytes(), path.stat().st_mode
        try:
            path.chmod(0o600)
            path.write_bytes(original + b"\n# invalidated artifact\n")
            with self.assertRaises(PluginRuntimeArtifactIntegrityError):
                owner.require_current()
        finally:
            path.write_bytes(original)
            path.chmod(mode)
        owner.require_current()
        self.replace_publication()
        with self.assertRaisesRegex(ValueError, "catalog runtime observation unavailable"):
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
