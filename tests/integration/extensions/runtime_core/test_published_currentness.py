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
                "lifecycle_records_for_home",
                side_effect=AssertionError("lifecycle replay"),
            ),
            patch.object(
                currentness,
                "activation_statuses_for_home",
                side_effect=AssertionError("activation replay"),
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

    def test_one_connection_fresh_transactions_across_threads(self):
        with patch.object(
            changes, "connect_readonly_database", wraps=changes.connect_readonly_database
        ) as opened:
            self.inspect()
            state = self.mounted._published_currentness
            connection = state.reader._connection
            statements = []
            connection.set_trace_callback(statements.append)
            try:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    results = tuple(pool.map(lambda _: self.inspect(), range(20)))
            finally:
                connection.set_trace_callback(None)
            self.assertTrue(all(value is self.loading for value in results))
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(statements.count("BEGIN"), 20)
            self.assertEqual(statements.count("ROLLBACK"), 20)
            self.assertFalse(connection.in_transaction)
            self.assertEqual(connection.total_changes, 0)
        # Independent prepared proof capture keeps its existing one-shot owner.
        self.assertIsNone(self.capture()._state.reader)

    def test_stop_closes_reader_and_blocks_reopening(self):
        self.inspect()
        state = self.mounted._published_currentness
        connection = state.reader._connection
        asyncio.run(self.mounted.stop())
        self.assertTrue(state.closed)
        self.assertIsNone(state.reader._connection)
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
            self.inspect()
        with self.assertRaises(ValueError):
            state.require_current(("fixture.selected",), strict=False)

    def test_evidenced_stop_closes_reader(self):
        self.inspect()
        state = self.mounted._published_currentness
        binding = self.mounted._open_stop_binding()
        asyncio.run(self.mounted._stop_with_evidence(binding=binding))
        self.assertTrue(state.closed)
        self.assertIsNone(state.reader._connection)

    def test_generation_replacement_retires_prior_reader(self):
        self.inspect()
        prior = self.mounted._published_currentness
        connection = prior.reader._connection
        replacement = self.load()
        self.assertTrue(
            self.mounted._publish_bounded_onboarding_expansion(
                expected_loading_result=self.loading, candidate_loading_result=replacement
            )
        )
        self.assertIs(self.inspect(), replacement)
        current = self.mounted._published_currentness
        self.assertIsNot(current, prior)
        self.assertTrue(prior.closed)
        self.assertIsNone(prior.reader._connection)
        self.assertIsNotNone(current.reader._connection)
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")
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
            with self.assertRaises(currentness._MountedRuntimeParticipantChanged):
                self.inspect()
        finally:
            path.unlink()
            old.rename(path)
        with self.assertRaises(currentness._MountedRuntimeParticipantChanged):
            self.inspect()

    def test_read_failure_discards_connection_then_recovers(self):
        self.inspect()
        state = self.mounted._published_currentness
        connection = state.reader._connection
        with (
            patch.object(changes, "_snapshot", side_effect=sqlite3.OperationalError),
            self.assertRaises(ValueError),
        ):
            self.inspect()
        self.assertIsNone(state.reader._connection)
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")
        self.assertIs(self.inspect(), self.loading)
        self.assertIsNot(state.reader._connection, connection)

    def test_profile_close_failure_still_closes_publication_reader(self):
        self.inspect()
        state = self.mounted._published_currentness
        index = self.mounted.profile_preparations
        with (
            patch.object(index, "close", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            self.mounted._close_profile_preparations()
        self.assertTrue(state.closed)
        self.assertIsNone(state.reader._connection)
