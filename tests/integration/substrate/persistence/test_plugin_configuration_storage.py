"""Actual application commands and HTTP settings on both coherent providers."""

import json
import os
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.extensions.plugin_management.composition import (
    AppPluginSettingsService,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    PluginActivationCommandError,
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.lifecycle.queries import (
    list_plugins,
    preflight_plugins,
)
from branespace.app.services.extensions.management.settings.commands import (
    PluginSettingsRevisionConflictError,
    PluginSettingsUnavailableError,
    replace_plugin_settings,
)
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.kernel.domain.extensions.plugin_settings import PLUGIN_SETTINGS_REPLACED_EVENT_TYPE
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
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

    def test_lifecycle_service_roundtrip_and_release_replacement(self):
        first = self.install()
        self.assertEqual(first.state, "installed")
        self.assertTrue(self.install().already_installed)
        for command, state in ((enable_plugin, "enabled"), (disable_plugin, "disabled")):
            result = command(
                home=self.home,
                plugin_id=PLUGIN,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=self.provider,
            )
            self.assertEqual(result.state, state)
        value = json.loads(self.manifest.read_text())
        value["version"] = "0.2.0"
        self.manifest.write_text(json.dumps(value))
        replaced = self.install()
        self.assertTrue(replaced.release_replaced)
        self.assertEqual(replaced.state, "installed")
        listed = list_plugins(
            home=self.home, plugin_source_roots=(self.sources,), storage_provider=self.provider
        )
        self.assertIsNone(listed.lifecycle_error)
        self.assertEqual(listed.entries[0].lifecycle_version, "0.2.0")

    def test_foreign_participant_rejected_before_writes(self):
        with self.provider.session() as first, self.provider.session(readonly=True) as second:
            first.settings = second.settings
            with self.assertRaises(TransactionScopeError), first.transaction():
                self.fail("foreign participant reached the transaction body")
        self.assertEqual(
            list_plugins(
                home=self.home, plugin_source_roots=(self.sources,), storage_provider=self.provider
            ).lifecycle_record_count,
            0,
        )

    def test_falsy_explicit_provider_is_selected(self):
        selected = self.provider

        class FalsyProvider:
            def __bool__(self):
                return False

            def session(self, *, readonly=False):
                return selected.session(readonly=readonly)

        self.assertEqual(self.install(FalsyProvider()).plugin_id, PLUGIN)

    def test_foreign_read_participants_cannot_escape_selected_snapshot(self):
        for name in ("lifecycle", "settings", "events"):
            with (
                self.subTest(name=name),
                self.provider.session() as first,
                self.provider.session(readonly=True) as second,
            ):
                setattr(first, name, getattr(second, name))
                with self.assertRaises(TransactionScopeError), first.read_snapshot():
                    self.fail("foreign read participant entered snapshot")
            with (
                self.subTest(name=name, stage="exit"),
                self.provider.session() as first,
                self.provider.session(readonly=True) as second,
                self.assertRaises(TransactionScopeError),
                first.read_snapshot(),
            ):
                setattr(first, name, getattr(second, name))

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

    def test_failed_projection_rolls_back_canonical_settings_event(self):
        self.activate_fixture()
        selected = self.provider

        class FailingProvider:
            @contextmanager
            def session(self, *, readonly=False):
                with selected.session(readonly=readonly) as session:
                    if readonly:
                        yield session
                    else:
                        with patch.object(
                            session.settings,
                            "upsert",
                            side_effect=PluginConfigurationStorageError("injected"),
                        ):
                            yield session

        with self.assertRaises(PluginSettingsUnavailableError):
            self.settings(provider=FailingProvider())
        self.assertEqual(self.history(), ())
        with self.provider.session(readonly=True) as session:
            self.assertEqual(
                session.events.list_events_by_type(
                    event_types=(PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,)
                ),
                (),
            )

    def test_incomplete_activation_is_explicitly_unsupported(self):
        self.install()
        with self.assertRaisesRegex(PluginConfigurationStorageError, "configuration-only"):
            preflight_plugins(
                home=self.home, plugin_source_roots=(self.sources,), storage_provider=self.provider
            )
        with self.assertRaisesRegex(PluginActivationCommandError, "configuration-only"):
            activate_plugin(
                home=self.home,
                plugin_id=PLUGIN,
                plugin_source_roots=(self.sources,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=self.provider,
            )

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
