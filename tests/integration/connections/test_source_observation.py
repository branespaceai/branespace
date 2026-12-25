"""Connection reads share one local observation without retaining later authority."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.tools.native import provider_options as native_options
from branespace.app.services.agents.tools.native.provider_options import _connection_is_ready
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    AgentToolProviderAuthorityDescriptor,
)
from branespace.app.services.governance.connection_context import (
    ModelProviderOptionsContext,
    RuntimeConnectionResolutionError,
)
from branespace.app.services.governance.connection_context import queries as context_queries
from branespace.app.services.governance.connections import disable_connection
from branespace.app.services.governance.connections.lifecycle import (
    contract_resolution as contracts,
)
from branespace.app.services.governance.connections.lifecycle import queries as defaults
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginDiscovery
from tests.integration.connections.test_runtime_connection_context import (
    RecordingReadableVault,
    create_openai_default_connection,
    openai_context,
)
from tests.support.connections.fixtures import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
    read_events,
)
from tests.support.substrate.home import sqlite_storage_provider


class ConnectionSourceObservationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="branespace-connection-observation-")
        self.addCleanup(temporary.cleanup)
        self.home = initialized_home(temporary.name)
        activate_openai_plugin(self.home)
        self.created = create_openai_default_connection(self.home)
        self.vault = RecordingReadableVault({"env:OPENAI_API_KEY": "fixture-only-secret"})

    def resolved_type(self, **extra):
        return contracts.resolve_activated_connection_type(
            self.home,
            PLUGIN_SOURCE_ROOTS,
            OPENAI_CONNECTION_TYPE_ID,
            storage_provider=sqlite_storage_provider(self.home),
            **extra,
        )

    def default(self, **extra):
        return defaults.resolve_global_default_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            **extra,
        )

    def settings_context(self):
        context = ModelProviderOptionsContext(
            storage_provider=sqlite_storage_provider(self.home),
            app_home=self.home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            selected_provider_plugin_id=OPENAI_PLUGIN_ID,
            bound_connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        )
        self.addCleanup(context._invalidate_operation_scope)
        return context

    def test_runtime_settings_and_native_reads_discover_once_per_new_resolution(self):
        before = read_events(self.home)
        runtime = openai_context(self.home, self.vault)
        self.addCleanup(runtime._invalidate_operation_scope)
        authority = AgentToolProviderAuthorityDescriptor(
            provider_id=OPENAI_PLUGIN_ID + ".web_search",
            provider_plugin_id=OPENAI_PLUGIN_ID,
            capability_name="web.search",
            provider_class="cloud_api",
            data_egress_class="external_provider",
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        )

        def settings():
            return self.settings_context().require_bound_connection_settings()

        def native():
            self.assertTrue(
                _connection_is_ready(
                    storage_provider=sqlite_storage_provider(self.home),
                    app_home=self.home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    authority=authority,
                    vault=self.vault,
                )
            )

        for name, invoke in (
            ("runtime", lambda: runtime.require_default_connection(OPENAI_CONNECTION_TYPE_ID)),
            ("settings", settings),
            ("native", native),
        ):
            for count in (1, 8):
                with (
                    self.subTest(path=name, count=count),
                    patch.object(
                        contracts,
                        "discover_source_plugins",
                        wraps=contracts.discover_source_plugins,
                    ) as discover,
                    patch.object(context_queries, "discover_source_plugins", side_effect=discover),
                    patch.object(native_options, "discover_source_plugins", side_effect=discover),
                ):
                    for _ in range(count):
                        invoke()
                    self.assertEqual(discover.call_count, count)
        self.assertEqual(read_events(self.home), before)
        self.assertEqual(self.vault.read_refs, [])

    def test_next_provider_callback_observes_disabled_default(self):
        runtime = openai_context(self.home, self.vault)
        self.addCleanup(runtime._invalidate_operation_scope)
        runtime.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
        disable_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            connection_id=self.created.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with (
            patch.object(
                contracts, "discover_source_plugins", wraps=contracts.discover_source_plugins
            ) as discover,
            patch.object(context_queries, "discover_source_plugins", side_effect=discover),
            patch.object(native_options, "discover_source_plugins", side_effect=discover),
            self.assertRaises(RuntimeConnectionResolutionError),
        ):
            runtime.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(discover.call_count, 1)
        with self.assertRaises(RuntimeConnectionResolutionError):
            self.settings_context().require_bound_connection_settings()
        self.assertEqual(self.vault.read_refs, [])

    def test_shared_inert_discovery_still_reads_current_plugin_lifecycle(self):
        discovery = contracts.discover_source_plugins(PLUGIN_SOURCE_ROOTS)
        expected = self.resolved_type()
        with patch.object(contracts, "discover_source_plugins") as repeated:
            self.assertEqual(self.resolved_type(_source_discovery=discovery), expected)
            repeated.assert_not_called()
        disable_plugin(
            home=self.home,
            plugin_id=OPENAI_PLUGIN_ID,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with (
            patch.object(contracts, "discover_source_plugins") as repeated,
            self.assertRaises(contracts.ConnectionContractResolutionError),
        ):
            self.resolved_type(_source_discovery=discovery)
        repeated.assert_not_called()

    def test_connection_reads_only_its_declarers_and_keeps_duplicate_candidates(self):
        from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore

        discovery = contracts.discover_source_plugins(PLUGIN_SOURCE_ROOTS)
        candidates = contracts.discover_activation_manifest_candidates(discovery)
        selected = next(item for item in candidates if item.plugin_id == OPENAI_PLUGIN_ID)
        source = next(item for item in discovery.records if item.manifest.id == OPENAI_PLUGIN_ID)
        other = replace(selected.manifest, id="fixture.duplicate")
        discovery = replace(
            discovery, records=(*discovery.records, replace(source, manifest=other))
        )
        candidates = (*candidates, replace(selected, plugin_id=other.id, manifest=other))
        original = SQLitePluginLifecycleStore.current_activation_facts
        selectors = []

        def read(store, *, plugin_ids=None):
            selectors.append(plugin_ids)
            return original(store, plugin_ids=plugin_ids)

        with patch.object(SQLitePluginLifecycleStore, "current_activation_facts", read):
            result = self.resolved_type(
                _source_discovery=discovery, _activation_candidates=candidates
            )
        self.assertEqual(result.plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(selectors, [tuple(sorted((OPENAI_PLUGIN_ID, other.id)))])

    def test_shared_discovery_requires_exact_immutable_container_shape(self):
        for observation in (
            object(),
            SourcePluginDiscovery(records=[]),
            SourcePluginDiscovery(errors=[]),
            SourcePluginDiscovery(conflicts=[]),
            SourcePluginDiscovery(records=(object(),)),
        ):
            with (
                self.subTest(observation=type(observation).__name__),
                self.assertRaises(contracts.ConnectionContractResolutionUnavailable),
            ):
                self.resolved_type(_source_discovery=observation)

    def test_wrong_shared_connection_type_is_rejected_without_rediscovery(self):
        resolved = self.resolved_type()
        for observed in (
            object(),
            replace(resolved, connection_type_id=OPENAI_PLUGIN_ID + ".other"),
        ):
            with (
                self.subTest(observed=type(observed).__name__),
                patch.object(
                    defaults, "resolve_activated_connection_type_in_session"
                ) as rediscover,
                self.assertRaises(defaults.ConnectionQueryError),
            ):
                self.default(_resolved_connection_type=observed)
            rediscover.assert_not_called()

    def test_shared_type_preserves_default_metadata_validation(self):
        resolved = self.resolved_type()
        original = {
            "display_name": self.created.display_name,
            "connection_type_id": self.created.connection_type_id,
            "declaring_plugin_id": self.created.declaring_plugin_id,
            "connection_type_digest": self.created.connection_type_digest,
            "settings": self.created.settings,
            "secret_refs": self.created.secret_refs,
        }
        for changes in (
            {"declaring_plugin_id": "ai.example.other"},
            {"connection_type_digest": "sha256:" + "b" * 64},
            {"settings": {"unexpected_setting": True}},
            {"secret_refs": {}},
        ):
            with self.subTest(changes=tuple(changes)):
                with closing(connect_database(database_path(self.home))) as connection:
                    SQLiteConnectionStore(connection).update(
                        connection_id=self.created.connection_id, **(original | changes)
                    )
                result = self.default(_resolved_connection_type=resolved)
                self.assertFalse(result.available)
                self.assertIsNone(result.connection)
                self.assertEqual(result.default_connection_id, self.created.connection_id)

    def test_standalone_missing_default_still_needs_no_type_discovery(self):
        with patch.object(defaults, "resolve_activated_connection_type_in_session") as resolve:
            result = defaults.resolve_global_default_connection(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_PLUGIN_ID + ".unconfigured",
            )
        self.assertFalse(result.available)
        self.assertEqual(result.reason, "no default connection")
        resolve.assert_not_called()

    def test_pure_activated_projection_preserves_absence_and_duplicate_rejection(self):
        current = contracts.currently_activated_plugin_manifests
        captured = []

        def capture(**kwargs):
            activated = current(**kwargs)
            captured.append(activated)
            return activated

        with patch.object(contracts, "currently_activated_plugin_manifests", capture):
            expected = self.resolved_type()
        activated = captured[0]
        resolve = contracts._resolve_connection_type_from_activated
        self.assertEqual(resolve(activated, OPENAI_CONNECTION_TYPE_ID), expected)

        (owner,) = activated
        manifest = replace(owner.manifest, id="fixture.other")
        other = replace(
            owner,
            plugin_id=manifest.id,
            manifest=manifest,
            manifest_digest=manifest_contract_digest(manifest),
        )
        self.assertEqual(
            resolve((other,), OPENAI_CONNECTION_TYPE_ID), replace(expected, plugin_id=manifest.id)
        )
        for rows in ((), activated + activated, (owner, other), (other, owner)):
            with (
                self.subTest(owners=[row.plugin_id for row in rows]),
                self.assertRaises(contracts.ConnectionContractResolutionError),
            ):
                resolve(rows, OPENAI_CONNECTION_TYPE_ID)


class MountedConnectionReadinessTests(unittest.TestCase):
    def test_http_default_uses_published_contract_until_canonical_lifecycle_changes(self):
        from fastapi.testclient import TestClient

        from branespace.app.server.application.main import create_server_app
        from tests.integration.onboarding.test_first_run_runtime_expansion import (
            AUTHORIZATION,
            OLLAMA_PLUGIN_ID,
            stage_first_run_bundle_catalogs,
        )

        with (
            tempfile.TemporaryDirectory() as directory,
            patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="local-secret",
            ),
        ):
            root = Path(directory)
            home = initialized_home(root / "home")
            roots = stage_first_run_bundle_catalogs(root / "plugins")
            with TestClient(create_server_app(app_home=home, plugin_source_roots=roots)) as client:
                prepared = client.post(
                    "/api/v1/onboarding/prepare-provider",
                    headers=AUTHORIZATION,
                    json={
                        "provider_key": "ollama",
                        "settings": {"base_url": "http://127.0.0.1:9"},
                        "secret_values": {},
                    },
                )
                self.assertEqual(prepared.status_code, 200, prepared.text)
                before = client.get("/api/v1/connections", headers=AUTHORIZATION)
                self.assertEqual(before.status_code, 200, before.text)
                self.assertTrue(before.json()["defaults"][0]["available"])
                manifest_path = roots[1] / "provider.ollama/plugin.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest["version"] = "999.0.0"
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                events = read_events(home)
                current = client.get("/api/v1/connections", headers=AUTHORIZATION)
                self.assertEqual(current.status_code, 200, current.text)
                self.assertEqual(current.json(), before.json())
                self.assertEqual(read_events(home), events)
                disable_plugin(
                    home=home,
                    plugin_id=OLLAMA_PLUGIN_ID,
                    plugin_source_roots=roots,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                disabled = client.get("/api/v1/connections", headers=AUTHORIZATION)
                self.assertEqual(disabled.status_code, 200, disabled.text)
                self.assertFalse(disabled.json()["defaults"][0]["available"])
                self.assertEqual(disabled.json()["connections"], before.json()["connections"])
