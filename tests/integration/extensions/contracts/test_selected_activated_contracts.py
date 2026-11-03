"""Activated connection/plugin contracts read the captured canonical store."""

import json
import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from branespace.app.server.features.extensions.plugin_management.composition import (
    AppActivatedPluginContractReader,
)
from branespace.app.services.extensions.management.activated_contracts import (
    list_activated_plugin_contracts,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from tests.integration.substrate.operational import test_notifications_http as http
from tests.integration.substrate.status import test_selected_notifications as inbox
from tests.support.extensions.runtime_artifacts import PLUGIN_ID, write_plugin_release


class SelectedContractCatalog:
    initialize = inbox.SelectedInboxContract.initialize
    events = inbox.SelectedInboxContract.events

    def activate(self):
        self.root = self.home / "plugins"
        self.manifest = write_plugin_release(
            self.root,
            version="0.1.0",
            artifact_contents={"runtime.py": b'raise AssertionError("catalog imported runtime")\n'},
            declared_paths=("runtime.py",),
        )
        data = json.loads(self.manifest.read_text())
        data["event_types"] = ["fixture.changed"]
        data["brane_types"] = ["fixture.item"]
        self.manifest.write_text(json.dumps(data))
        arguments = dict(
            home=self.home,
            plugin_id=PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        install_plugin(plugin_source_roots=(self.root,), **arguments)
        enable_plugin(**arguments)
        result = activate_plugin(plugin_source_roots=(self.root,), **arguments)
        self.assertTrue(result.activated, result.failure_code)

    def read(self, **kwargs):
        return list_activated_plugin_contracts(
            home=self.home,
            plugin_source_roots=(self.root,),
            **({"storage_provider": self.reopen()} | kwargs),
        )

    def test_actual_activation_is_read_without_import_or_mutation(self):
        self.activate()
        before = self.events()
        result = self.read()
        self.assertIsNone(result.lifecycle_error)
        self.assertIsNone(result.activation_error)
        self.assertEqual(result.activated_plugin_count, 1)
        self.assertEqual(
            {item.contract_name for item in result.contracts}, {"fixture.changed", "fixture.item"}
        )
        self.assertEqual(self.events(), before)

    def test_http_reader_retains_provider_when_its_home_has_no_database(self):
        self.activate()
        before = self.events()
        reader = AppActivatedPluginContractReader(
            app_home=self.home / "another-home",
            plugin_source_roots=(self.root,),
            storage_provider=self.reopen(),
        )
        with http.TestClient(
            http.create_asgi_app(
                services=http.HttpServices(
                    status_service=http.StaticStatusService(http.KernelStatus(checks=())),
                    activated_plugin_contract_reader=reader,
                )
            )
        ) as client:
            response = client.get("/api/v1/activated-plugin-contracts")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["activated_plugin_count"], 1)
        self.assertEqual(response.json()["event_type_count"], 1)
        self.assertEqual(self.events(), before)
        self.assertFalse((self.home / "another-home").exists())

    def test_disabled_and_source_changed_plugins_do_not_retain_contracts(self):
        self.activate()
        manifest = json.loads(self.manifest.read_text())
        manifest["version"] = "0.2.0"
        self.manifest.write_text(json.dumps(manifest))
        self.assertEqual(self.read().activated_plugin_count, 0)
        manifest["version"] = "0.1.0"
        self.manifest.write_text(json.dumps(manifest))
        self.assertEqual(self.read().activated_plugin_count, 1)
        disable_plugin(
            home=self.home,
            plugin_id=PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        self.assertEqual(self.read().contracts, ())

    def test_snapshot_exit_failure_withholds_every_activation(self):
        self.activate()
        provider = self.reopen()
        before = self.events()

        class Unsettled:
            def runtime_catalog_facts(self):
                provider.runtime_catalog_facts()
                raise RuntimeError("synthetic private native detail")

        result = self.read(storage_provider=Unsettled())
        self.assertEqual(result.activated_plugins, ())
        self.assertEqual(result.contracts, ())
        self.assertEqual(result.lifecycle_error, "selected storage unavailable")
        self.assertEqual(result.activation_error, "selected storage unavailable")
        self.assertNotIn("synthetic private", repr(result))
        self.assertEqual(self.events(), before)

    def test_foreign_read_participant_is_rejected(self):
        self.activate()
        provider = self.reopen()

        original = type(provider).phase_session

        class Mixed:
            def runtime_catalog_facts(self):
                with patch.object(type(provider), "phase_session", mixed):
                    return provider.runtime_catalog_facts()

        @contextmanager
        def mixed(current, **kwargs):
            with (
                original(current, **kwargs) as owner,
                patch.object(owner._session.events, "_connection", object()),
            ):
                yield owner

        result = self.read(storage_provider=Mixed())
        self.assertEqual(result.activated_plugins, ())
        self.assertEqual(result.lifecycle_error, "selected storage unavailable")

    def test_caller_owned_writer_is_reused_without_a_second_session(self):
        self.activate()
        before = self.events()
        with (
            self.reopen().session() as storage,
            storage.transaction(),
            patch(
                "branespace.app.services.extensions.management.activated_contracts.queries."
                "plugin_configuration_storage_scope",
                side_effect=AssertionError("opened another session"),
            ),
        ):
            result = self.read(storage_provider=None, storage_session=storage)
        self.assertEqual(result.activated_plugin_count, 1)
        self.assertEqual(self.events(), before)

    def test_ambiguous_session_or_provider_is_rejected(self):
        self.root = self.home / "unused"
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.read(database=object())

    def test_selection_failure_cannot_return_an_empty_success(self):
        self.activate()
        provider = self.reopen()
        if hasattr(self, "destination"):
            wrong = replace(provider, expected_store_id="foreign-store")
        else:
            wrong = replace(provider, path=self.home / "absent.sqlite3")
        result = self.read(storage_provider=wrong)
        self.assertEqual(result.activated_plugin_count, 0)
        self.assertIsNotNone(result.lifecycle_error)
        self.assertIsNotNone(result.activation_error)


class SQLiteContractCatalogTests(SelectedContractCatalog, unittest.TestCase):
    setUp = inbox.SQLiteInboxTests.setUp
    reopen = inbox.SQLiteInboxTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLContractCatalogTests(SelectedContractCatalog, unittest.TestCase):
    def setUp(self):
        inbox.PostgreSQLInboxTests.setUp(self)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.catalog_history = session.history.current()

    def reopen(self):
        provider = inbox.PostgreSQLInboxTests.reopen(self)
        if hasattr(self, "catalog_history"):
            provider = replace(provider, expected_history=self.catalog_history)
        return provider

    def test_actual_activation_is_read_without_import_or_mutation(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as fallback:
            super().test_actual_activation_is_read_without_import_or_mutation()
        fallback.assert_not_called()
