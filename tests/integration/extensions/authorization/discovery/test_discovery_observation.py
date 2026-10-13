"""One fresh source observation per OAuth input join, without retaining authority."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import closing, contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.extensions.runtime.loading.dtos import PluginRuntimeLoadState
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
    _MountedRuntimeNamespaceChanged,
)
from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.app.services.governance.authorizations.ceremony.sources import (
    OAuthDiscoverySourceUnavailable,
    inspect_oauth_discovery_source,
)
from branespace.app.services.governance.connections import update_connection
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_STEWARD_PLUGIN_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
    REGISTRATION_PUBLISHED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
    SELECTION_PUBLISHED_EVENT,
)
from tests.integration.extensions.mcp_gateway.catalog.test_catalog_parent_reads import (
    allow_canonical_corruption,
)
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.contract_sidecars import base_manifest_data, install_and_activate
from tests.support.substrate.home import sqlite_session, sqlite_storage_provider

from . import test_discovery_sources as custom_fixture
from . import test_plugin_source as declared_fixture
from . import test_typed_source as typed_fixture


class _DiscoveryInspection:
    setUp = custom_fixture.OAuthDiscoverySourceTests.setUp
    commands_for = custom_fixture.OAuthDiscoverySourceTests.commands_for
    new_connection = custom_fixture.OAuthDiscoverySourceTests.new_connection
    registration_command = custom_fixture.OAuthDiscoverySourceTests.registration_command
    selection_setup = custom_fixture.OAuthDiscoverySourceTests.selection_setup
    review_patch = staticmethod(custom_fixture.OAuthDiscoverySourceTests.review_patch)
    selection_patch = staticmethod(custom_fixture.OAuthDiscoverySourceTests.selection_patch)

    @contextmanager
    def discoveries(self, *, materializers=False):
        # Imported aliases still execute this exact function body. Count that
        # body instead of coupling the test to the observation's private owner.
        targets = {discover_source_plugins.__code__}
        if materializers:
            targets.update(
                (
                    RuntimePublicationMetadata.source_discovery.__code__,
                    RuntimePublicationMetadata.materialize_activation_candidates.__code__,
                )
            )
        previous = sys.getprofile()
        calls = []

        def profile(frame, event, argument):
            if event == "call" and frame.f_code in targets:
                calls.append(frame.f_code.co_name)
            if previous is not None:
                previous(frame, event, argument)

        sys.setprofile(profile)
        try:
            yield calls
        finally:
            sys.setprofile(previous)

    def inspect_source(self, source, *, runtime=None, mounted=False):
        def inspect():
            generation = self.runtime if runtime is None else runtime
            source_fence = (
                _borrow_published_runtime_sources(
                    home=self.home,
                    plugin_source_roots=self.roots,
                    runtime=generation,
                    mounted_runtime=self.commands._mounted,
                )
                if mounted
                else nullcontext(None)
            )
            with (
                source_fence as source_inputs,
                closing(connect_existing_database(database_path(self.home))) as database,
            ):
                transactions = SQLiteUnitOfWork(database)
                with transactions.transaction():
                    return inspect_oauth_discovery_source(
                        home=self.home,
                        plugin_source_roots=self.roots,
                        runtime=generation,
                        source_id=source if type(source) is str else source.source_brane_id,
                        revision=None if type(source) is str else source.revision,
                        connection_id=self.connection.connection_id,
                        consumer_class=getattr(self, "consumer_class", "remote_mcp"),
                        callback_uri="http://127.0.0.1:8765/api/v1/oauth/callback",
                        _source_inputs=source_inputs,
                        storage_session=sqlite_session(database, transactions),
                    )

        with self.commands._mounted.open_operation_scope() as scope:
            return scope._run_while_active(inspect)

    def assert_fresh_join_twice(self, source, selection):
        before = last_event_sequence(self.home)
        with (
            self.discoveries() as discoveries,
            patch("socket.getaddrinfo", side_effect=AssertionError("inspection attempted DNS")),
        ):
            first = self.inspect_source(source)
            self.assertEqual(len(discoveries), 1)
            second = self.inspect_source(source)
            self.assertEqual(len(discoveries), 2)
        self.assertEqual(first, second)
        self.assertEqual(first.selection, selection)
        self.assertEqual(
            selection.payload["registration_id"], first.registration.payload["registration_id"]
        )
        self.assertEqual(selection.payload["registration_record_digest"], first.registration.digest)
        self.assertIs(first.origin.profile, self.runtime.authorization_profiles[0])
        self.assertIs(first.adapter_options[0], self.runtime.authorization_metadata_adapters[0])
        self.assertEqual(last_event_sequence(self.home), before)
        return first

    def assert_canonical_registration_required_after_join(self, source):
        original = self.inspect_source(source)
        before = last_event_sequence(self.home)
        with (
            closing(connect_existing_database(database_path(self.home))) as database,
            allow_canonical_corruption(database),
        ):
            row = database.execute(
                "SELECT sequence, actor_id FROM events WHERE event_type = ? "
                "AND json_extract(payload_json, '$.registration_id') = ?",
                (REGISTRATION_PUBLISHED_EVENT, original.registration.payload["registration_id"]),
            ).fetchone()
            self.assertIsNotNone(row)
            try:
                database.execute(
                    "UPDATE events SET actor_id = 'invalid.registration.actor' WHERE sequence = ?",
                    (row["sequence"],),
                )
                with self.assertRaises(OAuthDiscoverySourceUnavailable):
                    self.inspect_source(source)
                self.assertEqual(last_event_sequence(self.home), before)
            finally:
                database.execute(
                    "UPDATE events SET actor_id = ? WHERE sequence = ?",
                    (row["actor_id"], row["sequence"]),
                )
        self.assertEqual(self.inspect_source(source), original)
        self.assertEqual(last_event_sequence(self.home), before)


class CustomDiscoveryObservationTests(_DiscoveryInspection, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        custom_fixture.OAuthDiscoverySourceTests.setUpClass.__func__(cls)

    selected = custom_fixture.OAuthDiscoverySourceTests.selected

    def test_mounted_join_reuses_parsed_sources_but_rereads_registration_and_selection(self):
        source, registration, selection, *_ = self.selected()
        expected = self.inspect_source(source)
        self.assertEqual(self.inspect_source(source, mounted=True), expected)
        before = last_event_sequence(self.home)
        with (
            self.discoveries(materializers=True) as reads,
            patch("socket.getaddrinfo", side_effect=AssertionError("inspection attempted DNS")),
        ):
            for _ in range(2):
                self.assertEqual(self.inspect_source(source, mounted=True), expected)
            self.assertEqual(reads, [])
            for event_type, field, record in (
                (REGISTRATION_PUBLISHED_EVENT, "registration_id", registration),
                (SELECTION_PUBLISHED_EVENT, "selection_id", selection),
            ):
                with (
                    self.subTest(parent=field),
                    closing(connect_existing_database(database_path(self.home))) as database,
                    allow_canonical_corruption(database),
                ):
                    row = database.execute(
                        "SELECT sequence, actor_id FROM events WHERE event_type = ? "
                        "AND json_extract(payload_json, ?) = ?",
                        (event_type, "$." + field, record.payload[field]),
                    ).fetchone()
                    self.assertIsNotNone(row)
                    try:
                        database.execute(
                            "UPDATE events SET actor_id = 'invalid.oauth.actor' WHERE sequence = ?",
                            (row["sequence"],),
                        )
                        with self.assertRaises(OAuthDiscoverySourceUnavailable):
                            self.inspect_source(source, mounted=True)
                    finally:
                        database.execute(
                            "UPDATE events SET actor_id = ? WHERE sequence = ?",
                            (row["actor_id"], row["sequence"]),
                        )
                    self.assertEqual(self.inspect_source(source, mounted=True), expected)
            self.assertEqual(reads, [])
        self.assertEqual(last_event_sequence(self.home), before)

    def test_mounted_join_rereads_connection_and_custom_source_revisions(self):
        for parent in ("connection", "source"):
            with self.subTest(parent=parent):
                if parent == "source":
                    self.connection = self.new_connection()
                    self.body = self.body | {
                        "connection_id": self.connection.connection_id,
                        "idempotency_key": str(uuid4()),
                    }
                source, *_ = self.selected()
                self.assertEqual(
                    self.inspect_source(source, mounted=True), self.inspect_source(source)
                )
                if parent == "connection":
                    update_connection(
                        storage_provider=sqlite_storage_provider(self.home),
                        home=self.home,
                        plugin_source_roots=self.roots,
                        connection_id=self.connection.connection_id,
                        display_name="Changed after mounted inspection",
                        settings={"endpoint": "https://mcp.example/mcp"},
                        secret_refs={},
                        command_origin="local.cli",
                    )
                    rejected = (source,)
                else:
                    updated = self.commands.update(
                        **(
                            self.body
                            | {
                                "source_brane_id": source.source_brane_id,
                                "expected_revision": source.revision,
                                "idempotency_key": str(uuid4()),
                                "public_name": "Changed after mounted inspection",
                            }
                        )
                    ).source
                    rejected = (source, updated)
                before = last_event_sequence(self.home)
                with self.discoveries(materializers=True) as reads:
                    for item in rejected:
                        with self.assertRaises(OAuthDiscoverySourceUnavailable):
                            self.inspect_source(item, mounted=True)
                    self.assertEqual(reads, [])
                self.assertEqual(last_event_sequence(self.home), before)

    def test_mounted_join_cannot_reuse_a_restored_activation_namespace(self):
        source, *_ = self.selected()
        expected = self.inspect_source(source, mounted=True)
        arguments = {
            "home": self.home,
            "plugin_id": OAUTH_STEWARD_PLUGIN_ID,
            "plugin_source_roots": self.roots,
            "command_origin": "local.cli",
        }
        disable_plugin(**arguments)
        enable_plugin(**arguments)
        self.assertTrue(activate_plugin(**arguments).activated)
        # The same release and current parents still join without a mounted
        # publication. Its committed disable/restore history forbids reuse.
        self.assertEqual(self.inspect_source(source), expected)
        before = last_event_sequence(self.home)
        with self.discoveries(materializers=True) as reads:
            for _ in range(2):
                with self.assertRaises(_MountedRuntimeNamespaceChanged):
                    self.inspect_source(source, mounted=True)
            self.assertEqual(reads, [])
        self.assertEqual(last_event_sequence(self.home), before)

    def test_cold_ineligible_publication_keeps_full_join_but_rejects_later_invalidation(self):
        source, *_ = self.selected()
        temporary = tempfile.TemporaryDirectory(prefix="unrelated-oauth-", dir=self.roots[0])
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        plugin_id = "ai.fixture.unrelated.oauth_observation"
        body = base_manifest_data(
            plugin_id=plugin_id,
            plugin_type="feature",
            entrypoints={"python": "fixture_oauth_unrelated_runtime:register"},
            capabilities={"provides": [], "requires": []},
        ) | {"runtime_artifacts": ["fixture_oauth_unrelated_runtime.py"]}
        path = directory / "plugin.json"
        path.write_text(json.dumps(body))
        (directory / "fixture_oauth_unrelated_runtime.py").write_text(
            "raise RuntimeError('disposable unrelated import failure')\n"
        )
        staged = stage_plugin_runtime_artifacts(
            app_home=self.home,
            plugin_id=plugin_id,
            source_root=directory,
            artifact_paths=tuple(body["runtime_artifacts"]),
        )
        install_and_activate(
            app_home=self.home,
            source_root=self.roots[0],
            manifest_path=path,
            manifest=PluginManifest.from_mapping(body),
            runtime_artifact_revision=staged.runtime_artifact_revision,
        )
        self.runtime = load_plugin_runtime_providers(home=self.home, plugin_source_roots=self.roots)
        failed = tuple(item for item in self.runtime.plugin_results if item.plugin_id == plugin_id)
        self.assertEqual(len(failed), 1)
        self.assertIs(failed[0].state, PluginRuntimeLoadState.FAILED_IMPORT)
        self.commands = self.commands_for(self.runtime)
        expected = self.inspect_source(source)
        self.assertEqual(self.inspect_source(source, mounted=True), expected)
        self.assertFalse(self.commands._mounted._published_currentness.namespace_ready)
        before = last_event_sequence(self.home)
        with self.discoveries(materializers=True) as reads:
            for _ in range(2):
                self.assertEqual(self.inspect_source(source, mounted=True), expected)
            self.assertEqual(reads, ["discover_source_plugins", "discover_source_plugins"])
        self.assertEqual(last_event_sequence(self.home), before)
        disable_plugin(
            home=self.home,
            plugin_id=plugin_id,
            plugin_source_roots=self.roots,
            command_origin="local.cli",
        )
        self.assertEqual(self.inspect_source(source), expected)
        before = last_event_sequence(self.home)
        with self.discoveries(materializers=True) as reads:
            with self.assertRaises(_MountedRuntimeNamespaceChanged):
                self.inspect_source(source, mounted=True)
            self.assertEqual(reads, [])
        self.assertEqual(last_event_sequence(self.home), before)

    def test_custom_source_uses_one_fresh_observation_on_each_inspection(self):
        source, registration, selection, *_ = self.selected()
        result = self.assert_fresh_join_twice(source, selection)
        self.assertEqual(result.registration, registration)
        self.assertEqual(registration.payload["origin"]["source_revision"], source.revision)
        self.assertEqual(
            registration.payload["origin"]["source_relation_digest"], source.relation_digest
        )

    def test_changed_source_manifest_cannot_reuse_the_previous_observation(self):
        source, *_ = self.selected()
        path = self.roots[0] / "integration.mcp" / "plugin.json"
        original = path.read_bytes()
        before = last_event_sequence(self.home)
        with self.discoveries() as discoveries:
            expected = self.inspect_source(source)
            self.assertEqual(len(discoveries), 1)
            try:
                manifest = json.loads(original)
                manifest["name"] += " changed after observation"
                path.write_text(json.dumps(manifest))
                with self.assertRaises(OAuthDiscoverySourceUnavailable):
                    self.inspect_source(source)
                self.assertEqual(len(discoveries), 2)
            finally:
                path.write_bytes(original)
            self.assertEqual(self.inspect_source(source), expected)
            self.assertEqual(len(discoveries), 3)
            for label, contents in (
                ("unrelated malformed manifest", b"{"),
                ("duplicate owner", original),
            ):
                with self.subTest(source=label):
                    with tempfile.TemporaryDirectory(
                        prefix="discovery-global-error-", dir=self.roots[0]
                    ) as temporary:
                        (Path(temporary) / "plugin.json").write_bytes(contents)
                        with self.assertRaises(OAuthDiscoverySourceUnavailable):
                            self.inspect_source(source)
                    self.assertEqual(self.inspect_source(source), expected)
            self.assertEqual(len(discoveries), 7)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_canonical_profile_deactivation_rejects_unchanged_mounted_facets(self):
        source, *_ = self.selected()
        expected = self.inspect_source(source)
        disable_plugin(
            home=self.home,
            plugin_id=OAUTH_STEWARD_PLUGIN_ID,
            plugin_source_roots=self.roots,
            command_origin="local.cli",
        )
        before = last_event_sequence(self.home)
        self.assertIs(expected.origin.profile, self.runtime.authorization_profiles[0])
        with self.assertRaises(OAuthDiscoverySourceUnavailable):
            self.inspect_source(source)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_warmed_join_still_requires_exact_mounted_profile_and_adapter(self):
        source, *_ = self.selected()
        self.inspect_source(source)
        profile = self.runtime.authorization_profiles[0]
        adapter = self.runtime.authorization_metadata_adapters[0]
        changed = "sha256:" + "1" * 64
        for index, replacement in enumerate(
            (
                replace(self.runtime, authorization_profiles=()),
                replace(
                    self.runtime,
                    authorization_profiles=(replace(profile, activated_manifest_digest=changed),),
                ),
                replace(self.runtime, authorization_metadata_adapters=()),
                replace(
                    self.runtime,
                    authorization_metadata_adapters=(
                        replace(adapter, activated_manifest_digest=changed),
                    ),
                ),
                replace(self.runtime, authorization_metadata_adapters=(adapter, adapter)),
            )
        ):
            with self.subTest(variation=index), self.assertRaises(OAuthDiscoverySourceUnavailable):
                self.inspect_source(source, runtime=replacement)

    def test_custom_registration_still_requires_its_canonical_actor(self):
        source, *_ = self.selected()
        self.assert_canonical_registration_required_after_join(source)


class DeclaredDiscoveryObservationTests(_DiscoveryInspection, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        declared_fixture.PluginMcpOAuthTests.setUpClass.__func__(cls)

    selected = declared_fixture.PluginMcpOAuthTests.selected

    def test_declared_source_uses_one_fresh_observation_and_keeps_registration_ancestry(self):
        source, selection = self.selected()
        result = self.assert_fresh_join_twice(source, selection)
        self.assertEqual(
            result.registration.payload["origin"]["origin_class"], "plugin_declaration"
        )
        self.assertEqual(
            result.registration.payload["origin"]["activated_manifest_digest"],
            result.origin.source.owner.activated_manifest_digest,
        )

    def test_canonical_adapter_owner_deactivation_rejects_retained_adapter(self):
        source, _ = self.selected()
        expected = self.inspect_source(source)
        adapter = expected.adapter_options[0]
        disable_plugin(
            home=self.home,
            plugin_id=adapter.plugin_id,
            plugin_source_roots=self.roots,
            command_origin="local.cli",
        )
        before = last_event_sequence(self.home)
        self.assertIs(adapter, self.runtime.authorization_metadata_adapters[0])
        with self.assertRaises(OAuthDiscoverySourceUnavailable):
            self.inspect_source(source)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_declared_registration_still_requires_its_canonical_actor(self):
        source, _ = self.selected()
        self.assert_canonical_registration_required_after_join(source)


class TypedDiscoveryObservationTests(_DiscoveryInspection, unittest.TestCase):
    consumer_class = "typed_capability"
    selected = declared_fixture.PluginMcpOAuthTests.selected

    @classmethod
    def setUpClass(cls):
        typed_fixture.TypedOAuthSourceTests.setUpClass.__func__(cls)

    def test_typed_resource_uses_the_same_fresh_observation_without_losing_its_consumer(self):
        source, selection = self.selected()
        result = self.assert_fresh_join_twice(source, selection)
        self.assertEqual(result.origin.consumer_class, "typed_capability")
        self.assertEqual(result.origin.source.owner.descriptor.payload["provider_id"], source)
