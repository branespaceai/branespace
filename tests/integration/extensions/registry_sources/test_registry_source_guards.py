"""Selected personal source pinning around egress and uncertain commits."""

import io
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.commands.common.plugin_registries import _reconcile_outcome_unknown
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.registry_sources import (
    PluginRegistrySourceCommandOutcomeUnknown,
    PluginRegistrySourceQueryError,
    PluginRegistrySourceQueryUnavailable,
    create_plugin_registry_source,
    delete_plugin_registry_source,
    get_plugin_registry_source,
    list_plugin_registry_catalog,
    list_plugin_registry_sources,
    probe_plugin_registry_source,
    replace_plugin_registry_source,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from tests.integration.extensions.registry_sources import (
    test_plugin_registry_source_services as fixtures,
)


class RegistrySourceGuardTests(unittest.TestCase):
    def setUp(self):
        self.home = fixtures._initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = select_core_storage(self.home).plugin_configuration_storage()

    def create(self, *, provider=None):
        probe = probe_plugin_registry_source(
            base_url=fixtures.OFFICIAL_ORIGIN,
            allow_insecure_http=False,
            command_origin="local.cli",
            transport=fixtures._FakeTransport([fixtures._json_response(fixtures._discovery())]),
        )
        return create_plugin_registry_source(
            home=self.home,
            storage_provider=self.provider if provider is None else provider,
            kind="official",
            base_url=probe.base_url,
            display_name="Registry",
            enabled=True,
            priority=10,
            allow_insecure_http=False,
            expected_registry_id=probe.registry_id,
            expected_identity_digest=probe.identity_digest,
            command_origin="local.cli",
            transport=fixtures._FakeTransport([fixtures._json_response(fixtures._discovery())]),
            source_id_factory=lambda: fixtures.SOURCE_ID,
        )

    def changed_during_catalog(self, *, at_call, delete):
        created = self.create().source

        def change():
            if delete:
                delete_plugin_registry_source(
                    home=self.home,
                    source_id=created.source_id,
                    expected_revision=created.revision,
                    command_origin="local.cli",
                    storage_provider=self.provider,
                )
            else:
                replace_plugin_registry_source(
                    home=self.home,
                    source_id=created.source_id,
                    expected_revision=created.revision,
                    display_name="Changed",
                    enabled=True,
                    priority=20,
                    command_origin="local.cli",
                    storage_provider=self.provider,
                )

        transport = _RacingTransport(change, at_call)
        with self.assertRaises(PluginRegistrySourceQueryError):
            list_plugin_registry_catalog(
                home=self.home,
                source_id=created.source_id,
                command_origin="local.cli",
                storage_provider=self.provider,
                transport=transport,
            )
        self.assertEqual(len(transport.calls), at_call)

    def test_replace_during_discovery_prevents_catalog_request(self):
        self.changed_during_catalog(at_call=1, delete=False)

    def test_delete_during_discovery_prevents_catalog_request(self):
        self.changed_during_catalog(at_call=1, delete=True)

    def test_replace_during_catalog_prevents_disclosure(self):
        self.changed_during_catalog(at_call=2, delete=False)

    def test_delete_during_catalog_prevents_disclosure(self):
        self.changed_during_catalog(at_call=2, delete=True)

    def test_corruption_denies_before_registry_egress(self):
        self.create()
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute("UPDATE plugin_registry_sources SET display_name = 'Forged'")
        transport = fixtures._FakeTransport([])
        with self.assertRaises(PluginRegistrySourceQueryUnavailable):
            list_plugin_registry_catalog(
                home=self.home,
                source_id=fixtures.SOURCE_ID,
                command_origin="local.cli",
                storage_provider=self.provider,
                transport=transport,
            )
        self.assertEqual(transport.calls, [])

    def test_unbound_home_never_adopts_or_falls_back(self):
        unbound = Path(self.enterContext(tempfile.TemporaryDirectory()))
        before = tuple(unbound.iterdir())
        with self.assertRaises(PluginRegistrySourceQueryUnavailable):
            list_plugin_registry_sources(home=unbound)
        self.assertEqual(tuple(unbound.iterdir()), before)

    def test_committed_creation_with_failed_close_requires_pinned_refetch(self):
        self._creation_with_failed_close(lost_ack=False)

    def test_failed_close_preserves_unknown_commit_outcome(self):
        self._creation_with_failed_close(lost_ack=True)

    def _creation_with_failed_close(self, *, lost_ack):
        with (
            _fail_registry_connection_cleanup(lost_ack=lost_ack),
            self.assertRaises(PluginRegistrySourceCommandOutcomeUnknown) as raised,
        ):
            self.create()
        self.assertIs(raised.exception.storage_provider, self.provider)
        current = get_plugin_registry_source(
            home=self.home, source_id=fixtures.SOURCE_ID, storage_provider=self.provider
        )
        self.assertEqual(current.status, "active")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events_by_type(
                event_types=("kernel.plugin_registry_source.created",)
            )
        self.assertEqual(len(events), 1)

    def test_lost_commit_ack_preserves_provider_and_refetch_does_not_retry_or_reselect(self):
        original_connect = sqlite3.connect

        class LostAckConnection(sqlite3.Connection):
            pending_registry_write = False
            lost_acks = 0

            def execute(self, sql, parameters=()):
                result = super().execute(sql, parameters)
                if "INSERT INTO plugin_registry_sources" in sql:
                    self.pending_registry_write = True
                if sql == "COMMIT" and self.pending_registry_write:
                    type(self).lost_acks += 1
                    self.pending_registry_write = False
                    raise OSError("synthetic lost acknowledgement after actual commit")
                return result

        def connect(*args, **kwargs):
            return original_connect(*args, **kwargs, factory=LostAckConnection)

        with (
            patch("sqlite3.connect", connect),
            self.assertRaises(PluginRegistrySourceCommandOutcomeUnknown) as raised,
        ):
            self.create()
        self.assertIs(raised.exception.storage_provider, self.provider)
        self.assertEqual(LostAckConnection.lost_acks, 1)
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch(
                "branespace.app.services.extensions.management.persistence.storage.select_core_storage",
                side_effect=AssertionError("unknown refetch must retain the original provider"),
            ),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            code = _reconcile_outcome_unknown(
                label="Ambiguous source",
                error=raised.exception,
                home=self.home,
                source_id=fixtures.SOURCE_ID,
            )
        self.assertEqual(code, 1)
        self.assertIn(fixtures.SOURCE_ID, stdout.getvalue())
        self.assertIn("outcome is unknown", stderr.getvalue())
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events_by_type(
                event_types=("kernel.plugin_registry_source.created",)
            )
        self.assertEqual(len(events), 1)
        self.assertEqual(
            get_plugin_registry_source(home=self.home, source_id=fixtures.SOURCE_ID).status,
            "active",
        )


@contextmanager
def _fail_registry_connection_cleanup(*, lost_ack):
    original_connect = sqlite3.connect

    class FailedCloseConnection(sqlite3.Connection):
        registry_write = False

        def execute(self, sql, parameters=()):
            result = super().execute(sql, parameters)
            if "INSERT INTO plugin_registry_sources" in sql:
                self.registry_write = True
            if sql == "COMMIT" and self.registry_write and lost_ack:
                raise OSError("synthetic lost acknowledgement after actual commit")
            return result

        def close(self):
            super().close()
            if self.registry_write:
                raise sqlite3.OperationalError("synthetic close failure after actual close")

    def connect(*args, **kwargs):
        return original_connect(*args, **kwargs, factory=FailedCloseConnection)

    with patch("sqlite3.connect", connect):
        yield


class _RacingTransport(fixtures._FakeTransport):
    def __init__(self, change, at_call):
        super().__init__(
            [
                fixtures._json_response(fixtures._discovery()),
                fixtures._json_response(fixtures._catalog_page()),
            ]
        )
        self.change = change
        self.at_call = at_call

    def get(self, url, *, max_bytes, timeout_seconds):
        response = super().get(url, max_bytes=max_bytes, timeout_seconds=timeout_seconds)
        if len(self.calls) == self.at_call:
            self.change()
        return response
