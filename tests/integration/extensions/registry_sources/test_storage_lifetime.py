"""Registry service ownership using actual, unchanged SQLite native handles."""

import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.runtime.storage import selection
from branespace.app.services.extensions.registry_sources import (
    PluginRegistrySourceCommandOutcomeUnknown,
    create_plugin_registry_source,
    get_plugin_registry_source,
    list_plugin_registry_catalog,
    list_plugin_registry_sources,
    probe_plugin_registry_source,
)
from tests.integration.extensions.registry_sources import (
    test_plugin_registry_source_services as fixtures,
)
from tests.integration.extensions.registry_sources.test_registry_source_guards import (
    _lost_commit_ack,
)
from tests.support.substrate.home import initialized_home


class RegistryStorageLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.probe = probe_plugin_registry_source(
            base_url=fixtures.OFFICIAL_ORIGIN,
            allow_insecure_http=False,
            command_origin="local.cli",
            transport=fixtures._FakeTransport([fixtures._json_response(fixtures._discovery())]),
        )

    def create(self, *, provider=None, transport=None):
        return create_plugin_registry_source(
            home=self.home,
            storage_provider=provider,
            kind="official",
            base_url=self.probe.base_url,
            display_name="Registry",
            enabled=True,
            priority=10,
            allow_insecure_http=False,
            expected_registry_id=self.probe.registry_id,
            expected_identity_digest=self.probe.identity_digest,
            command_origin="local.cli",
            source_id_factory=lambda: fixtures.SOURCE_ID,
            transport=transport
            or fixtures._FakeTransport([fixtures._json_response(fixtures._discovery())]),
        )

    @contextmanager
    def observe(self):
        native_connect, select = sqlite3.connect, selection.select_core_storage
        opened, selected = [], []

        def connect(*args, **kwargs):
            connection = native_connect(*args, **kwargs)
            self.assertIs(type(connection), sqlite3.Connection)
            opened.append(connection)
            return connection

        def select_once(*args, **kwargs):
            result = select(*args, **kwargs)
            selected.append(result)
            return result

        with (
            patch("sqlite3.connect", connect),
            patch.object(selection, "select_core_storage", select_once),
        ):
            yield opened, selected

    def assert_closed(self, observed):
        opened, selected = observed
        self.assertEqual(len(selected), 1)
        self.assertTrue(opened)
        for connection in opened:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
        self.assertTrue(
            selected[0].plugin_configuration_storage().connection_owner._owner.state().closed
        )

    def test_owned_reads_and_catalog_keep_one_selection_and_release_before_egress(self):
        self.create()
        for operation in (
            lambda: get_plugin_registry_source(home=self.home, source_id=fixtures.SOURCE_ID),
            lambda: list_plugin_registry_sources(home=self.home),
        ):
            with self.observe() as observed:
                operation()
            self.assert_closed(observed)

        class Transport(fixtures._FakeTransport):
            def get(inner, *args, **kwargs):
                self.assertEqual(len(observed[1]), 1)
                owner = observed[1][0].plugin_configuration_storage().connection_owner
                self.assertEqual(owner._owner.state().active, 0)
                return super().get(*args, **kwargs)

        transport = Transport(
            [
                fixtures._json_response(fixtures._discovery()),
                fixtures._json_response(fixtures._catalog_page()),
            ]
        )
        with self.observe() as observed:
            list_plugin_registry_catalog(
                home=self.home,
                source_id=fixtures.SOURCE_ID,
                command_origin="local.cli",
                transport=transport,
            )
        self.assert_closed(observed)
        self.assertEqual(len(transport.calls), 2)

    def test_owned_unknown_commit_closes_resources_without_exporting_a_dead_provider(self):
        with (
            self.observe() as observed,
            _lost_commit_ack() as commits,
            self.assertRaises(PluginRegistrySourceCommandOutcomeUnknown) as raised,
        ):
            self.create()
        self.assertEqual(len(commits), 1)
        self.assertIsNone(raised.exception.storage_provider)
        self.assert_closed(observed)
