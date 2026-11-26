"""Loaded-release currentness follows committed lifecycle publications."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.management.lifecycle.commands import (
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.mounted import mounted_currentness as currentness
from branespace.app.services.extensions.runtime.mounted.observations import (
    observe_runtime_publications,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events import profile_preparation_changes as changes
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tests.support.extensions.runtime_loading import (
    install_enabled,
    load_manifest,
    write_manifest,
    write_runtime_module,
)

_SELECTED = "fixture.selected"
_OTHER = "fixture.other"


class PublishedCurrentnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Migration coverage belongs to the database tests. Each scenario gets
        # a separate initialized database without replaying every migration.
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / "template")
            initialize_selected_core(home)
            cls._blank_database = database_path(home).read_bytes()
            cls._blank_bindings = {
                path.name: path.read_bytes() for path in (home / "config").iterdir()
            }

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = ensure_home(root / "home")
        self.roots = (root / "plugins",)
        database_path(self.home).write_bytes(self._blank_database)
        for name, content in self._blank_bindings.items():
            target = self.home / "config" / name
            target.write_bytes(content)
            target.chmod(0o600)
        self.paths = {}
        self.stages = {}
        for plugin_id in (_SELECTED, _OTHER):
            directory = self.roots[0] / plugin_id
            write_runtime_module(
                directory,
                "runtime",
                "def register(context):\n"
                f"    context.provide_capability(provider_id='{plugin_id}.provider', "
                "capability_name='fixture.call', risk_class='low')\n",
            )
            path = write_manifest(
                directory / "plugin.json",
                plugin_id=plugin_id,
                entrypoint="runtime:register",
                provides=("fixture.call",),
            )
            value = json.loads(path.read_text())
            value["runtime_artifacts"] = ["runtime.py"]
            value["settings_schema"] = {"type": "object", "properties": {"mode": {"enum": ["one"]}}}
            path.write_text(json.dumps(value))
            stage = stage_plugin_runtime_artifacts(
                app_home=self.home,
                plugin_id=plugin_id,
                source_root=directory,
                artifact_paths=("runtime.py",),
            )
            with closing(connect_database(database_path(self.home))) as connection:
                install_enabled(SQLitePluginLifecycleStore(connection), path)
                manifest = load_manifest(path)
                SQLiteEventStore(connection).append(
                    event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    actor_id=None,
                    source=PLUGIN_EVENT_SOURCE,
                    payload={
                        "plugin_id": plugin_id,
                        "name": manifest.name,
                        "version": manifest.version,
                        "manifest_path": str(path),
                        "manifest_digest": manifest_contract_digest(manifest),
                        "runtime_artifact_revision": stage.runtime_artifact_revision,
                    },
                )
            self.paths[plugin_id] = path
            self.stages[plugin_id] = stage
        self.loading = self.load()
        self.assertEqual(
            tuple(item.state for item in self.loading.plugin_results),
            (PluginRuntimeLoadState.LOADED,) * 2,
        )
        self.mounted = self.mount(self.loading)

    def load(self):
        return load_plugin_runtime_providers(home=self.home, plugin_source_roots=self.roots)

    def mount(self, loading):
        mounted = mount_plugin_runtime(
            home=self.home, loading_result=loading, source_roots=self.roots
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        return mounted

    def inspect(self, *, mounted=None, strict=False):
        return currentness._require_mounted_runtime_current(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=mounted or self.mounted,
            selected_plugin_ids=(_SELECTED,),
            require_unchanged_activation_namespace=strict,
        )

    def disable(self, plugin_id):
        return disable_plugin(
            home=self.home,
            plugin_id=plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=self.roots,
        )

    def enable(self, plugin_id):
        return enable_plugin(
            home=self.home,
            plugin_id=plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=self.roots,
        )

    def test_repeated_and_concurrent_checks_do_no_discovery_or_artifact_reads(self):
        with (
            patch.object(
                currentness, "discover_source_plugins", side_effect=AssertionError("discovery")
            ),
            patch.object(
                currentness,
                "verify_plugin_runtime_artifact_stage",
                side_effect=AssertionError("stage"),
            ),
            patch.object(
                currentness,
                "configuration_facts_for_home",
                side_effect=AssertionError("lifecycle and activation replay"),
            ),
            patch.object(
                currentness, "_published_participants", wraps=currentness._published_participants
            ) as build,
            ThreadPoolExecutor(max_workers=4) as pool,
        ):
            results = tuple(pool.map(lambda _: self.inspect(strict=True), range(20)))
        self.assertTrue(all(result is self.loading for result in results))
        self.assertEqual(build.call_count, 1)

    def test_source_edits_and_new_malformed_sources_do_not_change_loaded_release(self):
        candidates = self.loading._published_activation_candidates
        self.paths[_SELECTED].write_text("malformed manifest")
        (self.paths[_SELECTED].parent / "runtime.py").write_text("malformed runtime code")
        new_path = self.roots[0] / "new" / "plugin.json"
        new_path.parent.mkdir()
        new_path.write_text("malformed new source")
        self.assertEqual(self.loading._published_activation_candidates, candidates)
        self.assertIs(self.inspect(strict=True), self.loading)
        self.assertIs(self.inspect(strict=True), self.loading)

    def borrow_observed(self, *, mounted=None, runtime=None, **overrides):
        arguments = dict(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted if mounted is None else mounted,
            runtime=self.loading if runtime is None else runtime,
        )
        arguments.update(overrides)
        return currentness._borrow_observed_runtime_sources(**arguments)

    def test_observed_source_borrow_has_no_storage_or_source_reads_and_expires(self):
        publication = self.loading._publication_metadata
        with (
            patch.object(
                type(publication.storage_provider),
                "preparation_reader",
                side_effect=AssertionError("storage reader"),
            ),
            patch.object(
                currentness,
                "_mounted_publication_state",
                side_effect=AssertionError("publication reader"),
            ),
            patch.object(
                currentness,
                "read_profile_preparation_changes",
                side_effect=AssertionError("storage changes"),
            ),
            patch.object(
                currentness,
                "configuration_facts_for_home",
                side_effect=AssertionError("configuration history"),
            ),
            patch.object(
                currentness, "discover_source_plugins", side_effect=AssertionError("discovery")
            ),
            patch.object(
                currentness,
                "discover_activation_manifest_candidates",
                side_effect=AssertionError("manifest files"),
            ),
            patch.object(
                currentness,
                "verify_plugin_runtime_artifact_stage",
                side_effect=AssertionError("artifact files"),
            ),
            self.borrow_observed() as observed,
        ):
            observed.require_current()
            self.assertEqual(
                observed.source_inputs,
                (publication.source_discovery(), publication.materialize_activation_candidates()),
            )
            self.assertEqual(observed.plugin_ids, (_OTHER, _SELECTED))
            self.assertIs(observed.cursor, publication.cursor)
            self.assertIs(observed.history, publication.history)
            self.assertIsNone(self.mounted._published_currentness)
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
            observed.require_current()

    def test_observed_source_borrow_preserves_full_namespace_for_narrow_runtime(self):
        narrowed = load_plugin_runtime_providers(
            home=self.home,
            plugin_source_roots=self.roots,
            included_plugin_ids=(_SELECTED,),
        )
        self.assertEqual(
            tuple(item[0] for item in narrowed._publication_metadata.releases), (_SELECTED,)
        )
        with self.borrow_observed(mounted=self.mount(narrowed), runtime=narrowed) as observed:
            self.assertEqual(observed.plugin_ids, (_OTHER, _SELECTED))
            self.assertEqual(
                tuple(item.plugin_id for item in observed.source_inputs[1]), (_OTHER, _SELECTED)
            )

    def test_publication_frontier_borrow_skips_source_graphs_but_requires_fresh_facts(self):
        self.assertIs(self.inspect(strict=True), self.loading)
        publication = self.loading._publication_metadata
        facts = self.runtime_changes()
        with (
            patch.object(
                type(publication),
                "source_discovery",
                side_effect=AssertionError("unrequested source graph"),
            ),
            patch.object(
                type(publication),
                "materialize_activation_candidates",
                side_effect=AssertionError("unrequested activation graph"),
            ),
            self.borrow_observed(include_source_inputs=False) as borrowed,
        ):
            self.assertIsNone(borrowed.source_inputs)
            self.assertEqual(borrowed.plugin_ids, (_OTHER, _SELECTED))
            self.assertIs(borrowed.cursor, publication.cursor)
            self.assertIs(borrowed.history, publication.history)
            with self.assertRaisesRegex(ValueError, "observation_unavailable"):
                borrowed.namespace_observation(None)
            with borrowed.namespace_observation(facts) as observed:
                self.assertIs(self.consume_runtime(observed), self.loading)
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
            borrowed.require_current()

    def runtime_changes(self):
        state = currentness._mounted_publication_state(self.home, self.mounted, self.loading)
        return state.reader.read(
            cursor=self.loading._publication_metadata.cursor, runtime_only=True
        )

    def consume_runtime(self, observation, **overrides):
        values = dict(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            selected_plugin_ids=(_SELECTED,),
            require_unchanged_activation_namespace=True,
            runtime_observation=observation,
        )
        values.update(overrides)
        return currentness._require_mounted_runtime_current(**values)

    def test_fresh_runtime_facts_have_one_consumer_without_another_read(self):
        facts = self.runtime_changes()
        state = self.mounted._published_currentness
        with self.borrow_observed() as borrowed, borrowed.namespace_observation(facts) as observed:
            with patch.object(type(state.reader), "read", side_effect=AssertionError("extra SQL")):
                self.assertIs(self.consume_runtime(observed), self.loading)
            self.assertEqual(state.cursor, self.loading._publication_metadata.cursor)
            with self.assertRaisesRegex(ValueError, "observation_unavailable"):
                self.consume_runtime(observed)
        with self.assertRaisesRegex(ValueError, "observation_unavailable"):
            self.consume_runtime(observed)

    def test_runtime_fact_consumer_is_bound_to_thread_owner_and_borrow(self):
        facts = self.runtime_changes()
        with self.borrow_observed() as borrowed:
            with borrowed.namespace_observation(facts) as observed, ThreadPoolExecutor(1) as pool:
                with self.assertRaisesRegex(ValueError, "observation_unavailable"):
                    pool.submit(self.consume_runtime, observed).result()
                self.assertIs(self.consume_runtime(observed), self.loading)
            for override in ({"home": self.home.parent}, {"plugin_source_roots": ()}):
                with (
                    borrowed.namespace_observation(facts) as observed,
                    self.assertRaisesRegex(ValueError, "observation_owner_changed"),
                ):
                    self.consume_runtime(observed, **override)
            escaped = borrowed.namespace_observation(facts)
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
            self.consume_runtime(escaped)
        escaped.__exit__()

    def test_runtime_facts_do_not_override_observed_invalidation(self):
        facts = self.runtime_changes()
        with (
            self.borrow_observed(include_source_inputs=False) as borrowed,
            borrowed.namespace_observation(facts) as observed,
        ):
            self.disable(_SELECTED)
            with self.assertRaises(currentness._MountedRuntimeParticipantChanged):
                self.inspect()
            with self.assertRaises(currentness._MountedRuntimeNamespaceChanged):
                self.consume_runtime(observed)
        with (
            self.borrow_observed(include_source_inputs=False) as borrowed,
            borrowed.namespace_observation(self.runtime_changes()) as observed,
            self.assertRaises(currentness._MountedRuntimeNamespaceChanged),
        ):
            self.consume_runtime(observed)

    def test_changed_runtime_facts_use_existing_dependency_and_namespace_rules(self):
        self.disable(_OTHER)
        facts = self.runtime_changes()
        state = self.mounted._published_currentness
        original = state.cursor
        with self.borrow_observed() as borrowed:
            with (
                borrowed.namespace_observation(facts) as observed,
                patch.object(type(state.reader), "read", side_effect=AssertionError("extra SQL")),
            ):
                self.assertIs(
                    self.consume_runtime(
                        observed,
                        require_unchanged_activation_namespace=False,
                    ),
                    self.loading,
                )
            with (
                borrowed.namespace_observation(facts) as observed,
                self.assertRaises(currentness._MountedRuntimeNamespaceChanged),
            ):
                self.consume_runtime(observed)
            self.disable(_SELECTED)
            with (
                borrowed.namespace_observation(self.runtime_changes()) as observed,
                self.assertRaises(currentness._MountedRuntimeParticipantChanged),
            ):
                self.consume_runtime(observed, require_unchanged_activation_namespace=False)
        self.assertEqual(state.cursor, original)

    def test_runtime_facts_preserve_strict_incomplete_namespace_fallback(self):
        narrowed = load_plugin_runtime_providers(
            home=self.home,
            plugin_source_roots=self.roots,
            included_plugin_ids=(_SELECTED,),
        )
        mounted = self.mount(narrowed)
        state = currentness._mounted_publication_state(self.home, mounted, narrowed)
        facts = state.reader.read(cursor=narrowed._publication_metadata.cursor, runtime_only=True)
        with (
            self.borrow_observed(mounted=mounted, runtime=narrowed) as borrowed,
            borrowed.namespace_observation(facts) as observed,
            self.assertRaises(currentness._MountedRuntimeNamespaceChanged),
        ):
            self.consume_runtime(observed, mounted_runtime=mounted)

    def test_observed_source_borrow_rejects_foreign_host_or_generation(self):
        replacement = self.load()
        for arguments in (
            {"home": self.home.parent / "other"},
            {"plugin_source_roots": (self.home.parent / "other-plugins",)},
            {"runtime": replacement},
        ):
            with (
                self.subTest(arguments=tuple(arguments)),
                self.assertRaisesRegex(ValueError, "currentness_unavailable"),
                self.borrow_observed(**arguments),
            ):
                self.fail("foreign publication must not be borrowed")
        asyncio.run(self.mounted.stop())
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable), self.borrow_observed():
            self.fail("stopped publication must not be borrowed")

    def test_observed_source_borrow_rejects_replacement_at_confirmation_and_exit(self):
        replacement = self.load()
        with (
            self.assertRaisesRegex(ValueError, "currentness_unavailable"),
            self.borrow_observed() as observed,
        ):
            self.assertTrue(
                self.mounted._publish_bounded_onboarding_expansion(
                    expected_loading_result=self.loading, candidate_loading_result=replacement
                )
            )
            with self.assertRaisesRegex(ValueError, "currentness_unavailable"):
                observed.require_current()

    def test_observed_source_borrow_rejects_changed_publication_or_admission(self):
        publication = self.loading._publication_metadata
        for field, replacement in (
            ("_publication_metadata", replace(publication)),
            ("source_error_count", 1),
            ("source_conflict_count", 1),
            ("lifecycle_error", "fixture unavailable"),
            ("activation_error", "fixture unavailable"),
        ):
            with self.subTest(field=field):
                original = getattr(self.loading, field)
                try:
                    with (
                        self.assertRaisesRegex(ValueError, "currentness_unavailable"),
                        self.borrow_observed() as observed,
                    ):
                        object.__setattr__(self.loading, field, replacement)
                        with self.assertRaisesRegex(ValueError, "currentness_unavailable"):
                            observed.require_current()
                finally:
                    object.__setattr__(self.loading, field, original)
        with (
            self.assertRaisesRegex(ValueError, "currentness_unavailable"),
            self.borrow_observed() as observed,
        ):
            self.loading.active_capabilities._sealed = False
            with self.assertRaisesRegex(ValueError, "currentness_unavailable"):
                observed.require_current()
        self.loading.active_capabilities._sealed = True

    def test_materialized_metadata_cannot_mutate_published_source_snapshot(self):
        first = self.loading._published_source_discovery
        first.records[0].manifest.settings_schema["properties"]["mode"]["enum"]._values = (
            "changed",
        )
        second = self.loading._published_source_discovery
        self.assertEqual(
            tuple(second.records[0].manifest.settings_schema["properties"]["mode"]["enum"]),
            ("one",),
        )
        candidates = self.loading._published_activation_candidates
        candidates[0].manifest.settings_schema["properties"]["mode"]["enum"]._values = ("changed",)
        self.assertEqual(
            tuple(
                self.loading._published_activation_candidates[0].manifest.settings_schema[
                    "properties"
                ]["mode"]["enum"]
            ),
            ("one",),
        )
        self.assertIs(self.inspect(), self.loading)

    def test_manifest_digest_reuses_encoding_and_detects_backing_array_mutation(self):
        from branespace.kernel.services.extensions.plugins import activation

        manifest = self.loading._published_source_discovery.records[0].manifest
        original = activation.manifest_contract_digest(manifest)
        with patch.object(
            activation, "manifest_contract_payload", wraps=activation.manifest_contract_payload
        ) as encode:
            self.assertEqual(activation.manifest_contract_digest(manifest), original)
            encode.assert_not_called()
            manifest.settings_schema["properties"]["mode"]["enum"]._values = ("changed",)
            self.assertNotEqual(activation.manifest_contract_digest(manifest), original)
            encode.assert_called_once()

    def test_publication_parses_each_manifest_once_and_lends_independent_graphs(self):
        from branespace.kernel.domain.extensions.plugins import PluginManifest

        publication = replace(self.loading._publication_metadata)
        with (
            patch.object(
                PluginManifest, "from_source_mapping", wraps=PluginManifest.from_source_mapping
            ) as source,
            patch.object(
                PluginManifest, "from_mapping", wraps=PluginManifest.from_mapping
            ) as activation,
            ThreadPoolExecutor(max_workers=4) as pool,
        ):
            snapshots = tuple(
                pool.map(
                    lambda _: (
                        publication.source_discovery(),
                        publication.materialize_activation_candidates(),
                    ),
                    range(16),
                )
            )
        self.assertEqual(source.call_count, len(publication.source_records))
        self.assertEqual(activation.call_count, len(publication.activation_candidates))
        self.assertTrue(all(item == snapshots[0] for item in snapshots))
        self.assertIsNot(snapshots[0][0].records[0].manifest, snapshots[1][0].records[0].manifest)
        self.assertIsNot(snapshots[0][1][0].manifest, snapshots[1][1][0].manifest)
        manifest = snapshots[0][0].records[0].manifest
        manifest.settings_schema["properties"]["mode"]["enum"]._values = ("caller mutation",)
        object.__setattr__(manifest, "id", "caller.changed")
        fresh = publication.source_discovery().records[0].manifest
        self.assertEqual(fresh.id, _OTHER)
        self.assertEqual(tuple(fresh.settings_schema["properties"]["mode"]["enum"]), ("one",))

    def test_replaced_publication_inputs_are_parsed_and_failed_parse_is_not_retained(self):
        publication = replace(self.loading._publication_metadata)
        original = publication.source_discovery()
        root, path, raw = publication.source_records[0]
        malformed = ((root, path, "{"), *publication.source_records[1:])
        try:
            object.__setattr__(publication, "source_records", malformed)
            for _ in range(2):
                with self.assertRaises(json.JSONDecodeError):
                    publication.source_discovery()
            value = json.loads(raw)
            value["name"] = "Changed captured declaration"
            changed = ((root, path, json.dumps(value)), *publication.source_records[1:])
            object.__setattr__(publication, "source_records", changed)
            self.assertEqual(publication.source_discovery().records[0].manifest.name, value["name"])
        finally:
            object.__setattr__(
                publication, "source_records", self.loading._publication_metadata.source_records
            )
        self.assertEqual(publication.source_discovery(), original)
        replacement = replace(publication)
        self.assertIsNot(replacement._manifests, publication._manifests)
        self.assertEqual(replacement.source_discovery(), original)

    def test_selected_disable_before_first_check_is_observed(self):
        self.disable(_SELECTED)
        with self.assertRaises(currentness._MountedRuntimeParticipantChanged):
            self.inspect()
        with self.assertRaises(currentness._MountedRuntimeParticipantChanged):
            self.capture()

    def test_disable_enable_changeback_cannot_revive_old_generation(self):
        self.assertIs(self.inspect(), self.loading)
        self.disable(_SELECTED)
        self.enable(_SELECTED)
        for _ in range(2):
            with self.assertRaises(currentness._MountedRuntimeParticipantChanged):
                self.inspect()
        replacement = self.load()
        self.assertIs(self.inspect(mounted=self.mount(replacement)), replacement)

    def test_unrelated_disable_keeps_selected_route_but_invalidates_strict_namespace(self):
        self.disable(_OTHER)
        self.assertIs(self.inspect(), self.loading)
        with self.assertRaises(currentness._MountedRuntimeNamespaceChanged):
            self.inspect(strict=True)
        self.assertIs(self.inspect(), self.loading)

    def test_narrowed_generation_does_not_claim_complete_activation_namespace(self):
        narrowed = load_plugin_runtime_providers(
            home=self.home,
            plugin_source_roots=self.roots,
            included_plugin_ids=(_SELECTED,),
        )
        mounted = self.mount(narrowed)
        self.assertIs(self.inspect(mounted=mounted), narrowed)
        with self.assertRaises(currentness._MountedRuntimeNamespaceChanged):
            self.inspect(mounted=mounted, strict=True)

    def test_settings_changes_and_ordinary_events_do_not_invalidate_executable_release(self):
        with closing(connect_database(database_path(self.home))) as connection:
            store = SQLiteEventStore(connection)
            store.append(
                event_type=PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                actor_id=None,
                source=PLUGIN_SETTINGS_EVENT_SOURCE,
                payload={"plugin_id": _SELECTED},
            )
            store.append(
                event_type="fixture.turn.created", actor_id=None, source="fixture.turns", payload={}
            )
        self.assertIs(self.inspect(strict=True), self.loading)

    def test_writer_observation_neither_borrows_nor_publishes_rolled_back_changes(self):
        self.assertIs(self.inspect(), self.loading)
        state = self.mounted._published_currentness
        before = (
            state.cursor,
            set(state.invalidated),
            state.namespace_changed,
            state.invalidate_all,
        )
        provider = self.loading._publication_metadata.storage_provider
        with (
            provider.phase_session() as owner,
            self.assertRaisesRegex(RuntimeError, "abort fixture"),
            owner.transaction() as (session, scope),
        ):
            session.events.append(
                event_type="fixture.local", source="fixture", actor_id=None, payload={}
            )
            options = dict(
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                selected_plugin_ids=(_SELECTED,),
                storage_session=session,
                transaction_scope=scope,
            )
            with patch.object(
                type(state.reader), "read", side_effect=AssertionError("independent read")
            ):
                self.assertIs(currentness._require_mounted_runtime_current(**options), self.loading)
                session.events.append(
                    event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    source=PLUGIN_EVENT_SOURCE,
                    actor_id=None,
                    payload={
                        "plugin_id": _SELECTED,
                        "name": "Fixture",
                        "version": "0.1.0",
                        "manifest_path": str(self.paths[_SELECTED]),
                        "manifest_digest": manifest_contract_digest(
                            load_manifest(self.paths[_SELECTED])
                        ),
                        "runtime_artifact_revision": self.stages[
                            _SELECTED
                        ].runtime_artifact_revision,
                    },
                )
                with self.assertRaises(currentness._MountedRuntimeParticipantChanged):
                    currentness._require_mounted_runtime_current(**options)
            self.assertEqual(
                (state.cursor, state.invalidated, state.namespace_changed, state.invalidate_all),
                before,
            )
            raise RuntimeError("abort fixture")
        self.assertEqual(
            (state.cursor, state.invalidated, state.namespace_changed, state.invalidate_all), before
        )
        self.assertIs(self.inspect(), self.loading)

    def test_large_unrelated_configuration_history_does_not_expire_loaded_release(self):
        with closing(connect_database(database_path(self.home))) as connection:
            # One local transaction models an idle host catching up with a
            # configuration batch written by another process.
            connection.execute("BEGIN")
            store = SQLiteEventStore(connection)
            for _ in range(513):
                store.append(
                    event_type=PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                    actor_id=None,
                    source=PLUGIN_SETTINGS_EVENT_SOURCE,
                    payload={"plugin_id": _SELECTED},
                )
            connection.commit()
        self.assertIs(self.inspect(strict=True), self.loading)
        self.disable(_SELECTED)
        with self.assertRaises(currentness._MountedRuntimeParticipantChanged):
            self.inspect()

    def test_staged_byte_tamper_keeps_loaded_release_but_new_loading_rejects_it(self):
        stage_path = self.stages[_SELECTED].root_path / "runtime.py"
        original_mode = stage_path.stat().st_mode & 0o777
        stage_path.chmod(0o600)
        stage_path.write_text("raise AssertionError('tampered code must not load')\n")
        stage_path.chmod(original_mode)
        self.assertIs(self.inspect(strict=True), self.loading)
        replacement = self.load()
        selected = next(item for item in replacement.plugin_results if item.plugin_id == _SELECTED)
        self.assertIs(selected.state, PluginRuntimeLoadState.FAILED_IMPORT)
        with self.assertRaises(currentness._MountedRuntimeParticipantChanged):
            self.inspect(mounted=self.mount(replacement))

    def test_foreign_home_and_stopped_generation_remain_unavailable(self):
        with self.assertRaisesRegex(ValueError, "currentness_unavailable"):
            currentness._require_mounted_runtime_current(
                home=self.home.parent / "other",
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                selected_plugin_ids=(_SELECTED,),
            )
        asyncio.run(self.mounted.stop())
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
            self.inspect()

    def capture(self, runtime=None):
        return currentness._capture_published_runtime_participant(
            home=self.home,
            plugin_source_roots=self.roots,
            runtime_snapshot=self.loading if runtime is None else runtime,
            selected_plugin_ids=(_SELECTED,),
        )

    def require_proof(self, proof, **overrides):
        arguments = dict(
            runtime_snapshot=self.loading, home=self.home, plugin_source_roots=self.roots
        )
        proof._require_current(**(arguments | overrides))

    def test_prepared_release_proof_skips_reconstruction_after_source_and_stage_edits(self):
        proof = self.capture()
        self.paths[_SELECTED].write_text("malformed manifest")
        stage = self.stages[_SELECTED].root_path / "runtime.py"
        stage.chmod(0o600)
        stage.write_text("raise AssertionError('must not reload')")
        with (
            patch.object(currentness, "_published_participants", side_effect=AssertionError),
            patch.object(currentness, "discover_source_plugins", side_effect=AssertionError),
            patch.object(
                currentness, "verify_plugin_runtime_artifact_stage", side_effect=AssertionError
            ),
        ):
            for _ in range(17):
                self.require_proof(proof)
        self.assertEqual(proof._source_discovery().records[0].manifest.id, _OTHER)

    def test_prepared_release_proof_sees_unrelated_and_selected_changeback(self):
        proof = self.capture()
        self.disable(_OTHER)
        self.require_proof(proof)
        self.disable(_SELECTED)
        self.enable(_SELECTED)
        for _ in range(2):
            with self.assertRaises(currentness._MountedRuntimeParticipantChanged):
                self.require_proof(proof)

    def test_prepared_release_proof_cannot_move_to_another_runtime_home_or_roots(self):
        proof = self.capture()
        for overrides in (
            {"runtime_snapshot": self.load()},
            {"home": self.home.parent / "other"},
            {"plugin_source_roots": (self.roots[0].parent / "other",)},
        ):
            with self.subTest(overrides=tuple(overrides)), self.assertRaises(ValueError):
                self.require_proof(proof, **overrides)
        self.require_proof(proof)

    def test_prepared_release_legacy_fallback_cannot_hide_lost_publication(self):
        self.assertIsNone(self.capture(replace(self.loading, _publication_metadata=None)))
        proof = self.capture()
        publication = self.loading._publication_metadata
        try:
            for invalid in (None, replace(publication), object()):
                object.__setattr__(self.loading, "_publication_metadata", invalid)
                with self.assertRaises(ValueError):
                    self.require_proof(proof)
        finally:
            object.__setattr__(self.loading, "_publication_metadata", publication)
        with self.assertRaises(currentness._MountedRuntimeParticipantChanged):
            self.require_proof(proof)

    def test_prepared_release_proof_rejects_inexact_publication_and_foreign_capture(self):
        publication = self.loading._publication_metadata
        for invalid in (replace(publication, releases=()), object()):
            with self.subTest(kind=type(invalid).__name__), self.assertRaises(ValueError):
                self.capture(replace(self.loading, _publication_metadata=invalid))
        with self.assertRaises(ValueError):
            currentness._capture_published_runtime_participant(
                home=self.home.parent / "other",
                plugin_source_roots=self.roots,
                runtime_snapshot=self.loading,
                selected_plugin_ids=(_SELECTED,),
            )

    def broken_revision(self, query):
        proof = self.capture()
        with closing(connect_database(database_path(self.home))) as connection:
            # Fault injection beneath the normal append-only writer boundary.
            # Projection references otherwise prevent corrupting their source event.
            connection.execute("PRAGMA foreign_keys = OFF")
            connection.execute("DROP TRIGGER events_no_update")
            connection.execute("DROP TRIGGER events_no_delete")
            connection.execute(query)
        for _ in range(2):
            with self.assertRaises(currentness._MountedRuntimeParticipantChanged):
                self.require_proof(proof)

    def test_prepared_release_proof_rejects_missing_canonical_cursor(self):
        self.broken_revision("DELETE FROM events WHERE sequence=(SELECT max(sequence) FROM events)")

    def test_prepared_release_proof_rejects_corrupt_canonical_cursor(self):
        self.broken_revision(
            "UPDATE events SET id='changed' WHERE sequence=(SELECT max(sequence) FROM events)"
        )

    def test_prepared_release_proof_fails_closed_on_read_error_without_poisoning_frontier(self):
        proof = self.capture()
        with (
            patch.object(
                currentness,
                "read_profile_preparation_changes",
                side_effect=currentness.ProfilePreparationChangesUnavailable,
            ),
            self.assertRaisesRegex(ValueError, "currentness_unavailable"),
        ):
            self.require_proof(proof)
        self.require_proof(proof)

    def test_prepared_release_rejects_foreign_protocols_without_callbacks(self):
        class Hostile:
            def __getattribute__(self, name):
                raise AssertionError("foreign protocol was invoked")

        proof = self.capture()
        with self.assertRaises(ValueError):
            self.capture(Hostile())
        with self.assertRaises(ValueError):
            self.require_proof(proof, runtime_snapshot=Hostile())
        with self.assertRaises(ValueError):
            currentness._capture_published_runtime_participant(
                home=self.home,
                plugin_source_roots=self.roots,
                runtime_snapshot=self.loading,
                selected_plugin_ids=(Hostile(),),
            )
        self.require_proof(proof)

    def test_pooled_reader_acquires_fresh_observations_across_threads(self):
        from branespace.data_layer.sqlite.transactions import fixed_reads

        self.inspect()
        state = self.mounted._published_currentness
        owner = state.reader._connection_owner
        before = owner.state()
        with (
            patch.object(type(owner), "_open", side_effect=AssertionError("new transport")),
            patch.object(
                fixed_reads,
                "observe_preparation_current",
                wraps=fixed_reads.observe_preparation_current,
            ) as observe,
            ThreadPoolExecutor(max_workers=4) as pool,
        ):
            results = tuple(pool.map(lambda _: self.inspect(), range(20)))
        self.assertTrue(all(value is self.loading for value in results))
        self.assertEqual(observe.call_count, 20)
        self.assertEqual(owner.state(), before)
        self.assertEqual(before.active, 0)
        self.assertIsNone(self.capture()._state.reader)

    def require_reader_closed(self, state):
        self.assertTrue(state.closed)
        with self.assertRaises(changes.ProfilePreparationChangesUnavailable):
            state.reader.read(cursor=state.cursor, runtime_only=True)

    def test_stop_closes_reader_and_blocks_reopening(self):
        self.inspect()
        state = self.mounted._published_currentness
        asyncio.run(self.mounted.stop())
        self.require_reader_closed(state)
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
            self.inspect()
        with self.assertRaises(ValueError):
            state.require_current(("fixture.selected",), strict=False)

    def test_evidenced_stop_closes_reader(self):
        self.inspect()
        state = self.mounted._published_currentness
        binding = self.mounted._open_stop_binding()
        asyncio.run(self.mounted._stop_with_evidence(binding=binding))
        self.require_reader_closed(state)

    def test_generation_replacement_retires_prior_reader(self):
        self.inspect()
        prior = self.mounted._published_currentness
        replacement = self.load()
        self.assertTrue(
            self.mounted._publish_bounded_onboarding_expansion(
                expected_loading_result=self.loading, candidate_loading_result=replacement
            )
        )
        self.assertIs(self.inspect(), replacement)
        current = self.mounted._published_currentness
        self.assertIsNot(current, prior)
        self.require_reader_closed(prior)
        self.assertFalse(current.reader._closed)
        with self.assertRaises(ValueError):
            prior.require_current(("fixture.selected",), strict=False)

    def test_database_inode_changeback_stays_rejected(self):
        self.inspect()
        path = database_path(self.home)
        replacement = path.with_name("replacement.sqlite3")
        old = path.with_name("old.sqlite3")
        with (
            closing(connect_database(path)) as source,
            closing(sqlite3.connect(replacement)) as target,
        ):
            source.backup(target)
        path.rename(old)
        replacement.rename(path)
        try:
            with self.assertRaisesRegex(ValueError, "currentness_unavailable"):
                self.inspect()
        finally:
            path.unlink()
            old.rename(path)
        with self.assertRaisesRegex(ValueError, "currentness_unavailable"):
            self.inspect()

    def test_read_failure_discards_connection_then_recovers(self):
        from branespace.data_layer.transactions import admission_rows

        self.inspect()
        state = self.mounted._published_currentness
        owner, frontier = state.reader._connection_owner, state.cursor
        before = owner.state()
        with (
            patch.object(
                admission_rows,
                "read_current_preparation_frontier",
                side_effect=sqlite3.OperationalError,
            ),
            self.assertRaises(ValueError),
        ):
            self.inspect()
        self.assertEqual(state.cursor, frontier)
        self.assertEqual(owner.state().owned, before.owned - 1)
        self.assertEqual(owner.state().active, 0)
        self.assertIs(self.inspect(), self.loading)
        self.assertEqual(owner.state(), before)

    def test_profile_close_failure_still_closes_publication_reader(self):
        self.inspect()
        state = self.mounted._published_currentness
        index = self.mounted.profile_preparations
        with (
            patch.object(index, "close", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            self.mounted._close_profile_preparations()
        self.require_reader_closed(state)

    def publication(self, plugin_id=_SELECTED, *, runtime=None, mounted=None):
        return currentness._capture_published_runtime_participant(
            home=self.home,
            plugin_source_roots=self.roots,
            runtime_snapshot=runtime or self.loading,
            mounted_runtime=mounted or self.mounted,
            selected_plugin_ids=(plugin_id,),
        )

    def require_publication(self, publication, observation=None):
        publication._require_current(
            runtime_snapshot=self.loading,
            home=self.home,
            plugin_source_roots=self.roots,
            runtime_observation=observation,
        )

    def test_publication_phase_shares_one_read_and_retires_its_observation(self):
        publications = (self.publication(), self.publication(_OTHER))
        reader = publications[0]._state.reader
        with patch.object(
            type(reader), "read", autospec=True, side_effect=type(reader).read
        ) as read:
            with observe_runtime_publications(publications) as observation:
                for _ in range(3):
                    for publication in publications:
                        self.require_publication(publication, observation)
                with ThreadPoolExecutor(max_workers=1) as workers, self.assertRaises(ValueError):
                    workers.submit(self.require_publication, publications[0], observation).result()
            self.assertEqual(read.call_count, 1)
        with self.assertRaises(ValueError):
            self.require_publication(publications[0], observation)

    def test_publication_phase_covers_different_frontiers_and_unrelated_changes(self):
        first, second = self.publication(), self.publication()
        self.disable(_OTHER)
        self.require_publication(first)
        self.assertNotEqual(first._state.cursor, second._state.cursor)
        reader = first._state.reader
        with patch.object(
            type(reader), "read", autospec=True, side_effect=type(reader).read
        ) as read:
            with observe_runtime_publications((first, second)) as observation:
                self.require_publication(first, observation)
                self.require_publication(second, observation)
            self.assertEqual(read.call_count, 1)
        self.assertEqual(first._state.cursor, second._state.cursor)
        self.assertIn(_OTHER, second._state.invalidated)
        self.assertTrue(second._state.namespace_changed)

    def test_publication_phase_checks_revocation_again_before_later_use(self):
        publication = self.publication()
        with observe_runtime_publications((publication,)) as observation:
            self.require_publication(publication, observation)
        self.disable(_SELECTED)
        with self.assertRaises(ValueError), observe_runtime_publications((publication,)):
            pass
        self.enable(_SELECTED)
        with self.assertRaises(ValueError), observe_runtime_publications((publication,)):
            pass

    def test_publication_phase_refuses_other_generations_and_changed_local_identity(self):
        original = self.publication()
        runtime = self.load()
        foreign = self.publication(runtime=runtime, mounted=self.mount(runtime))
        with self.assertRaises(ValueError), observe_runtime_publications((original, foreign)):
            pass
        publication = self.loading._publication_metadata
        try:
            with self.assertRaises(ValueError), observe_runtime_publications((original,)):
                object.__setattr__(self.loading, "_publication_metadata", replace(publication))
        finally:
            object.__setattr__(self.loading, "_publication_metadata", publication)

    def test_publication_phase_refuses_malformed_or_uncertain_change_evidence(self):
        publication = self.publication()
        reader = publication._state.reader
        read = type(reader).read
        for mutate in (
            lambda value: replace(value, reason="unexpected_reason"),
            lambda value: replace(value, changed_keys=frozenset({("unknown_kind", _SELECTED)})),
            lambda value: replace(value, invalidate_all=True),
            lambda value: replace(value, cursor=replace(value.cursor, history_id="other_history")),
            lambda value: replace(value, cursor=replace(value.cursor, sequence=-1)),
        ):
            before = publication._state.cursor

            def changed(owner, mutate=mutate, **values):
                return mutate(read(owner, **values))

            with (
                patch.object(type(reader), "read", changed),
                self.assertRaises(ValueError),
                observe_runtime_publications((publication,)),
            ):
                pass
            self.assertEqual(publication._state.cursor, before)
