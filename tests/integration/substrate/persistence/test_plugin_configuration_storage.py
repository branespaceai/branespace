"""Actual application commands and HTTP settings on both coherent providers."""

import json
import os
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.extensions.plugin_management.composition import (
    AppPluginSettingsService,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.settings.commands import (
    PluginSettingsRevisionConflictError,
    replace_plugin_settings,
)
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tests.integration.extensions.settings.test_http_plugin_settings import (
    create_plugin_settings_route_app,
)
from tests.support.extensions.http_plugins import write_manifest

PLUGIN = "ai.branespace.fixture.configuration"


class PluginConfigurationStorageContract:
    def prepare(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sources = self.home / "sources"
        self.manifest = self.sources / "fixture" / "plugin.json"
        write_manifest(
            self.manifest,
            plugin_id=PLUGIN,
            name="Fixture",
            entrypoints={"python": "fixture:Plugin"},
        )
        value = json.loads(self.manifest.read_text())
        value["settings_schema"] = {
            "type": "object",
            "properties": {"label": {"type": "string"}},
            "required": ["label"],
            "additionalProperties": False,
        }
        self.manifest.write_text(json.dumps(value))

    def install(self, provider=None):
        return install_plugin(
            home=self.home,
            plugin_id=PLUGIN,
            plugin_source_roots=(self.sources,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            storage_provider=self.provider if provider is None else provider,
        )

    def settings(self, label="first", expected=None, provider=None):
        return replace_plugin_settings(
            home=self.home,
            plugin_id=PLUGIN,
            plugin_source_roots=(self.sources,),
            settings={"label": label},
            expected_revision=expected,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            storage_provider=self.provider if provider is None else provider,
        )

    def activate_fixture(self):
        """Seed exact activation facts to test configuration, not runtime eligibility."""
        self.install()
        enable_plugin(
            home=self.home,
            plugin_id=PLUGIN,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            storage_provider=self.provider,
        )
        source = discover_source_plugins((self.sources,)).records[0]
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id=None,
                payload={
                    "plugin_id": PLUGIN,
                    "name": source.manifest.name,
                    "version": source.manifest.version,
                    "manifest_path": source.manifest_path,
                    "manifest_digest": manifest_contract_digest(source.manifest),
                },
            )

    def history(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return tuple(session.settings.history(plugin_id=PLUGIN))

    def test_settings_http_cas_and_history_survive_reopen(self):
        self.activate_fixture()
        service = AppPluginSettingsService(
            app_home=self.home,
            plugin_source_roots=(self.sources,),
            runtime_snapshot=PluginRuntimeLoadingResult.empty(),
            storage_provider=self.provider,
        )
        with TestClient(create_plugin_settings_route_app(service=service)) as client:
            path = f"/api/v1/plugin-settings/{PLUGIN}"
            headers = {"Authorization": "Bearer disposable-test"}
            first = client.put(
                path,
                headers=headers,
                json={"expected_revision": None, "settings": {"label": "first"}},
            )
            self.assertEqual(first.status_code, 200, first.text)
            stale = client.put(
                path,
                headers=headers,
                json={"expected_revision": None, "settings": {"label": "stale"}},
            )
            self.assertEqual(stale.status_code, 409)
            second = client.put(
                path,
                headers=headers,
                json={
                    "expected_revision": first.json()["revision"],
                    "settings": {"label": "second"},
                },
            )
            self.assertEqual(second.status_code, 200, second.text)
            self.assertEqual(
                client.get(path, headers=headers).json()["settings"], {"label": "second"}
            )
        self.assertEqual([row.settings["label"] for row in self.history()], ["first", "second"])

    def test_concurrent_settings_cas_publishes_one_revision(self):
        self.activate_fixture()

        def save(label):
            try:
                return self.settings(label).revision
            except PluginSettingsRevisionConflictError:
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            outcomes = tuple(workers.map(save, ("one", "two")))
        self.assertEqual(sum(item is not None for item in outcomes), 1)
        self.assertEqual(len(self.history()), 1)

    def test_unknown_outcome_retains_distinct_http_message(self):
        self.activate_fixture()
        selected = self.provider

        class UnknownProvider:
            @contextmanager
            def session(self, *, readonly=False):
                with selected.session(readonly=readonly) as session:
                    yield session
                    if not readonly:
                        raise TransactionRollbackOutcomeUnknownError("synthetic unknown")

        service = AppPluginSettingsService(
            app_home=self.home,
            plugin_source_roots=(self.sources,),
            runtime_snapshot=PluginRuntimeLoadingResult.empty(),
            storage_provider=UnknownProvider(),
        )
        with TestClient(create_plugin_settings_route_app(service=service)) as client:
            response = client.put(
                f"/api/v1/plugin-settings/{PLUGIN}",
                headers={"Authorization": "Bearer disposable-test"},
                json={"expected_revision": None, "settings": {"label": "first"}},
            )
        self.assertEqual(response.status_code, 503)
        self.assertIn("outcome is unknown", response.text)
        self.assertNotIn("synthetic unknown", response.text)


class SQLitePluginConfigurationStorageTests(PluginConfigurationStorageContract, unittest.TestCase):
    def setUp(self):
        self.prepare()
        initialize_selected_core(self.home)
        self.provider = self.enterContext(
            select_core_storage(self.home)
        ).plugin_configuration_storage()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLPluginConfigurationStorageTests(
    PluginConfigurationStorageContract, unittest.TestCase
):
    def setUp(self):
        from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
        from branespace.data_layer.postgresql.database.schema import initialize_conversation_proof
        from branespace.data_layer.postgresql.extensions.composition import (
            PostgreSQLPluginConfigurationProofProvider,
        )

        self.prepare()
        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if line and not line.startswith("#")
        )
        destination = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=settings["POSTGRES_DB"],
            user=settings["POSTGRES_USER"],
            namespace="rd_configuration_" + uuid.uuid4().hex,
            password=lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.provider = PostgreSQLPluginConfigurationProofProvider(
            destination, initialize_conversation_proof(destination)
        )
