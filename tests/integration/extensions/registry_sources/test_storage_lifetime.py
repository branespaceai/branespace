"""Registry service ownership using actual, unchanged SQLite native handles."""

import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.runtime.storage import selection
from branespace.app.services.extensions.registry import RegistryTransportError
from branespace.app.services.extensions.registry_sources import (
    PluginRegistrySourceCommandOutcomeUnknown,
    PluginRegistrySourceCommandUnavailable,
    PluginRegistrySourceQueryUnavailable,
    create_plugin_registry_source,
    delete_plugin_registry_source,
    get_plugin_registry_source,
    list_plugin_registry_catalog,
    list_plugin_registry_sources,
    probe_plugin_registry_source,
    replace_plugin_registry_source,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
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

    def test_owned_create_replace_delete_close_the_selected_owner_and_actual_handles(self):
        with self.observe() as observed:
            created = self.create()
        self.assert_closed(observed)
        with self.observe() as observed:
            changed = replace_plugin_registry_source(
                home=self.home,
                source_id=created.source.source_id,
                expected_revision=created.source.revision,
                display_name="Updated registry",
                enabled=True,
                priority=20,
                command_origin="local.cli",
            )
        self.assert_closed(observed)
        with self.observe() as observed:
            deleted = delete_plugin_registry_source(
                home=self.home,
                source_id=changed.source.source_id,
                expected_revision=changed.source.revision,
                command_origin="local.cli",
            )
        self.assert_closed(observed)
        self.assertEqual(deleted.source.status, "deleted")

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

    def test_injected_provider_is_borrowed_without_reselection_or_owner_close(self):
        with selection.select_core_storage(self.home) as selected:
            provider = selected.plugin_configuration_storage()
            with patch.object(
                selection, "select_core_storage", side_effect=AssertionError("reselected")
            ):
                created = self.create(provider=provider)
                current = get_plugin_registry_source(
                    home=self.home,
                    source_id=created.source.source_id,
                    storage_provider=provider,
                )
            self.assertEqual(current.source_id, created.source.source_id)
            self.assertFalse(provider.connection_owner._owner.state().closed)
            self.assertEqual(provider.connection_owner._owner.state().active, 0)

    def test_acknowledged_creation_survives_failed_selected_close_and_is_not_retried(self):
        close = selection.SelectedCoreStorage.close

        def fail_after_close(selected):
            close(selected)
            raise CoreStorageUnavailable("synthetic private cleanup")

        with (
            self.observe() as observed,
            patch.object(selection.SelectedCoreStorage, "close", fail_after_close),
            self.assertLogs(selection.__name__, level="WARNING") as logs,
        ):
            result = self.create()
        self.assertTrue(result.changed)
        self.assert_closed(observed)
        self.assertNotIn("synthetic private", str(logs.output))
        self.assertEqual(
            get_plugin_registry_source(home=self.home, source_id=fixtures.SOURCE_ID).revision,
            result.source.revision,
        )

    def test_read_cleanup_failure_withholds_result_and_remains_sanitized(self):
        close = selection.SelectedCoreStorage.close

        def fail_after_close(selected):
            close(selected)
            raise CoreStorageUnavailable("synthetic private cleanup")

        with (
            self.observe() as observed,
            patch.object(selection.SelectedCoreStorage, "close", fail_after_close),
            self.assertRaises(PluginRegistrySourceQueryUnavailable) as raised,
        ):
            list_plugin_registry_sources(home=self.home)
        self.assert_closed(observed)
        self.assertNotIn("synthetic private", str(raised.exception))

    def test_failed_network_discovery_still_closes_actual_resources(self):
        class FailedTransport:
            def get(self, *_args, **_kwargs):
                raise RegistryTransportError("synthetic transport")

        with self.observe() as observed, self.assertRaises(PluginRegistrySourceCommandUnavailable):
            self.create(transport=FailedTransport())
        self.assert_closed(observed)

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
