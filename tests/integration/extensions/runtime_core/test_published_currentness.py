"""Loaded-release currentness follows committed lifecycle publications."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle import (
    PluginLifecycleIdentityConflict,
    disable_plugin,
    selected_activation,
)
from branespace.app.services.extensions.management.skills import commands as skills
from branespace.app.services.extensions.management.skills.packages import new_skill_document
from branespace.app.services.extensions.runtime.mounted import mounted_currentness as currentness
from branespace.app.services.extensions.runtime.mounted.observations import (
    observe_runtime_publications,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events import profile_preparation_changes as changes
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tests.support.extensions.runtime_publications import OTHER_PLUGIN as _OTHER
from tests.support.extensions.runtime_publications import SELECTED_PLUGIN as _SELECTED
from tests.support.extensions.runtime_publications import RuntimePublicationFixture
from tests.support.substrate.home import sqlite_storage_provider


class PublishedCurrentnessTests(RuntimePublicationFixture, unittest.TestCase):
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

    def borrow_observed(self, *, mounted=None, runtime=None, **overrides):
        arguments = dict(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted if mounted is None else mounted,
            runtime=self.loading if runtime is None else runtime,
        )
        arguments.update(overrides)
        return currentness._borrow_observed_runtime_sources(**arguments)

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

    def test_publication_parses_each_manifest_once_and_lends_independent_graphs(self):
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

    def test_read_failure_discards_connection_then_recovers(self):
        from branespace.data_layer.common.transactions import admission_rows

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

    def save_skill(self, **expected):
        return skills.install_skill_package(
            home=self.home,
            roots=self.roots,
            storage_provider=sqlite_storage_provider(self.home),
            command_origin="local.http",
            actor_id=None,
            files={
                "review/SKILL.md": new_skill_document(
                    name="review", description="Review", instructions="Review text."
                )
            },
            **expected,
        )

    def test_skill_save_cannot_clear_a_concurrent_executable_revocation(self):
        enable = skills.enable_plugin

        def interleave(**kwargs):
            # Installation is committed, activation has not yet started.
            self.assertIs(self.inspect(strict=True), self.loading)
            with ThreadPoolExecutor(1) as pool:
                pool.submit(self.disable, _SELECTED).result(timeout=5)
            with self.assertRaises(ValueError):
                self.inspect(strict=True)
            return enable(**kwargs)

        with patch.object(skills, "enable_plugin", interleave):
            self.save_skill()
        self.assertIn(("plugin_runtime", _SELECTED), self.runtime_changes().changed_keys)
        with self.assertRaises(ValueError):
            self.inspect(strict=True)

    def test_managed_name_and_skill_declarations_cannot_hide_a_python_entrypoint(self):
        saved = self.save_skill()
        plugin_id = saved["plugin_id"]
        self.assertIs(self.inspect(strict=True), self.loading)
        source = self.home / "plugins" / plugin_id / "plugin.json"
        value = json.loads(source.read_text())
        value["entrypoints"] = {"python": "runtime:register"}
        source.write_text(json.dumps(value))
        result = disable_plugin(
            home=self.home,
            plugin_source_roots=(self.home / "plugins",),
            command_origin="local.cli",
            plugin_id=plugin_id,
        )
        self.assertIsNone(result.managed_skill_manifest_digest)
        self.assertIn(("plugin_runtime", plugin_id), self.runtime_changes().changed_keys)
        with self.assertRaises(ValueError):
            self.inspect(strict=True)

    def test_unreviewed_same_version_substitution_cannot_inherit_a_skill_exemption(self):
        plugin_id = self.save_skill()["plugin_id"]
        source = self.home / "plugins" / plugin_id / "plugin.json"
        value = json.loads(source.read_text())
        value["skills"][0]["description"] = "Unreviewed change"
        source.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, "installed skill changed"):
            self.save_skill(
                plugin_id=plugin_id,
                expected_manifest_digest=manifest_contract_digest(
                    PluginManifest.from_mapping(value)
                ),
            )
        self.assertEqual(json.loads(source.read_text()), value)
        self.assertIs(self.inspect(strict=True), self.loading)
        result = disable_plugin(
            home=self.home,
            plugin_source_roots=(self.home / "plugins",),
            command_origin="local.cli",
            plugin_id=plugin_id,
        )
        self.assertIsNone(result.managed_skill_manifest_digest)
        self.assertIn(("plugin_runtime", plugin_id), self.runtime_changes().changed_keys)

    def test_managed_save_binds_each_transition_and_activation_candidate_to_its_input(self):
        for owner, phase in (
            (skills, "install_plugin"),
            (skills, "enable_plugin"),
            (skills, "activate_plugin"),
            (selected_activation, "discover_activation_manifest_candidates"),
        ):
            original = getattr(owner, phase)

            def substitute(*args, original=original, **kwargs):
                if args:
                    plugin_id = next(
                        item.manifest.id
                        for item in args[0].records
                        if item.manifest.id.startswith("local.skills.")
                        and not item.manifest.entrypoints
                    )
                else:
                    plugin_id = kwargs["plugin_id"]
                source = self.home / "plugins" / plugin_id / "plugin.json"
                value = json.loads(source.read_text())
                value["entrypoints"] = {"python": "fixture:register"}
                source.write_text(json.dumps(value))
                return original(*args, **kwargs)

            with self.subTest(phase=phase), patch.object(owner, phase, substitute):
                with self.assertRaises(PluginLifecycleIdentityConflict):
                    self.save_skill()
                self.assertIs(self.inspect(strict=True), self.loading)

    def test_managed_save_stops_before_a_phase_without_verified_discovery(self):
        for command in ("enable_plugin", "activate_plugin"):
            original = getattr(skills, command)

            def with_invalid_catalog(*, original=original, **kwargs):
                bad = self.roots[0] / "broken"
                bad.mkdir()
                (bad / "plugin.json").write_text("{}")
                try:
                    return original(**kwargs)
                finally:
                    bad.rename(self.home / kwargs["plugin_id"])

            with self.subTest(command=command), patch.object(skills, command, with_invalid_catalog):
                with self.assertRaisesRegex(ValueError, "managed skill changed"):
                    self.save_skill()
                self.assertIs(self.inspect(strict=True), self.loading)

    def test_older_observation_checks_a_concurrent_revocation_before_release(self):
        publication = self.publication()

        def revoke():
            self.disable(_SELECTED)
            with self.assertRaises(ValueError):
                self.require_publication(publication)

        with (
            ThreadPoolExecutor(1) as workers,
            self.assertRaises(ValueError),
            observe_runtime_publications((publication,)) as observation,
        ):
            self.require_publication(publication, observation)
            workers.submit(revoke).result(timeout=3)
            self.require_publication(publication, observation)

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
