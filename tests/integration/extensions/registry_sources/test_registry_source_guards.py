"""Selected personal source pinning around egress and uncertain commits."""

import io
import sys
import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager, redirect_stderr, redirect_stdout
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
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from tests.integration.extensions.registry_sources import (
    test_plugin_registry_source_services as fixtures,
)
from tests.support.substrate.home import initialized_home


class RegistrySourceGuardTests(unittest.TestCase):
    def setUp(self):
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.selected = self.enterContext(select_core_storage(self.home))
        self.provider = self.selected.plugin_configuration_storage()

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

    def test_committed_creation_survives_later_session_cleanup_failure(self):
        with (
            _fail_registry_session_cleanup(self.provider),
            self.assertLogs("branespace.app.runtime.storage.selection", level="WARNING") as logs,
        ):
            result = self.create()
        self.assertTrue(result.changed)
        self.assertEqual(result.source.status, "active")
        self.assertNotIn("private cleanup", str(logs.output))

    def test_failed_close_preserves_unknown_commit_outcome(self):
        with (
            _fail_registry_session_cleanup(self.provider, lost_ack=True),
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
        with (
            _lost_commit_ack() as lost_acks,
            self.assertRaises(PluginRegistrySourceCommandOutcomeUnknown) as raised,
        ):
            self.create()
        self.assertIs(raised.exception.storage_provider, self.provider)
        self.assertEqual(len(lost_acks), 1)
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch(
                "branespace.app.runtime.storage.selection.select_core_storage",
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
def _lost_commit_ack():
    original = SQLiteUnitOfWork._execute_owned_transaction
    lost_acks = []

    def execute(manager, statement):
        result = original(manager, statement)
        if statement == "COMMIT":
            lost_acks.append(True)
            raise OSError("synthetic lost acknowledgement after actual native commit")
        return result

    with patch.object(SQLiteUnitOfWork, "_execute_owned_transaction", execute):
        yield lost_acks


@contextmanager
def _fail_registry_session_cleanup(provider, *, lost_ack=False):
    original = type(provider).session

    @contextmanager
    def session(value, **options):
        try:
            with original(value, **options) as opened:
                yield opened
        finally:
            if not options.get("readonly"):
                primary = sys.exception()
                if primary is not None:
                    primary.add_note("Synthetic session cleanup failed.")
                else:
                    raise PluginConfigurationStorageError("synthetic private cleanup")

    with ExitStack() as custody:
        if lost_ack:
            custody.enter_context(_lost_commit_ack())
        custody.enter_context(patch.object(type(provider), "session", session))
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
